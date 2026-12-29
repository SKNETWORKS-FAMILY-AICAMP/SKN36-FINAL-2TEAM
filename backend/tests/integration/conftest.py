"""Isolated SQLite and mocked Kakao fixtures."""

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import BLANK_SCHEMA, MetaData, create_engine, event
from sqlalchemy.pool import StaticPool
from backend.app.config import Settings
from backend.app.db.base import Base
from backend.app.integrations.kakao import KakaoClient
from backend.app.main import create_app
from backend.tests.integration._support import (
    KakaoStub,
    REDIRECT,
)
from importlib import import_module as _import_module

# Register ORM tables for the isolated SQLite schema.
_import_module("backend.app.modules.account.models")
_import_module("backend.app.modules.chats.models")
_import_module("backend.app.modules.designs.models")
_import_module("backend.app.modules.recommendations.models")
_import_module("backend.app.modules.reports.models")


@pytest.fixture(scope="module")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def client(signing_key):
    settings = Settings(database_url="sqlite://", jwt_secret="test-key-for-local-integration-tests-only",
                        terms_version="2026-12", privacy_version="2026-11", login_limit_per_minute=20,
                        kakao_rest_api_key="test-app", kakao_client_secret="test-secret",
                        kakao_admin_key="test-admin", kakao_redirect_uris=(REDIRECT,))
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, record):
        connection.execute("PRAGMA foreign_keys=ON")

    engine = engine.execution_options(schema_translate_map={"account": None, "design": None, "ops": None, "contract": None})
    # SQLite omits cross-schema foreign keys during DDL compilation, before schema translation.
    schema = MetaData()
    for table in Base.metadata.tables.values():
        table.to_metadata(schema, schema=None, referred_schema_fn=lambda *_: BLANK_SCHEMA)
    schema.create_all(engine)
    stub = KakaoStub(signing_key, settings)
    try:
        with httpx.Client(transport=httpx.MockTransport(stub.handle)) as provider:
            with TestClient(create_app(settings, engine=engine), base_url="https://testserver") as http:
                http.app.state.kakao = KakaoClient(settings, provider)
                http.app.state.kakao_stub = stub
                yield http
    finally:
        engine.dispose()
