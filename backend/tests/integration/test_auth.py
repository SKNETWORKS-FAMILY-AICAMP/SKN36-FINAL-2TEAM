import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import BLANK_SCHEMA, MetaData, create_engine, event, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool

from backend.app.config import Settings
from backend.app.db.base import Base
from backend.app.integrations.kakao import ISSUER, KakaoClient
from backend.app.integrations.kakao_local import KakaoLocalClient
from backend.app.integrations.lifestyle_ai import LifestyleAIClient
from backend.app.main import create_app
from backend.app.modules.account.deletion import process_next_deletion
from backend.app.modules.account.models import (
    AccountDeletion, AuthSession, DeletionAuthorization, KakaoAccount, KakaoFlow, KakaoSignup,
    PushDevice, User, UserConsent, UserProfile,
)
from backend.app.modules.account.rate_limit import LoginRateLimiter
from backend.app.modules.chats.models import ChatSession, ChatTurn
from backend.app.modules.designs.models import Design, DesignCalculation, DesignRevision, LifestyleProfile, RecommendationWeights
from backend.app.modules.guest import router as guest_router
from backend.app.modules.recommendations.fixtures import CANDIDATES
from backend.app.modules.recommendations.models import RecommendationJob
from backend.app.modules.recommendations.service import process_next_recommendation
from backend.app.modules.regions import details as region_details
from backend.app.modules.reports.models import ReportJob
from backend.app.modules.reports.worker import process_next_report
from backend.app.security import refresh_token_hash
from unittest.mock import Mock
from backend.app.modules.designs.models import (
    LifestyleQuestionSet,
    DesignRevision,
)
AUTH = "/api/v1/auth"
ME = "/api/v1/users/me"
REAUTH = f"{ME}/deletion-reauth"
DESIGNS = "/api/v1/designs"
REDIRECT = "https://frontend.example.com/kakao/callback"
CONSENT = {"accepted": True, "version": "2026-12+2026-11"}


class KakaoStub:
    def __init__(self, key, settings):
        self.key = key
        self.settings = settings
        self.codes = {}
        self.unlink_calls = []
        self.unlink_status = 200

    def handle(self, request):
        if request.url.path == "/.well-known/jwks.json":
            public_key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            return httpx.Response(200, json={"keys": [{**public_key, "kid": "test-key"}]})
        fields = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if request.url.path == "/oauth/token":
            assert fields["client_secret"] == self.settings.kakao_client_secret
            assert fields["redirect_uri"] == REDIRECT
            claims = self.codes.pop(fields["code"], None)
            if claims is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test-key"})
            return httpx.Response(200, json={"id_token": token, "access_token": "provider-access-token"})
        assert request.url.path == "/v1/user/unlink"
        assert request.headers["Authorization"] == f"KakaoAK {self.settings.kakao_admin_key}"
        assert fields["target_id_type"] == "user_id"
        self.unlink_calls.append(fields["target_id"])
        if self.unlink_status == 400:
            return httpx.Response(400, json={"code": -101})
        return httpx.Response(self.unlink_status, json={"id": int(fields["target_id"])})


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


def authorization(client, kakao_id="123", *, headers=None, claim_changes=None):
    path = f"{REAUTH}/start" if headers is not None else f"{AUTH}/kakao/start"
    response = client.post(path, headers=headers, json={"redirect_uri": REDIRECT})
    assert response.status_code == 200
    data = response.json()["data"]
    query = parse_qs(urlparse(data["authorization_url"]).query)
    assert query.get("prompt") == (["login"] if headers is not None else None)
    assert query["scope"] == ["openid"]
    stub = client.app.state.kakao_stub
    code = f"code-{query['state'][0]}"
    now = int(datetime.now(UTC).timestamp())
    stub.codes[code] = {"iss": ISSUER, "aud": stub.settings.kakao_rest_api_key, "sub": kakao_id,
                        "nonce": query["nonce"][0], "iat": now, "auth_time": now, "exp": now + 60,
                        **(claim_changes or {})}
    return {"authorization_code": code, "redirect_uri": REDIRECT, "state": query["state"][0],
            "flow_token": data["flow_token"]}


def login(client, kakao_id="123"):
    response = client.post(f"{AUTH}/kakao", json={**authorization(client, kakao_id), "consent": CONSENT})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert "provider-access-token" not in response.text
    return response.json()["data"]


def bearer(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def refresh(client, token):
    return client.post(f"{AUTH}/refresh", json={"refresh_token": token})


def test_kakao_first_login_requires_service_consent_and_repeat_keeps_user(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert f"{AUTH}/kakao" in paths and "delete" in paths[ME]
    assert paths[REAUTH]["post"]["security"]
    for path in ("register", "login"):
        assert f"{AUTH}/{path}" not in paths
        assert client.post(f"{AUTH}/{path}", json={}).status_code == 404
    body = authorization(client, claim_changes={"nickname": "테스트 사용자", "email": "private@example.com"})
    result = client.post(f"{AUTH}/kakao", json=body)
    assert result.status_code == 409 and result.json()["error"]["code"] == "CONSENT_REQUIRED"
    ticket = result.json()["data"]
    assert ticket["consent_version"] == CONSENT["version"]
    with client.app.state.session_factory() as db:
        assert db.scalar(select(User)) is None
        assert db.scalar(select(AuthSession)) is None

    signup = {"signup_token": ticket["signup_token"], "flow_token": body["flow_token"], "consent": CONSENT}
    assert client.post(f"{AUTH}/kakao", json={**signup, "consent": {**CONSENT, "accepted": False}}).status_code == 422
    assert client.post(f"{AUTH}/kakao", json={**signup, "flow_token": "wrong"}).status_code == 401
    registered = client.post(f"{AUTH}/kakao", json=signup)
    assert registered.status_code == 200
    account = registered.json()["data"]
    assert account["is_new_user"] is True
    assert account["user"]["nickname"] == "테스트 사용자" and account["user"]["email"] is None
    assert client.post(f"{AUTH}/kakao", json=signup).status_code == 401
    assert client.post(f"{AUTH}/kakao", json=body).status_code == 401

    response = client.post(f"{AUTH}/kakao", json=authorization(client))
    reused = response.json()["data"]
    assert response.status_code == 200 and reused["is_new_user"] is False
    assert reused["user"] == account["user"]
    with client.app.state.session_factory() as db:
        assert len(db.scalars(select(User)).all()) == 1
        assert db.scalar(select(KakaoAccount)).kakao_id == "123"
        assert {(c.consent_type, c.policy_version) for c in db.scalars(select(UserConsent))} == {
            ("TERMS", "2026-12"), ("PRIVACY", "2026-11"),
        }


@pytest.mark.parametrize("change", [{"nonce": "mismatch"}, {"aud": "other-app"}, {"iss": "https://other.example"}])
def test_rejects_id_token_from_wrong_flow_or_app(client, change):
    body = authorization(client, claim_changes=change)
    response = client.post(f"{AUTH}/kakao", json=body)
    assert response.status_code == 401 and response.json()["error"]["code"] == "KAKAO_AUTH_FAILED"
    replay = client.post(f"{AUTH}/kakao", json=body)
    assert replay.status_code == 401 and replay.json()["error"]["code"] == "INVALID_KAKAO_FLOW"


def test_checks_redirect_state_expiry_origin_and_rate_limit(client):
    start = f"{AUTH}/kakao/start"
    assert client.post(start, json={"redirect_uri": "https://wrong.example.com"}).status_code == 422
    assert client.post(start, headers={"Origin": "https://wrong.example.com"}, json={"redirect_uri": REDIRECT}).status_code == 403
    body = authorization(client)
    for field in ("state", "flow_token"):
        assert client.post(f"{AUTH}/kakao", json={**body, field: "wrong"}).status_code == 401
    with client.app.state.session_factory.begin() as db:
        db.execute(update(KakaoFlow).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert client.post(f"{AUTH}/kakao", json=body).status_code == 401
    client.app.state.login_limiter = LoginRateLimiter(1)
    assert client.post(start, json={"redirect_uri": REDIRECT}).status_code == 200
    assert client.post(start, json={"redirect_uri": REDIRECT}).status_code == 429


def test_signup_consent_write_failure_rolls_back_account_and_link(client):
    with client.app.state.session_factory.begin() as db:
        db.execute(text("CREATE TRIGGER reject_privacy BEFORE INSERT ON user_consents "
                        "WHEN NEW.consent_type = 'PRIVACY' BEGIN SELECT RAISE(ABORT, 'failed'); END"))
    with pytest.raises(IntegrityError):
        login(client)
    with client.app.state.session_factory() as db:
        for model in (User, KakaoAccount, UserConsent, AuthSession):
            assert db.scalar(select(model)) is None


def test_refresh_rotation_and_logout_keep_other_session_active(client):
    tokens, other = (login(client)["tokens"] for _ in range(2))
    old = tokens["refresh_token"]
    response = refresh(client, old)
    assert response.status_code == 200
    rotated = response.json()["data"]["tokens"]
    for issued in (tokens, rotated):
        claims = jwt.decode(issued["access_token"], client.app.state.settings.jwt_secret,
                            algorithms=["HS256"], audience="escape-home-api", issuer="escape-home")
        assert issued["expires_in"] == claims["exp"] - claims["iat"] == 1800
        assert issued["token_type"] == "Bearer"
    assert rotated["refresh_token"] != old and rotated["access_token"] != tokens["access_token"]
    assert client.post(f"{AUTH}/logout", headers=bearer(other), json={"refresh_token": rotated["refresh_token"]}).status_code == 401
    assert client.post(f"{AUTH}/logout", headers=bearer(rotated), json={"refresh_token": rotated["refresh_token"]}).json()["data"] == {"logged_out": True}
    rejected = refresh(client, rotated["refresh_token"])
    assert rejected.status_code == 401 and rejected.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"
    assert rotated["refresh_token"] not in rejected.text
    assert client.get(ME, headers=bearer(rotated)).status_code == 401
    assert client.get(ME, headers=bearer(other)).status_code == 200
    with client.app.state.session_factory() as db:
        expiry_by_hash = dict(db.execute(select(AuthSession.refresh_hash, AuthSession.expires_at)).all())
        assert expiry_by_hash[refresh_token_hash(old)] == expiry_by_hash[refresh_token_hash(rotated["refresh_token"])]


def test_reused_and_expired_refresh_are_rejected(client):
    tokens = login(client)["tokens"]
    rotated = refresh(client, tokens["refresh_token"]).json()["data"]["tokens"]
    assert refresh(client, tokens["refresh_token"]).status_code == 401
    assert refresh(client, rotated["refresh_token"]).status_code == 401
    other = login(client)["tokens"]
    with client.app.state.session_factory.begin() as db:
        db.execute(update(AuthSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert refresh(client, other["refresh_token"]).status_code == 401


def test_browser_kakao_login_and_refresh_keep_refresh_token_in_cookie(client):
    origin = {"Origin": "https://testserver"}
    browser = {**origin, "X-Refresh-Transport": "cookie"}
    code = authorization(client)
    assert client.post(f"{AUTH}/kakao", headers={"X-Refresh-Transport": "cookie"}, json=code).status_code == 403
    signup = client.post(f"{AUTH}/kakao", headers=browser, json=code)
    assert signup.status_code == 409 and "set-cookie" not in signup.headers
    signed_in = client.post(f"{AUTH}/kakao", headers=browser, json={
        "signup_token": signup.json()["data"]["signup_token"],
        "flow_token": code["flow_token"],
        "consent": CONSENT,
    })
    assert signed_in.status_code == 200, signed_in.text
    token = client.cookies["refresh_cookie"]
    cookie_header = signed_in.headers["set-cookie"]
    assert all(attribute in cookie_header for attribute in ("HttpOnly", "Secure", "SameSite=strict", "Path=/api/v1/auth"))
    data = signed_in.json()["data"]
    assert data["tokens"]["expires_in"] == 1800
    assert "refresh_token" not in data["tokens"] and token not in signed_in.text
    assert client.post(f"{AUTH}/refresh", headers={"Origin": "https://other.example"}).status_code == 403
    assert client.post(f"{AUTH}/logout").status_code == 403
    assert client.post(f"{AUTH}/refresh", headers=browser, json={"refresh_token": token}).status_code == 422

    reissued = client.post(f"{AUTH}/refresh", headers=origin)
    assert reissued.status_code == 200, reissued.text
    assert reissued.json()["data"]["tokens"]["expires_in"] == 1800
    assert "refresh_token" not in reissued.json()["data"]["tokens"]
    assert client.cookies["refresh_cookie"] != token
    assert client.get(ME, headers=bearer(reissued.json()["data"]["tokens"])).status_code == 200
    current = client.cookies["refresh_cookie"]
    logged_out = client.post(f"{AUTH}/logout", headers=browser)
    assert logged_out.status_code == 200 and logged_out.json()["data"] == {"logged_out": True}
    assert "Max-Age=0" in logged_out.headers["set-cookie"]
    assert "refresh_cookie" not in client.cookies
    assert client.post(f"{AUTH}/logout", headers=browser).status_code == 200
    invalid = client.post(f"{AUTH}/refresh", headers=browser)
    assert invalid.status_code == 401 and invalid.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"
    assert refresh(client, current).json()["error"]["code"] == "INVALID_REFRESH_TOKEN"
    assert client.get(ME, headers=bearer(data["tokens"])).status_code == 401


def test_existing_profile_read_and_update(client):
    account = login(client)
    headers = bearer(account["tokens"])
    assert client.get(ME).status_code == 401
    assert client.get(ME, headers=headers).json()["data"] == {"user": account["user"]}
    changed = client.patch(ME, headers=headers, json={"nickname": "새 이름", "age_band": "25_29"}).json()["data"]["user"]
    assert changed == {**account["user"], "nickname": "새 이름", "age_band": "25_29"}
    assert client.patch(ME, headers=headers, json={"nickname": None}).status_code == 422
    cleared = client.patch(ME, headers=headers, json={"age_band": None}).json()["data"]["user"]
    assert cleared == {**changed, "age_band": None}


def test_logout_unlinks_only_owned_push_devices(client):
    own, other = login(client), login(client, "456")
    own_id, other_id = (UUID(account["user"]["user_id"]) for account in (own, other))
    with client.app.state.session_factory.begin() as db:
        own_device = PushDevice(user_id=own_id, platform="WEB", push_token="own-device")
        other_device = PushDevice(user_id=other_id, platform="WEB", push_token="other-device")
        db.add_all((own_device, other_device))
        db.flush()
        own_device_id, other_device_id = own_device.device_id, other_device.device_id

    for device_id in (other_device_id, own_device_id):
        tokens = login(client)["tokens"]
        result = client.post(f"{AUTH}/logout", headers=bearer(tokens), json={
            "refresh_token": tokens["refresh_token"], "device_id": str(device_id),
        })
        assert result.status_code == 200
    with client.app.state.session_factory() as db:
        assert db.get(PushDevice, own_device_id) is None
        assert db.get(PushDevice, other_device_id) is not None


def test_deletion_requires_fresh_kakao_authentication_same_account_and_session(client):
    headers = bearer(login(client)["tokens"])
    other_session = bearer(login(client)["tokens"])
    wrong_session = authorization(client, headers=headers)
    assert client.post(REAUTH, headers=other_session, json=wrong_session).status_code == 401
    old_auth = authorization(client, headers=headers, claim_changes={"auth_time": 1})
    assert client.post(REAUTH, headers=headers, json=old_auth).status_code == 401
    wrong_account = authorization(client, "456", headers=headers)
    result = client.post(REAUTH, headers=headers, json=wrong_account)
    assert result.status_code == 403 and result.json()["error"]["code"] == "KAKAO_ACCOUNT_MISMATCH"
    assert client.get(ME, headers=headers).status_code == 200


def test_deletion_blocks_sessions_and_retries_unlink_then_database(client):
    account, other = login(client), login(client, "456")
    user_id = UUID(account["user"]["user_id"])
    headers = bearer(account["tokens"])
    other_headers = bearer(other["tokens"])
    own_design = client.post(DESIGNS, headers=headers, json={"title": "탈퇴 시 삭제될 설계"})
    other_design = client.post(DESIGNS, headers=other_headers, json={"title": "다른 회원 설계"})
    assert own_design.status_code == other_design.status_code == 201
    own_design_id = own_design.json()["data"]["design"]["design_id"]
    other_design_id = other_design.json()["data"]["design"]["design_id"]
    with client.app.state.session_factory.begin() as db:
        own_revision_id, other_revision_id = (confirmed_snapshot(db, UUID(design_id)).revision_id
                                              for design_id in (own_design_id, other_design_id))
    assert client.patch(ME, headers=headers, json={"age_band": "25_29"}).status_code == 200
    reauth = client.post(REAUTH, headers=headers, json=authorization(client, headers=headers))
    assert reauth.status_code == 200
    body = {"reauth_token": reauth.json()["data"]["reauth_token"], "confirmation": True}
    assert client.request("DELETE", ME, headers=headers, json={**body, "confirmation": False}).status_code == 422
    response = client.request("DELETE", ME, headers=headers, json=body)
    assert response.status_code == 202 and response.json()["data"]["status"] == "ACCEPTED"
    assert client.get(ME, headers=headers).status_code == 401
    assert client.get(f"{DESIGNS}/{own_design_id}", headers=headers).status_code == 401
    assert refresh(client, account["tokens"]["refresh_token"]).status_code == 401
    assert client.post(f"{AUTH}/kakao", json=authorization(client)).json()["error"]["code"] == "DELETION_PENDING"

    sessions = client.app.state.session_factory
    provider, stub = client.app.state.kakao, client.app.state.kakao_stub
    stub.unlink_status = 503
    with sessions.begin() as db:
        db.add(PushDevice(user_id=user_id, platform="WEB", push_token="my-device"))
        assert db.get(DeletionAuthorization, user_id) is None
    with sessions() as db:
        assert process_next_deletion(db, provider)
    assert stub.unlink_calls == ["123"]

    with sessions.begin() as db:
        assert db.get(KakaoAccount, user_id).kakao_id == "123"
        assert db.get(Design, UUID(own_design_id)) is not None
        job = db.get(AccountDeletion, user_id)
        assert job.attempts == 1 and job.kakao_unlinked_at is None
        job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        db.execute(text("CREATE TRIGGER reject_delete BEFORE DELETE ON users BEGIN SELECT RAISE(ABORT, 'failed'); END"))
    stub.unlink_status = 400  # Kakao says the account is already disconnected.
    with sessions() as db:
        assert process_next_deletion(db, provider)
    with sessions.begin() as db:
        job = db.get(AccountDeletion, user_id)
        assert job.attempts == 2 and job.kakao_unlinked_at is not None
        job.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
        db.execute(text("DROP TRIGGER reject_delete"))
    with sessions() as db:
        assert process_next_deletion(db, provider)
        assert not process_next_deletion(db, provider)
        for model in (User, UserProfile, UserConsent, AuthSession, PushDevice, KakaoAccount, AccountDeletion):
            assert db.scalar(select(model).where(model.user_id == user_id)) is None
        assert db.get(Design, UUID(own_design_id)) is None
        assert db.get(DesignRevision, own_revision_id) is None
        assert db.get(Design, UUID(other_design_id)) is not None
        assert db.get(DesignRevision, other_revision_id) is not None
        assert db.scalar(select(KakaoSignup)) is None
    assert stub.unlink_calls == ["123", "123"]
    assert client.get(ME, headers=bearer(other["tokens"])).status_code == 200
    assert client.get(f"{DESIGNS}/{other_design_id}", headers=other_headers).status_code == 200


def confirmed_snapshot(db, design_id):
    revision = DesignRevision(
        design_id=design_id, revision_no=1, input={"assets": 1_000_000},
        calculation={"data_status": "ESTIMATED"}, data_version="test-data", formula_version="test-formula",
    )
    db.add(revision)
    db.flush()
    design = db.get(Design, design_id)
    design.active_revision_id = revision.revision_id
    design.status = "CONFIRMED"
    return revision


def test_design_drafts_are_scoped_to_the_authenticated_member(client):
    a, b = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    response = client.post(DESIGNS, headers=a, json={"title": " 첫 독립생활 설계 "})
    assert response.status_code == 201
    first = response.json()["data"]["design"]
    assert first["title"] == "첫 독립생활 설계"
    assert first["status"] == "DRAFT" and first["version"] == 1 and first["calculation_stale"] is False
    assert all(first[field] is None for field in ("assets", "monthly_income", "income_type"))
    assert datetime.fromisoformat(first["updated_at"]).tzinfo is not None
    path = f"{DESIGNS}/{first['design_id']}"
    detail = client.get(path, headers=a)
    assert detail.status_code == 200 and detail.json()["data"] == {
        "design": first, "expenses": [], "active_revision": None,
    }
    assert client.get(DESIGNS, headers=b).json()["data"] == {"items": [], "next_cursor": None}

    response = client.post(DESIGNS, headers=b, json={
        "title": "두 번째 회원의 설계", "assets": 0, "monthly_income": 3_200_000, "income_type": "ACTUAL",
    })
    assert response.status_code == 201
    second = response.json()["data"]["design"]
    assert (second["assets"], second["monthly_income"], second["income_type"]) == (0, 3_200_000, "ACTUAL")
    assert client.get(DESIGNS, headers=a).json()["data"]["items"] == [{**first, "active_revision_id": None}]
    assert client.get(DESIGNS, headers=b).json()["data"]["items"] == [{**second, "active_revision_id": None}]
    for headers, other_id in ((a, second["design_id"]), (b, first["design_id"])):
        result = client.get(f"{DESIGNS}/{other_id}", headers=headers)
        assert result.status_code == 404 and result.json()["error"]["code"] == "DESIGN_NOT_FOUND"
    assert client.post(DESIGNS, json={"title": "미인증"}).status_code == 401
    assert client.get(DESIGNS).status_code == 401
    assert client.get(path).status_code == 401


def test_design_validation_and_cursor_pagination(client):
    headers = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])
    invalid = client.post(DESIGNS, headers=headers, json={"title": "설계", "assets": -1})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_AMOUNT"
    for body in ({}, {"title": "  "}, {"title": "설계", "monthly_income": "3000"},
                 {"title": "설계", "user_id": "위조"}):
        assert client.post(DESIGNS, headers=headers, json=body).status_code == 422
    assert client.get(DESIGNS, headers=headers, params={"limit": 101}).status_code == 422

    created = [client.post(DESIGNS, headers=headers, json={"title": title}).json()["data"]["design"]["design_id"]
               for title in ("둘째", "첫째", "셋째")]
    latest = datetime.now(UTC)
    with client.app.state.session_factory.begin() as db:
        db.execute(update(Design).values(updated_at=latest))
        db.execute(update(Design).where(Design.design_id == UUID(created[0])).values(updated_at=latest - timedelta(days=1)))

    expected = sorted(created[1:], reverse=True) + created[:1]
    seen, cursor = [], None
    for index in range(3):
        params = {"limit": 1, **({"cursor": cursor} if cursor is not None else {})}
        response = client.get(DESIGNS, headers=headers, params=params)
        assert response.status_code == 200
        data = response.json()["data"]
        seen.append(data["items"][0]["design_id"])
        cursor = data["next_cursor"]
        if index == 0:
            assert cursor is not None
            assert client.get(DESIGNS, headers=other, params={"cursor": cursor}).status_code == 400
            assert client.get(f"{DESIGNS}/{expected[0]}", headers={"Authorization": f"Bearer {cursor}"}).status_code == 401
    assert seen == expected and cursor is None
    invalid = client.get(DESIGNS, headers=headers, params={"cursor": "invalid"})
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_CURSOR"


def test_design_updates_require_owner_and_current_shared_version(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    draft = client.post(DESIGNS, headers=owner, json={"title": "수정 테스트"}).json()["data"]["design"]
    path = f"{DESIGNS}/{draft['design_id']}"
    updates = (
        ("PATCH", path, {"title": "수정된 제목", "assets": 0, "monthly_income": 3_000_000}),
        ("PUT", f"{path}/expenses", {"expenses": [{"category": "FOOD", "monthly_amount": 0}]}),
        ("PUT", f"{path}/location", {"location": {"selected_dong_ids": ["1111051500"],
                                                   "destination": {"longitude": 127.03, "latitude": 37.5},
                                                   "max_commute_minutes": 45}}),
        ("PUT", f"{path}/housing-conditions", {"housing": {"max_deposit": 10_000_000,
                                                             "rent_limit_won": 600_000,
                                                             "housing_types": ["MULTI_FAMILY", "OFFICETEL", "OFFICETEL"]}}),
    )
    for version, (method, url, fields) in enumerate(updates, start=1):
        body = {**fields, "version": version}
        assert client.request(method, url, json=body).status_code == 401
        other_result = client.request(method, url, headers=other, json=body)
        assert other_result.status_code == 404 and other_result.json()["error"]["code"] == "DESIGN_NOT_FOUND"
        response = client.request(method, url, headers=owner, json=body)
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data.get("design", data)["version"] == version + 1
        conflict = client.request(method, url, headers=owner, json=body)
        assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "VERSION_CONFLICT"

    detail = client.get(path, headers=owner).json()["data"]
    assert detail["design"]["title"] == "수정된 제목"
    assert detail["design"]["calculation_stale"] is True and detail["design"]["version"] == 5
    assert detail["expenses"] == [{"category": "FOOD", "monthly_amount": 0}]
    assert detail["location"] == updates[2][2]["location"]
    assert detail["housing"] == {"min_deposit": 0, "max_deposit": 10_000_000,
                                  "rent_limit_won": 600_000,
                                  "housing_types": ["MULTI_FAMILY", "OFFICETEL"]}

    cleared = client.put(f"{path}/expenses", headers=owner, json={"version": 5, "expenses": []})
    assert cleared.json()["data"] == {"version": 6, "expenses": [], "total_won": 0}
    repeated = client.put(f"{path}/expenses", headers=owner, json={"version": 6, "expenses": []})
    assert repeated.json()["data"] == {"version": 6, "expenses": [], "total_won": 0}
    patched = client.patch(path, headers=owner, json={"version": 6, "assets": None})
    assert patched.json()["data"]["design"]["assets"] is None
    assert patched.json()["data"]["design"]["monthly_income"] == 3_000_000
    replaced = client.put(f"{path}/location", headers=owner, json={"version": 7, "location": {}})
    assert replaced.json()["data"] == {"location": {"selected_dong_ids": []}, "version": 8}
    assert client.get(path, headers=owner).json()["data"]["location"] == {"selected_dong_ids": []}


def test_design_update_validation_does_not_change_the_draft(client):
    headers = bearer(login(client)["tokens"])
    design = client.post(DESIGNS, headers=headers, json={"title": "검증 테스트"}).json()["data"]["design"]
    path = f"{DESIGNS}/{design['design_id']}"
    cases = [
        ("PATCH", "", {"assets": -1}, "INVALID_AMOUNT"),
        ("PATCH", "", {"emergency_reserve_won": -1}, "INVALID_AMOUNT"),
        ("PATCH", "", {"title": None}, "INVALID_INPUT"),
        ("PUT", "/expenses", {"expenses": [
            {"category": "FOOD", "monthly_amount": 1}, {"category": "FOOD", "monthly_amount": 2},
        ]}, "DUPLICATE_EXPENSE"),
        ("PUT", "/expenses", {"expenses": [
            {"category": "FOOD", "monthly_amount": 9_223_372_036_854_775_807},
            {"category": "TRANSPORT", "monthly_amount": 1},
        ]}, "INVALID_INPUT"),
        ("PUT", "/location", {"location": {"selected_dong_ids": ["1199999999"]}}, "INVALID_LOCATION"),
        ("PUT", "/location", {"location": {"destination": {"longitude": 127, "latitude": 100}}}, "INVALID_LOCATION"),
        ("PUT", "/location", {"location": {"max_commute_minutes": 181}}, "INVALID_LOCATION"),
        ("PUT", "/housing-conditions", {"housing": {"housing_types": ["APARTMENT"], "min_deposit": 2,
                                                     "max_deposit": 1, "rent_limit_won": 600_000}}, "INVALID_HOUSING_RANGE"),
        ("PUT", "/housing-conditions", {"housing": {"housing_types": ["APARTMENT"], "max_deposit": 1,
                                                     "rent_limit_won": 600_000,
                                                     "min_area_m2": 40, "max_area_m2": 30}}, "INVALID_HOUSING_RANGE"),
        ("PUT", "/housing-conditions", {"housing": {"housing_types": [], "max_deposit": 1,
                                                     "rent_limit_won": 600_000}}, "INVALID_INPUT"),
    ]
    for method, suffix, fields, code in cases:
        response = client.request(method, path + suffix, headers=headers, json={**fields, "version": 1})
        assert response.status_code == 422 and response.json()["error"]["code"] == code
    assert client.patch(path, headers=headers, json={"title": "버전 누락"}).status_code == 422
    assert client.get(path, headers=headers).json()["data"] == {
        "design": design, "expenses": [], "active_revision": None,
    }



def test_housing_draft_allows_missing_rent_limit(client):
    headers = bearer(login(client)["tokens"])

    # 독립생활 설계 생성
    created = client.post(
        DESIGNS,
        headers=headers,
        json={"title": "주거 조건 초안"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]
    version = design["version"]
    path = f"{DESIGNS}/{design['design_id']}"
    housing_path = f"{path}/housing-conditions"

    draft_housing = {
        "min_deposit": 0,
        "max_deposit": 10_000_000,
        "housing_types": ["MULTI_FAMILY"],
    }

    # 희망 월세 없이 초안 저장
    response = client.put(
        housing_path,
        headers=headers,
        json={
            "version": version,
            "housing": draft_housing,
        },
    )

    assert response.status_code == 200
    version += 1

    assert response.json()["data"] == {
        "version": version,
        "housing": draft_housing,
    }

    # 저장된 주거 조건 조회
    response = client.get(path, headers=headers)

    assert response.status_code == 200
    assert response.json()["data"]["housing"] == draft_housing

    # 명시적 null 입력은 미입력과 동일하게 처리
    response = client.put(
        housing_path,
        headers=headers,
        json={
            "version": version,
            "housing": {
                **draft_housing,
                "rent_limit_won": None,
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["version"] == version

    # 잘못된 월세 입력 차단
    for invalid_rent in (-1, "600000", True):
        response = client.put(
            housing_path,
            headers=headers,
            json={
                "version": version,
                "housing": {
                    **draft_housing,
                    "rent_limit_won": invalid_rent,
                },
            },
        )

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_INPUT"

    # 실제 0원과 미입력 상태 구분
    confirmed_housing = {
        **draft_housing,
        "rent_limit_won": 0,
    }

    response = client.put(
        housing_path,
        headers=headers,
        json={
            "version": version,
            "housing": confirmed_housing,
        },
    )

    assert response.status_code == 200
    version += 1

    assert response.json()["data"] == {
        "version": version,
        "housing": confirmed_housing,
    }

    # 희망 월세 확정 후 조회
    response = client.get(path, headers=headers)

    assert response.status_code == 200
    assert response.json()["data"]["housing"] == confirmed_housing

    # 희망 월세를 다시 미입력 상태로 변경
    response = client.put(
        housing_path,
        headers=headers,
        json={
            "version": version,
            "housing": {
                **draft_housing,
                "rent_limit_won": None,
            },
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["version"] == version + 1
    assert response.json()["data"]["housing"] == draft_housing


def test_design_update_checks_owner_and_version_before_business_validation(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    draft = client.post(DESIGNS, headers=owner, json={"title": "검증 순서"}).json()["data"]["design"]
    path = f"{DESIGNS}/{draft['design_id']}"
    changed = client.patch(path, headers=owner, json={"version": 1, "title": "버전 증가"})
    assert changed.status_code == 200 and changed.json()["data"]["design"]["version"] == 2

    invalid_updates = (
        ("expenses", {"expenses": [
            {"category": "FOOD", "monthly_amount": 1}, {"category": "FOOD", "monthly_amount": 2},
        ]}, "DUPLICATE_EXPENSE"),
        ("location", {"location": {"max_commute_minutes": 181}}, "INVALID_LOCATION"),
        ("housing-conditions", {"housing": {
            "min_deposit": 2, "max_deposit": 1, "rent_limit_won": 600_000, "housing_types": ["APARTMENT"],
        }}, "INVALID_HOUSING_RANGE"),
    )
    for endpoint, fields, error_code in invalid_updates:
        url = f"{path}/{endpoint}"
        hidden = client.put(url, headers=other, json={"version": 1, **fields})
        assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "DESIGN_NOT_FOUND"
        stale = client.put(url, headers=owner, json={"version": 1, **fields})
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
        invalid = client.put(url, headers=owner, json={"version": 2, **fields})
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == error_code

    stored = client.get(path, headers=owner)
    assert stored.json()["data"] == {"design": changed.json()["data"]["design"], "expenses": [], "active_revision": None}


def test_profile_defaults_are_copied_to_the_draft_once(client):
    headers = bearer(login(client)["tokens"])
    response = client.patch(ME, headers=headers, json={
        "age_band": "35_PLUS", "age_band_detail": "35_39", "household_size": 2, "employment_type": "EMPLOYED",
    })
    assert response.status_code == 200
    assert response.json()["data"]["user"]["age_band"] == "35_PLUS"
    assert client.patch(ME, headers=headers, json={"household_size": 0}).status_code == 422
    assert client.patch(ME, headers=headers, json={"age_band": "25_29", "age_band_detail": "40_PLUS"}).status_code == 422

    defaults = {"age_band": "35_PLUS", "age_band_detail": "35_39", "household_size": 2, "employment_type": "EMPLOYED"}
    draft = client.post(DESIGNS, headers=headers, json={"title": "프로필 기본값"}).json()["data"]["design"]
    assert draft["profile"] == defaults
    override = client.post(DESIGNS, headers=headers, json={"title": "직접 입력", "profile": {"age_band_detail": "UNDER_20"}})
    assert override.status_code == 201
    assert override.json()["data"]["design"]["profile"]["age_band_detail"] == "UNDER_20"
    assert override.json()["data"]["design"]["profile"]["age_band"] is None
    cleared = client.patch(ME, headers=headers, json={"age_band_detail": None, "employment_type": None})
    user = cleared.json()["data"]["user"]
    assert (user["age_band"], user["age_band_detail"], user["household_size"], user["employment_type"]) == (
        "35_PLUS", None, 2, None,
    )
    path = f"{DESIGNS}/{draft['design_id']}"
    assert client.get(path, headers=headers).json()["data"]["design"]["profile"] == defaults

    saved = client.patch(path, headers=headers, json={
        "version": 1, "profile": {"household_size": 1}, "emergency_reserve_won": 0, "savings_goal_won": 230_000,
    })
    assert saved.status_code == 200
    data = saved.json()["data"]["design"]
    assert data["profile"] == {**defaults, "household_size": 1}
    assert (data["emergency_reserve_won"], data["savings_goal_won"], data["version"]) == (0, 230_000, 2)
    removed = client.patch(path, headers=headers, json={"version": 2, "profile": None, "savings_goal_won": None})
    data = removed.json()["data"]["design"]
    assert (data["profile"], data["emergency_reserve_won"], data["savings_goal_won"]) == (None, 0, None)
    assert client.get(path, headers=headers).json()["data"]["design"] == data


def test_expense_total_and_typed_location_selections_round_trip(client):
    headers = bearer(login(client)["tokens"])
    design_id = client.post(DESIGNS, headers=headers, json={"title": "지역·지출"}).json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"
    expenses = [{"category": "FOOD", "monthly_amount": 350_000}, {"category": "TRANSPORT", "monthly_amount": 80_000}]
    saved = client.put(f"{path}/expenses", headers=headers, json={"version": 1, "expenses": expenses})
    assert saved.status_code == 200 and saved.json()["data"]["total_won"] == 430_000

    selections = [
        {"region_level": "SIGUNGU", "region_code": "11620"},
        {"region_level": "ADMIN_DONG", "region_code": "1111051500"},
        {"region_level": "LEGAL_DONG", "region_code": "1111010100"},
    ]
    for selection in ({"region_level": "ADMIN_DONG", "region_code": "1111010100"},
                      {"region_level": "LEGAL_DONG", "region_code": "1111051500"},
                      {"region_level": "SIGUNGU", "region_code": "41110"}):
        rejected = client.put(f"{path}/location", headers=headers, json={
            "version": 2, "location": {"region_selections": [selection]},
        })
        assert rejected.status_code == 422 and rejected.json()["error"]["code"] == "INVALID_LOCATION"
    response = client.put(f"{path}/location", headers=headers, json={
        "version": 2, "location": {"region_selections": [*selections, selections[0]]},
    })
    assert response.status_code == 200
    expected = {"selected_dong_ids": [], "region_selections": selections}
    assert response.json()["data"]["location"] == expected
    assert client.get(path, headers=headers).json()["data"]["location"] == expected


def test_active_revision_is_owned_and_draft_edits_do_not_change_snapshot(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    own_id, other_id = (UUID(client.post(DESIGNS, headers=headers, json={"title": "확정본 테스트"})
                             .json()["data"]["design"]["design_id"]) for headers in (owner, other))
    sessions = client.app.state.session_factory
    with sessions.begin() as db:
        revision_id = confirmed_snapshot(db, own_id).revision_id
    with pytest.raises(IntegrityError), sessions.begin() as db:
        db.get(Design, other_id).active_revision_id = revision_id

    path = f"{DESIGNS}/{own_id}"
    snapshot = client.get(path, headers=owner).json()["data"]["active_revision"]
    assert snapshot["revision_id"] == str(revision_id)
    assert snapshot["calculation"]["data_status"] == "ESTIMATED"
    assert client.get(DESIGNS, headers=owner).json()["data"]["items"][0]["active_revision_id"] == str(revision_id)
    assert client.get(DESIGNS, headers=other).json()["data"]["items"][0]["active_revision_id"] is None
    assert client.get(path, headers=other).status_code == 404
    assert client.patch(path, headers=owner, json={"version": 1, "assets": 2_000_000}).status_code == 200
    data = client.get(path, headers=owner).json()["data"]
    assert data["design"]["assets"] == 2_000_000 and data["active_revision"] == snapshot


def test_missing_expenses_checks_saved_zeroes_and_does_not_mutate_design(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    design_id = client.post(DESIGNS, headers=owner, json={"title": "누락 검사 테스트"}).json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"
    check = f"{path}/missing-expenses/check"
    assert client.post(check).status_code == 401
    forbidden = client.post(check, headers=other)
    assert forbidden.status_code == 404 and forbidden.json()["error"]["code"] == "DESIGN_NOT_FOUND"
    stored = [{"category": code, "monthly_amount": 0} for code in ("FOOD", "TRANSPORT")]
    assert client.put(f"{path}/expenses", headers=owner, json={"version": 1, "expenses": stored}).status_code == 200
    response = client.post(check, headers=owner)
    assert response.status_code == 200
    assert response.json()["data"] == {"missing_categories": ["TELECOM"], "guides": [], "is_complete": False}
    stored.append({"category": "TELECOM", "monthly_amount": 0})
    assert client.put(f"{path}/expenses", headers=owner, json={"version": 2, "expenses": stored}).status_code == 200
    before = client.get(path, headers=owner).json()["data"]
    assert client.post(check, headers=owner).json()["data"] == {
        "missing_categories": [], "guides": [], "is_complete": True,
    }
    assert client.get(path, headers=owner).json()["data"] == before


def test_calculate_v21_budget_and_save_snapshot_for_current_version(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    design_id = client.post(DESIGNS, headers=owner, json={"title": "독립설계 계산 테스트"}).json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"
    url = f"{path}/calculate"
    incomplete = client.post(url, headers=owner, json={"version": 1})
    assert incomplete.status_code == 422 and incomplete.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    assert client.post(url, headers=other, json={"version": 1}).json()["error"]["code"] == "DESIGN_NOT_FOUND"

    assert client.patch(path, headers=owner, json={
        "version": 1, "assets": 10_000_000, "monthly_income": 2_500_000, "income_type": "ACTUAL",
        "emergency_reserve_won": 1_000_000, "savings_goal_won": 500_000,
    }).status_code == 200
    expenses = [{"category": key, "monthly_amount": amount} for key, amount in {
        "FOOD": 650_000, "TRANSPORT": 100_000, "TELECOM": 50_000, "INSURANCE": 100_000,
        "UTILITIES": 100_000, "MANAGEMENT_FEE": 300_000, "LOAN_REPAYMENT": 0,
    }.items()]
    assert client.put(f"{path}/expenses", headers=owner, json={"version": 2, "expenses": expenses}).status_code == 200
    assert client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": 3, "housing": {"max_deposit": 10_000_000, "rent_limit_won": 400_000, "housing_types": ["APARTMENT"]},
    }).status_code == 200
    stale = client.post(url, headers=owner, json={"version": 3})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    no_pair = client.post(url, headers=owner, json={"version": 4, "target_deposit_won": 2_000_000})
    assert no_pair.status_code == 422 and no_pair.json()["error"]["code"] == "INVALID_INPUT"
    calculated = client.post(url, headers=owner, json={"version": 4, "other_initial_cost_won": 300_000})
    assert calculated.status_code == 200, calculated.text
    budget = calculated.json()["data"]["calculation"]
    assert budget["available_monthly_rent"] == 700_000
    assert budget["brokerage_fee"] == 200_000 and budget["initial_cost"] == 10_500_000
    assert budget["shortfall_won"] == 1_500_000 and budget["preparation_months"] is None
    assert budget["data_status"] == "ESTIMATED"
    assert client.get(path, headers=owner).json()["data"]["design"]["calculation_stale"] is False
    result = client.post(url, headers=owner, json={
        "version": 4, "other_initial_cost_won": 300_000, "pre_move_monthly_savings_won": 550_000,
    })
    assert result.json()["data"]["calculation"]["preparation_months"] == 3
    with client.app.state.session_factory() as db:
        snapshot = db.get(DesignCalculation, (UUID(design_id), 4))
        assert snapshot.input["pre_move_monthly_savings_won"] == 550_000
        assert snapshot.calculation == result.json()["data"]["calculation"]
    actual = client.post(url, headers=owner, json={
        "version": 4, "target_deposit_won": 5_000_000, "target_monthly_rent_won": 400_000,
    })
    assert actual.status_code == 200
    actual_budget = actual.json()["data"]["calculation"]
    assert actual_budget["initial_cost"] == 5_165_000
    assert actual_budget["shortfall_won"] == 0 and actual_budget["preparation_months"] is None
    assert client.patch(path, headers=owner, json={"version": 4, "assets": 9_000_000}).status_code == 200
    assert client.get(path, headers=owner).json()["data"]["design"]["calculation_stale"] is True
    assert client.post(url, headers=owner, json={"version": 4}).status_code == 409
    partial_expenses = [{"category": "FOOD", "monthly_amount": 650_000}, {"category": "UTILITIES", "monthly_amount": 0}]
    saved = client.put(f"{path}/expenses", headers=owner, json={"version": 5, "expenses": partial_expenses})
    assert saved.status_code == 200 and saved.json()["data"]["version"] == 6
    partial = client.post(url, headers=owner, json={"version": 6, "other_initial_cost_won": 300_000})
    assert partial.status_code == 200
    budget = partial.json()["data"]["calculation"]
    assert budget["available_monthly_rent"] == 1_350_000
    assert budget["data_status"] == "ESTIMATED"
    warnings = "\n".join(budget["warnings"])
    assert "대출 월 납부액을 입력하지 않아 이번 계산에서 0원으로 가정" in warnings
    assert all(label in warnings for label in ("교통비", "통신비", "보험료", "관리비"))
    assert "공과금" not in warnings
    assert client.get(path, headers=owner).json()["data"]["expenses"] == partial_expenses
    with client.app.state.session_factory() as db:
        assert db.get(DesignCalculation, (UUID(design_id), 6)).input["expenses"] == partial_expenses

    with_loan = [*partial_expenses, {"category": "LOAN_REPAYMENT", "monthly_amount": 100_000}]
    assert client.put(f"{path}/expenses", headers=owner, json={"version": 6, "expenses": with_loan}).status_code == 200
    actual_loan = client.post(url, headers=owner, json={"version": 7}).json()["data"]["calculation"]
    assert actual_loan["available_monthly_rent"] == 1_250_000
    assert all("대출 월 납부액" not in warning for warning in actual_loan["warnings"])


def create_confirmation_draft(
    client,
    headers,
    *,
    missing_telecom=False,
    with_location=True,
):
    draft = client.post(
        DESIGNS,
        headers=headers,
        json={
            "title": "확정 테스트",
            "assets": 10_000_000,
            "monthly_income": 2_500_000,
            "income_type": "ACTUAL",
        },
    )

    assert draft.status_code == 201

    design_id = draft.json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"

    assert client.patch(
        path,
        headers=headers,
        json={
            "version": 1,
            "emergency_reserve_won": 0,
            "savings_goal_won": 0,
        },
    ).status_code == 200

    expenses = [
        {
            "category": code,
            "monthly_amount": 0,
        }
        for code in (
            "FOOD",
            "TRANSPORT",
            "TELECOM",
        )
    ]

    assert client.put(
        f"{path}/expenses",
        headers=headers,
        json={
            "version": 2,
            "expenses": (
                expenses[:-1]
                if missing_telecom
                else expenses
            ),
        },
    ).status_code == 200

    housing = client.put(
        f"{path}/housing-conditions",
        headers=headers,
        json={
            "version": 3,
            "housing": {
                "max_deposit": 12_000_000,
                "rent_limit_won": 400_000,
                "housing_types": ["APARTMENT"],
            },
        },
    )

    assert housing.status_code == 200

    version = housing.json()["data"]["version"]

    if with_location:
        saved = client.put(
            f"{path}/location",
            headers=headers,
            json={
                "version": version,
                "location": {
                    "destination": {
                        "longitude": 127.03,
                        "latitude": 37.5,
                    },
                    "max_commute_minutes": 40,
                },
            },
        )

        assert saved.status_code == 200

        version = saved.json()["data"]["version"]

    return path, version


def test_confirm_rejects_superseded_calculation_and_retry_keeps_same_revision(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version = create_confirmation_draft(client, owner)
    revisions = f"{path}/revisions"
    calculate = f"{path}/calculate"
    assert client.get(revisions, headers=owner).json()["data"] == {"items": [], "next_cursor": None}
    missing = client.post(revisions, headers=owner, json={"version": version, "calculation_id": str(uuid4())})
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    first = client.post(calculate, headers=owner, json={"version": version}).json()["data"]
    assert client.post(calculate, headers=owner, json={"version": version}).json()["data"] == first
    latest = client.post(calculate, headers=owner, json={
        "version": version, "pre_move_monthly_savings_won": 550_000,
    }).json()["data"]
    assert latest["calculation_id"] != first["calculation_id"]

    stale = client.post(revisions, headers=owner, json={"version": version, "calculation_id": first["calculation_id"]})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "VERSION_CONFLICT"
    body = {"version": version, "calculation_id": latest["calculation_id"],
            "budget_overrun_confirmed": True}
    assert client.post(revisions, headers=other, json=body).status_code == 404
    assert client.get(revisions, headers=other).status_code == 404
    saved = client.post(revisions, headers=owner, json=body)
    assert saved.status_code == 201, saved.text
    revision = saved.json()["data"]["revision"]
    assert revision["revision_no"] == 1
    assert revision["calculation"] == latest["calculation"]
    assert revision["input"]["pre_move_monthly_savings_won"] == 550_000
    assert "weights" not in revision["input"] and "weight_id" not in revision
    assert client.post(revisions, headers=owner, json=body).json()["data"]["revision"] == revision
    assert client.get(revisions, headers=owner).json()["data"] == {"items": [revision], "next_cursor": None}
    detail = client.get(path, headers=owner).json()["data"]
    assert detail["design"]["status"] == "CONFIRMED" and detail["active_revision"] == revision
    assert any(item["active_revision_id"] == revision["revision_id"]
               for item in client.get(DESIGNS, headers=owner).json()["data"]["items"])
    repeated = client.post(calculate, headers=owner, json={
        "version": version, "pre_move_monthly_savings_won": 550_000,
    })
    assert repeated.json()["data"]["calculation_id"] == latest["calculation_id"]

    # A later confirmation keeps the original result and does not revive it when the old request is retried.
    assert client.patch(path, headers=owner, json={"version": version, "assets": 11_000_000}).status_code == 200
    newer = client.post(calculate, headers=owner, json={"version": version + 1}).json()["data"]
    saved = client.post(revisions, headers=owner, json={"version": version + 1, "calculation_id": newer["calculation_id"],
                                                                       "budget_overrun_confirmed": True})
    assert saved.status_code == 201
    next_revision = saved.json()["data"]["revision"]
    assert next_revision["revision_no"] == 2
    assert client.post(revisions, headers=owner, json=body).json()["data"]["revision"] == revision
    page = client.get(revisions, headers=owner, params={"limit": 1}).json()["data"]
    assert page["items"] == [next_revision] and page["next_cursor"]
    assert client.get(revisions, headers=owner, params={"cursor": page["next_cursor"]}).json()["data"] == {
        "items": [revision], "next_cursor": None,
    }
    assert client.get(path, headers=owner).json()["data"]["active_revision"] == next_revision
    another = client.post(DESIGNS, headers=owner, json={"title": "다른 설계"}).json()["data"]["design"]["design_id"]
    invalid = client.get(f"{DESIGNS}/{another}/revisions", headers=owner, params={"cursor": page["next_cursor"]})
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_CURSOR"


def test_confirm_requires_basic_expenses_even_when_calculation_can_estimate(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers, missing_telecom=True)
    calculated = client.post(f"{path}/calculate", headers=headers, json={"version": version})
    assert calculated.status_code == 200
    rejected = client.post(f"{path}/revisions", headers=headers, json={
        "version": version, "calculation_id": calculated.json()["data"]["calculation_id"],
    })
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    assert "expenses.TELECOM" in rejected.json()["error"]["message"]
    assert client.get(f"{path}/revisions", headers=headers).json()["data"]["items"] == []
    assert client.patch(path, headers=headers, json={"version": version, "emergency_reserve_won": None}).status_code == 200
    recalculated = client.post(
        f"{path}/calculate", headers=headers, json={"version": version + 1},
    )
    assert recalculated.status_code == 200, recalculated.text
    rejected = client.post(f"{path}/revisions", headers=headers, json={
        "version": version + 1,
        "calculation_id": recalculated.json()["data"]["calculation_id"],
    })
    assert rejected.status_code == 422
    assert rejected.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    message = rejected.json()["error"]["message"]
    assert "expenses.TELECOM" in message
    assert "emergency_reserve_won" not in message
    assert client.get(f"{path}/revisions", headers=headers).json()["data"]["items"] == []


def create_lifestyle_revision(client, headers):
    path, version = create_confirmation_draft(client, headers)
    calculation = client.post(f"{path}/calculate", headers=headers, json={"version": version}).json()["data"]
    confirmed = client.post(f"{path}/revisions", headers=headers, json={
        "version": version, "calculation_id": calculation["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201
    return path, version, confirmed.json()["data"]["revision"]["revision_id"]


def test_extracted_conditions_require_explicit_save_and_weights_do_not_change_budget(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version = create_confirmation_draft(
        client,
        owner,
        with_location=False,
    )
    original = client.get(path, headers=owner).json()["data"]
    before = client.post(f"{path}/calculate", headers=owner, json={"version": version}).json()["data"]
    question = client.post(f"{path}/lifestyle/questions", headers=owner, json={"mode": "conditions"})
    assert question.status_code == 200
    body = {
        "mode": "conditions", "version": version, "question_set_id": question.json()["data"]["question_set_id"],
        "message": "희망 지역은 관악구, 보증금 최대 1000만 원, 월세 50만 원, 통근 45분 이내. 주택 유형은 오피스텔.",
    }
    endpoint = f"{path}/lifestyle/analyze"
    assert client.post(endpoint, headers=other, json=body).status_code == 404
    answer = client.post(endpoint, headers=owner, json=body)
    assert answer.status_code == 200, answer.text
    proposed = answer.json()["data"]["extracted_conditions"]
    assert proposed == {
        "region_names": ["관악구"], "deposit_won": 10_000_000, "monthly_rent_won": 500_000,
        "commute_limit_min": 45, "housing_types": ["OFFICETEL"], "missing_fields": [],
    }
    for rent in ("월세 50만 원은 안 돼요", "월세 50만 원대"):
        unresolved = client.post(endpoint, headers=owner, json={
            **body, "message": f"{rent}. 보증금 최대 1000만 원.",
        })
        assert unresolved.status_code == 200
        conditions = unresolved.json()["data"]["extracted_conditions"]
        assert conditions["monthly_rent_won"] is None and conditions["deposit_won"] == 10_000_000
        assert "monthly_rent_won" in conditions["missing_fields"]
    detail = client.get(path, headers=owner).json()["data"]
    assert detail["housing"] == original["housing"] and "location" not in detail
    assert detail["design"]["version"] == version
    assert client.post(f"{path}/calculate", headers=owner, json={"version": version}).json()["data"] == before
    assert client.put(f"{path}/location", headers=owner, json={
        "version": version,
        "location": {"region_selections": [{"region_code": "11620", "region_level": "SIGUNGU"}],
                     "destination": {"longitude": 127.03, "latitude": 37.5},
                     "max_commute_minutes": proposed["commute_limit_min"]},
    }).status_code == 200
    assert client.post(endpoint, headers=owner, json=body).status_code == 409
    saved = client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": version + 1,
        "housing": {"max_deposit": proposed["deposit_won"], "rent_limit_won": proposed["monthly_rent_won"],
                    "housing_types": proposed["housing_types"]},
    })
    assert saved.status_code == 200
    current = saved.json()["data"]["version"]
    budget = client.post(f"{path}/calculate", headers=owner, json={"version": current}).json()["data"]
    assert budget["calculation_id"] != before["calculation_id"]
    confirmed = client.post(f"{path}/revisions", headers=owner, json={
        "version": current, "calculation_id": budget["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201
    revision = confirmed.json()["data"]["revision"]
    assert revision["input"]["target_monthly_rent_won"] == 500_000
    assert revision["input"]["location"]["region_selections"][0]["region_code"] == "11620"
    assert client.put(f"{path}/weights", headers=owner, json={
        "revision_id": revision["revision_id"], "version": current,
        "weights": {"housing_cost_weight": 0.3, "commute_weight": 0.7, "facility_weight": 0},
    }).status_code == 200
    assert client.post(f"{path}/calculate", headers=owner, json={"version": current}).json()["data"] == budget
    assert client.get(f"{path}/revisions", headers=owner).json()["data"]["items"] == [revision]


def test_lifestyle_questions_analysis_and_confirmed_weights(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version, revision_id = create_lifestyle_revision(client, owner)
    _, _, other_revision = create_lifestyle_revision(client, other)
    questions_url = f"{path}/lifestyle/questions"
    questions = client.post(questions_url, headers=owner, json={"max_questions": 2}).json()["data"]
    assert client.post(questions_url, headers=owner, json={"max_questions": 2}).json()["data"] == questions
    budget_question = questions["questions"][0]
    answer = {"question_id": budget_question["question_id"], "answer": budget_question["options"][0]}
    follow_up = client.post(questions_url, headers=owner, json={
        "answers": [answer], "max_questions": 1,
    }).json()["data"]
    assert follow_up["questions"] == questions["questions"][1:]
    body = {"question_set_id": questions["question_set_id"], "answers": [answer]}
    analysis_url = f"{path}/lifestyle/analyze"
    foreign = client.post(analysis_url, headers=other, json=body)
    assert foreign.status_code == 404
    invalid = client.post(analysis_url, headers=owner, json={**body, "answers": [{**answer, "answer": "개인 정보"}]})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_ANSWERS"

    weights = {"housing_cost_weight": 0.5, "commute_weight": 0.25, "facility_weight": 0.25,
               "facility_weights": {"hospital": 0.5, "pharmacy": 0.5}}

    def provider(request):
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["store"] is False
        inputs = json.loads(payload["messages"][1]["content"])
        assert inputs["answers"] == [{"category": "HOUSING_COST", "answer": answer["answer"]}]
        assert "shopping" not in inputs["facility_codes"]
        suggestion = {"lifestyle_type": "예산 우선", "weights": weights, "rationale": "주거비를 중요하게 골랐어요."}
        return httpx.Response(200, json={"choices": [
            {"finish_reason": "stop", "message": {"content": json.dumps(suggestion)}},
        ]})

    with httpx.Client(transport=httpx.MockTransport(provider)) as http:
        client.app.state.lifestyle_ai = LifestyleAIClient(http, "test-key", "test-model")
        analyzed = client.post(analysis_url, headers=owner, json=body)
    assert analyzed.status_code == 200, analyzed.text
    proposal = analyzed.json()["data"]
    assert proposal["weights"] == weights and proposal["missing_categories"] == ["COMMUTE"]
    with client.app.state.session_factory() as db:
        assert db.get(LifestyleProfile, UUID(proposal["profile_id"])).model_version == "test-model"
        assert db.scalar(select(RecommendationWeights)) is None

    saved_body = {"revision_id": revision_id, "version": version, "weights": proposal["weights"],
                  "lifestyle_profile_id": proposal["profile_id"]}
    url = f"{path}/weights"
    result = client.put(url, headers=owner, json=saved_body)
    assert result.status_code == 200, result.text
    saved = result.json()["data"]
    assert saved["version"] == 1 and saved["weights"] == weights
    assert client.put(url, headers=owner, json=saved_body).json()["data"] == saved
    assert client.put(url, headers=owner, json={**saved_body, "revision_id": other_revision}).status_code == 404
    assert client.put(url, headers=owner, json={**saved_body, "version": version - 1}).json()["error"]["code"] == "VERSION_CONFLICT"
    changed = client.put(url, headers=owner, json={**saved_body, "weights": {**weights, "facility_weight": 0}})
    assert changed.status_code == 200
    assert changed.json()["data"]["version"] == 2 and changed.json()["data"]["weight_id"] != saved["weight_id"]
    assert changed.json()["data"]["weights"]["facility_weights"] is None
    with client.app.state.session_factory() as db:
        assert db.get(RecommendationWeights, UUID(saved["weight_id"])).weights == weights


def test_lifestyle_ai_failure_allows_manual_weights_without_profile(client):
    headers = bearer(login(client)["tokens"])
    path, version, revision_id = create_lifestyle_revision(client, headers)
    questions = client.post(f"{path}/lifestyle/questions", headers=headers, json={"max_questions": 1}).json()["data"]
    question = questions["questions"][0]
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as http:
        client.app.state.lifestyle_ai = LifestyleAIClient(http, "test-key", "test-model")
        failed = client.post(f"{path}/lifestyle/analyze", headers=headers, json={
            "question_set_id": questions["question_set_id"],
            "answers": [{"question_id": question["question_id"], "answer": question["options"][0]}],
        })
    assert failed.status_code == 502 and failed.json()["error"]["code"] == "AI_UPSTREAM_ERROR"
    url = f"{path}/weights"
    weights = {"housing_cost_weight": 0.9, "commute_weight": 0.7, "facility_weight": 0.4,
               "facility_weights": {"hospital": 0.2, "pharmacy": 0.2}}
    request = {"revision_id": revision_id, "version": version, "weights": weights}
    invalid = client.put(url, headers=headers, json={**request, "weights": {**weights, "facility_weights": {"shopping": 1}}})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_WEIGHTS"
    response = client.put(url, headers=headers, json=request)
    assert response.status_code == 200, response.text
    result = response.json()["data"]
    assert result["weights"] == {"housing_cost_weight": 0.45, "commute_weight": 0.35, "facility_weight": 0.2,
                                 "facility_weights": {"hospital": 0.5, "pharmacy": 0.5}}
    with client.app.state.session_factory() as db:
        assert db.scalar(select(LifestyleProfile)) is None
        assert db.get(RecommendationWeights, UUID(result["weight_id"])).lifestyle_profile_id is None


def prepare_recommendation(client, owner, *, location_input=None):
    path, version = create_confirmation_draft(client, owner)
    housing = client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": version, "housing": {
            "max_deposit": 10_000_000, "rent_limit_won": 500_000, "housing_types": ["APARTMENT"],
        },
    })
    assert housing.status_code == 200
    version = housing.json()["data"]["version"]
    location = client.put(f"{path}/location", headers=owner, json={
        "version": version, "location": location_input or {
            "region_selections": [{"region_level": "SIGUNGU", "region_code": "11620"}],
            "destination": {"longitude": 127.03, "latitude": 37.5}, "max_commute_minutes": 40,
        },
    })
    assert location.status_code == 200
    version = location.json()["data"]["version"]
    calculation = client.post(f"{path}/calculate", headers=owner, json={"version": version}).json()["data"]
    confirmed = client.post(f"{path}/revisions", headers=owner, json={
        "version": version, "calculation_id": calculation["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201
    revision_id = confirmed.json()["data"]["revision"]["revision_id"]
    saved = client.put(f"{path}/weights", headers=owner, json={
        "version": version, "revision_id": revision_id,
        "weights": {"housing_cost_weight": 0.45, "commute_weight": 0.35, "facility_weight": 0.2,
                    "facility_weights": {"hospital": 1}},
    })
    assert saved.status_code == 200
    return path, version, revision_id, saved.json()["data"]["weight_id"]


def run_recommendation_job(client, *, fail_once=False):
    with client.app.state.session_factory() as db:
        return process_next_recommendation(db, fail_once=fail_once)


def start_report_recommendation(client, owner, revision_id, weight_id):
    url = "/api/v1/recommendations"
    accepted = client.post(url, headers=owner, json={"revision_id": revision_id, "weight_id": weight_id})
    assert accepted.status_code == 202, accepted.text
    return accepted.json()["data"]["job"]["job_id"]


def recommendation_items(client, owner, job_id):
    response = client.get(f"/api/v1/recommendations/{job_id}/items", headers=owner)
    assert response.status_code == 200, response.text
    return response.json()["data"]["lists"]


def test_sample_cost_comparison_requires_owned_items_and_matching_revision(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = start_report_recommendation(client, owner, revision_id, weight_id)
    assert run_recommendation_job(client)
    _, _, other_revision, other_weight = prepare_recommendation(client, other)
    other_job_id = start_report_recommendation(client, other, other_revision, other_weight)
    assert run_recommendation_job(client)
    _, _, newer_revision, _ = prepare_recommendation(client, owner)

    listings = recommendation_items(client, owner, job_id)
    chosen = next(row for row in listings[0]["items"] if row["admin_dong_id"] == "1162052500")
    low_sample = next(row for listing in listings for row in listing["items"] if row["admin_dong_id"] == "1159053000")
    foreign = recommendation_items(client, other, other_job_id)[0]["items"][0]
    same_dong = next(row for listing in listings[1:] for row in listing["items"]
                     if row["admin_dong_id"] == chosen["admin_dong_id"])
    url = "/api/v1/comparisons"
    payload = {"revision_id": revision_id, "item_ids": [chosen["item_id"], low_sample["item_id"]]}
    response = client.post(url, headers=owner, json=payload)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert client.post(url, headers=owner, json=payload).json()["data"] == data
    actual, unknown = data["items"]
    assert actual["data_status"] == "ESTIMATED" and actual["admin_dong_id"] == "1162052500"
    assert (actual["monthly_cost"], actual["annual_cost"], actual["brokerage_fee"], actual["initial_cost"]) == (
        400_000, 4_800_000, 185_000, 9_185_000,
    )
    assert unknown["data_status"] == "INSUFFICIENT_SAMPLE" and "monthly_cost" not in unknown
    for body, status, code in (
        ({**payload, "item_ids": [foreign["item_id"]]}, 404, "ITEM_NOT_FOUND"),
        ({**payload, "revision_id": newer_revision}, 422, "INVALID_COMPARISON"),
        ({**payload, "item_ids": [chosen["item_id"], same_dong["item_id"]]}, 422, "INVALID_COMPARISON"),
        ({**payload, "item_ids": []}, 422, "INVALID_COMPARISON"),
    ):
        invalid = client.post(url, headers=owner, json=body)
        assert invalid.status_code == status and invalid.json()["error"]["code"] == code
    assert client.post(url, json=payload).status_code == 401


def test_report_worker_preserves_snapshot_and_enforces_report_sources(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    design, version, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = start_report_recommendation(client, owner, revision_id, weight_id)
    url = "/api/v1/reports"
    body = {"revision_id": revision_id, "job_id": job_id, "title": "관악 추천 보고서"}
    queued_source = client.post(url, headers=owner, json=body)
    assert queued_source.status_code == 422 and queued_source.json()["error"]["code"] == "INVALID_REPORT_SOURCE"
    assert run_recommendation_job(client)
    original_lists = recommendation_items(client, owner, job_id)
    original_revision = client.get(design, headers=owner).json()["data"]["active_revision"]
    _, _, foreign_revision, foreign_weight = prepare_recommendation(client, other)
    foreign_job = start_report_recommendation(client, other, foreign_revision, foreign_weight)
    assert run_recommendation_job(client)
    _, _, another_revision, _ = prepare_recommendation(client, owner)
    for invalid_body in ({**body, "job_id": foreign_job}, {**body, "revision_id": another_revision}):
        invalid = client.post(url, headers=owner, json=invalid_body)
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_REPORT_SOURCE"

    created = client.post(url, headers=owner, json=body)
    assert created.status_code == 202, created.text
    accepted = created.json()["data"]
    assert accepted["job"]["status"] == "QUEUED" and accepted["job"]["job_type"] == "REPORT"
    assert accepted["job"]["job_id"] != job_id
    path = f"{url}/{accepted['report_id']}"
    assert client.get(f"{path}/status", headers=owner).json()["data"]["job"] == accepted["job"]
    assert client.get(url, headers=owner).json()["data"]["items"][0]["status"] == "QUEUED"
    pending = client.get(path, headers=owner)
    assert pending.status_code == 409 and pending.json()["error"]["code"] == "REPORT_NOT_READY"
    for target in (path, f"{path}/status"):
        hidden = client.get(target, headers=other)
        assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "REPORT_NOT_FOUND"
    assert client.get(url, headers=other).json()["data"]["items"] == []

    changed = client.patch(design, headers=owner, json={"version": version, "monthly_income": 3_100_000})
    assert changed.status_code == 200
    with client.app.state.session_factory() as db:
        assert process_next_report(db)
    completed = client.get(f"{path}/status", headers=owner).json()["data"]
    assert completed["job"]["status"] == "SUCCEEDED" and completed["version"] == 1
    detail = client.get(path, headers=owner)
    assert detail.status_code == 200 and detail.json()["success"] is True
    saved = detail.json()["data"]
    content = saved["content"]
    assert content["revision_id"] == revision_id and content["job_id"] == job_id
    assert content["calculation"] == original_revision["calculation"] and content["recommendations"] == original_lists
    assert client.get(path, headers=owner, params={"version": 2}).status_code == 404

    updated_after_report = client.patch(design, headers=owner, json={
        "version": changed.json()["data"]["design"]["version"], "savings_goal_won": 450_000,
    })
    assert updated_after_report.status_code == 200
    new_version = updated_after_report.json()["data"]["design"]["version"]
    revised = client.post(f"{design}/calculate", headers=owner, json={"version": new_version}).json()["data"]
    assert revised["calculation"] != content["calculation"]
    confirmed = client.post(f"{design}/revisions", headers=owner,
                            json={"version": new_version, "calculation_id": revised["calculation_id"],
                                  "budget_overrun_confirmed": True})
    assert confirmed.status_code == 201
    assert client.get(path, headers=owner, params={"version": 1}).json()["data"] == saved


def test_report_without_recommendation_and_failed_worker_job(client):
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, _ = prepare_recommendation(client, owner)
    url = "/api/v1/reports"
    first = client.post(url, headers=owner, json={"revision_id": revision_id, "title": "예산만"})
    second = client.post(url, headers=owner, json={"revision_id": revision_id, "title": "실패 확인"})
    assert first.status_code == second.status_code == 202
    first_id, second_id = (response.json()["data"]["report_id"] for response in (first, second))
    page1 = client.get(url, headers=owner, params={"limit": 1}).json()["data"]
    assert page1["items"][0]["report_id"] == second_id
    page2 = client.get(url, headers=owner, params={"limit": 1, "cursor": page1["next_cursor"]}).json()["data"]
    assert page2["items"][0]["report_id"] == first_id
    assert client.get(url, headers=owner, params={"cursor": "invalid"}).json()["error"]["code"] == "INVALID_CURSOR"

    second_job = UUID(second.json()["data"]["job"]["job_id"])
    with client.app.state.session_factory() as db:
        db.get(ReportJob, second_job).source_snapshot = {}
        db.commit()
        assert process_next_report(db) and process_next_report(db) and not process_next_report(db)
    report = client.get(f"{url}/{first_id}", headers=owner).json()["data"]["content"]
    assert report["job_id"] is None and report["recommendations"] is None
    assert report["warnings"][0]["code"] == "RECOMMENDATION_NOT_INCLUDED"
    failed = client.get(f"{url}/{second_id}/status", headers=owner).json()["data"]["job"]
    assert failed["status"] == "FAILED" and failed["error_code"] == "INVALID_REPORT_SOURCE"
    assert client.get(f"{url}/{second_id}", headers=owner).status_code == 409


def guest_example():
    draft = {
        "assets": 9_000_000, "monthly_income": 2_500_000, "income_type": "ACTUAL",
        "emergency_reserve_won": 1_000_000, "savings_goal_won": 300_000,
        "expenses": [{"category": code, "monthly_amount": amount} for code, amount in
                     (("FOOD", 300_000), ("TRANSPORT", 80_000), ("TELECOM", 50_000))],
        "housing": {"max_deposit": 10_000_000, "rent_limit_won": 500_000, "housing_types": ["APARTMENT"]},
        "location": {"region_selections": [{"region_level": "SIGUNGU", "region_code": "11620"}],
                     "destination": {"longitude": 127.03, "latitude": 37.5}, "max_commute_minutes": 40},
    }
    weights = {"housing_cost_weight": 0.45, "commute_weight": 0.35, "facility_weight": 0.2,
               "facility_weights": {"hospital": 1}}
    return draft, weights


def test_guest_preview_recalculates_through_member_apis_only_after_consent(client):
    draft, weights = guest_example()
    calculation_url = "/api/v1/guest/designs/calculate"
    recommendation_url = "/api/v1/guest/recommendations"
    spec = client.get("/openapi.json").json()["paths"]
    assert all(not spec[url]["post"].get("security") for url in (calculation_url, recommendation_url))

    guest_budget = client.post(calculation_url, json={"input": draft})
    assert guest_budget.status_code == 200 and guest_budget.headers["Cache-Control"] == "no-store"
    preview = guest_budget.json()["data"]
    assert set(preview) == {"calculation", "data_version", "formula_version"}
    assert preview["calculation"]["shortfall_won"] == 2_240_000 and preview["calculation"]["preparation_months"] is None
    guest_rank = client.post(recommendation_url, json={"input": draft, "weights": weights})
    assert guest_rank.status_code == 200 and guest_rank.headers["Cache-Control"] == "no-store"
    ranked = guest_rank.json()["data"]
    assert set(ranked) == {"lists", "warnings"} and ranked["warnings"][0]["code"] == "FIXTURE_DATA"
    public_list, = ranked["lists"]
    assert public_list["region_scope"] == "SELECTED" and public_list["list_type"] == "DEFAULT"
    assert 1 <= len(public_list["items"]) <= 3
    assert all(set(row) == {"admin_dong_id", "dong_name", "district_name", "total_rank", "score"} for row in public_list["items"])

    with client.app.state.session_factory() as db:
        for model in (User, AuthSession, Design, DesignCalculation, DesignRevision, RecommendationWeights, RecommendationJob, ChatSession):
            assert db.scalar(select(model).limit(1)) is None

    auth = authorization(client)
    ticket = client.post(f"{AUTH}/kakao", json=auth)
    assert ticket.status_code == 409 and ticket.json()["error"]["code"] == "CONSENT_REQUIRED"
    signup = {"signup_token": ticket.json()["data"]["signup_token"], "flow_token": auth["flow_token"], "consent": CONSENT}
    assert client.post(f"{AUTH}/kakao", json={**signup, "consent": {**CONSENT, "accepted": False}}).status_code == 422
    registered = client.post(f"{AUTH}/kakao", json=signup)
    assert registered.status_code == 200 and registered.json()["data"]["is_new_user"]
    owner = bearer(registered.json()["data"]["tokens"])
    # Login and service consent do not implicitly import anything. The client
    # proceeds with the existing endpoints only after the user agrees to carry over input.
    assert client.get(DESIGNS, headers=owner).json()["data"]["items"] == []
    created = client.post(DESIGNS, headers=owner, json={"title": "비회원 조건 승계 테스트", **{
        key: draft[key] for key in ("assets", "monthly_income", "income_type")
    }})
    assert created.status_code == 201
    path = f"{DESIGNS}/{created.json()['data']['design']['design_id']}"
    prepared = client.patch(path, headers=owner, json={"version": 1, **{
        key: draft[key] for key in ("emergency_reserve_won", "savings_goal_won")
    }})
    assert prepared.status_code == 200
    version = prepared.json()["data"]["design"]["version"]
    for endpoint, key in (("expenses", "expenses"), ("location", "location"), ("housing-conditions", "housing")):
        saved = client.put(f"{path}/{endpoint}", headers=owner, json={"version": version, key: draft[key]})
        assert saved.status_code == 200, saved.text
        version = saved.json()["data"]["version"]
    calculation = client.post(f"{path}/calculate", headers=owner, json={"version": version})
    assert calculation.status_code == 200
    calculated = calculation.json()["data"]
    assert {key: calculated[key] for key in preview} == preview
    confirmation = client.post(f"{path}/revisions", headers=owner, json={
        "version": version, "calculation_id": calculated["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmation.status_code == 201
    revision_id = confirmation.json()["data"]["revision"]["revision_id"]
    saved = client.put(f"{path}/weights", headers=owner, json={"version": version, "revision_id": revision_id, "weights": weights})
    assert saved.status_code == 200
    accepted = client.post("/api/v1/recommendations", headers={**owner, "Idempotency-Key": "guest-approved"},
                           json={"revision_id": revision_id, "weight_id": saved.json()["data"]["weight_id"]})
    assert accepted.status_code == 202
    job_id = accepted.json()["data"]["job"]["job_id"]
    assert run_recommendation_job(client)
    member = client.get(f"/api/v1/recommendations/{job_id}/items", headers=owner).json()["data"]["lists"][0]
    fields = ("admin_dong_id", "total_rank", "score")
    assert [tuple(row[key] for key in fields) for row in public_list["items"]] == [
        tuple(row[key] for key in fields) for row in member["items"]
    ]


def test_guest_recommendation_limit_fallback_and_errors(client, monkeypatch):
    draft, weights = guest_example()
    calc_url = "/api/v1/guest/designs/calculate"
    reco_url = "/api/v1/guest/recommendations"
    result = client.post(reco_url, json={"input": {**draft, "location": {
        "selected_dong_ids": ["1111051500"], "destination": draft["location"]["destination"], "max_commute_minutes": 40,
    }}, "weights": weights})
    assert result.status_code == 200
    listing, = result.json()["data"]["lists"]
    assert listing["region_scope"] == "SEOUL" and len(listing["items"]) == 3
    missing = client.post(calc_url, json={"input": {**draft, "savings_goal_won": None}})
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    invalid = client.post(reco_url, json={"input": {**draft, "location": None}, "weights": weights})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_INPUT"
    monkeypatch.setattr(guest_router, "RECOMMENDATION_TIMEOUT_SECONDS", 0)
    timed_out = client.post(reco_url, json={"input": draft, "weights": weights})
    assert timed_out.status_code == 504 and timed_out.json()["error"]["code"] == "RECOMMENDATION_TIMEOUT"
    client.app.state.guest_limiter = LoginRateLimiter(0)
    for url, body in ((calc_url, {"input": draft}), (reco_url, {"input": draft, "weights": weights})):
        limited = client.post(url, json=body)
        assert limited.status_code == 429 and limited.json()["error"]["code"] == "RATE_LIMITED"


def test_design_and_chat_location_validation_keep_their_api_errors(client):
    owner = bearer(login(client)["tokens"])
    design = client.post(DESIGNS, headers=owner, json={"title": "위치 검증"}).json()["data"]["design"]
    created = client.post("/api/v1/chats", headers=owner, json={"chat_type": "RECOMMENDATION"})
    chat_id = created.json()["data"]["chat"]["chat_id"]
    context_url = f"/api/v1/chats/{chat_id}/context"
    location_url = f"{DESIGNS}/{design['design_id']}/location"
    for location in (
        {"destination": {"longitude": 181, "latitude": 37.5}},
        {"max_commute_minutes": 181},
        {"selected_dong_ids": ["11620"]},
        {"region_selections": [{"region_level": "ADMIN_DONG", "region_code": "11620"}]},
    ):
        rejected_location = client.put(location_url, headers=owner, json={"version": 1, "location": location})
        rejected_context = client.patch(context_url, headers=owner, json={"version": 1, "values": {"location": location}})
        assert rejected_location.status_code == rejected_context.status_code == 422
        assert rejected_location.json()["error"]["code"] == "INVALID_LOCATION"
        assert rejected_context.json()["error"]["code"] == "INVALID_INPUT"
    context = client.get(context_url, headers=owner).json()["data"]["context"]
    assert context["values"] == {} and context["version"] == 1


def test_recommendation_chat_lifecycle_and_context_states(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    design, _, revision_id, _ = prepare_recommendation(client, owner)
    design_id = design.rsplit("/", 1)[1]
    body = {"chat_type": "RECOMMENDATION", "design_id": design_id}
    assert client.post("/api/v1/chats", json=body).status_code == 401
    unauthorized_design = client.post("/api/v1/chats", headers=other, json=body)
    assert unauthorized_design.status_code == 404 and unauthorized_design.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
    created = client.post("/api/v1/chats", headers=owner, json=body)
    assert created.status_code == 201
    chat_id = created.json()["data"]["chat"]["chat_id"]
    path = f"/api/v1/chats/{chat_id}"
    context_url = f"{path}/context"
    messages_url = f"{path}/messages"
    empty = client.get(context_url, headers=owner).json()["data"]["context"]
    assert empty == {"version": 1, "values": {}, "item_statuses": {}}

    message = {"client_message_id": str(uuid4()), "context_version": 1,
               "content": "희망 지역은 관악구, 월세는 50만 원, 보증금 1000만 원. 이메일 me@example.com, 010-1234-5678."}
    sent = client.post(messages_url, headers=owner, json=message)
    assert sent.status_code == 200
    first = sent.json()["data"]
    assert first["user_message"]["content"].endswith("이메일 [가림], [가림].")
    context = first["context"]
    assert context["version"] == 2 and context["item_statuses"]["housing.rent_limit_won"] == "SUGGESTED"
    assert context["values"]["location"]["region_selections"] == [{"region_level": "SIGUNGU", "region_code": "11620"}]
    assert context["values"]["housing"] == {"max_deposit": 10_000_000, "rent_limit_won": 500_000}
    assert client.post(messages_url, headers=owner, json=message).json()["data"] == first
    conflicting = client.post(messages_url, headers=owner, json={**message, "content": "다른 메시지"})
    assert conflicting.status_code == 409 and conflicting.json()["error"]["code"] == "CONTEXT_CONFLICT"

    patched = client.patch(context_url, headers=owner, json={
        "version": 2, "values": {"housing": {"rent_limit_won": 450_000}},
        "item_statuses": {"housing.rent_limit_won": "CONFIRMED", "housing.max_deposit": "DELETED"},
    })
    assert patched.status_code == 200
    next_context = patched.json()["data"]["context"]
    assert next_context["version"] == 3
    assert next_context["item_statuses"]["housing.max_deposit"] == "DELETED"
    assert next_context["values"]["housing"] == {"rent_limit_won": 450_000}
    replay = client.post(messages_url, headers=owner, json=message).json()["data"]
    assert replay["user_message"] == first["user_message"] and replay["context"] == next_context
    assert client.patch(context_url, headers=owner, json={"version": 2, "values": {}}).status_code == 409
    follow_up = {"client_message_id": str(uuid4()), "content": "월세 80만 원, 보증금 3000만 원, 통근 40분 이내."}
    stale = client.post(messages_url, headers=owner, json={**follow_up, "context_version": 2})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "CONTEXT_CONFLICT"
    fresh = client.post(messages_url, headers=owner, json={**follow_up, "context_version": 3})
    assert fresh.status_code == 200
    restored = fresh.json()["data"]["context"]
    assert restored["values"]["housing"] == {"rent_limit_won": 450_000}
    assert restored["values"]["location"]["max_commute_minutes"] == 40

    reconnected = bearer(login(client, "123")["tokens"])
    assert client.get(context_url, headers=reconnected).json()["data"]["context"] == restored
    assert not client.get("/api/v1/chats", headers=other).json()["data"]["items"]
    for method, url, kwargs in (("GET", context_url, {}), ("GET", messages_url, {}), ("DELETE", path, {}),
                                ("PATCH", context_url, {"json": {"version": 4, "values": {}}}),
                                ("POST", messages_url, {"json": follow_up})):
        response = client.request(method, url, headers=other, **kwargs)
        assert response.status_code == 404 and response.json()["error"]["code"] == "CHAT_NOT_FOUND"

    with client.app.state.session_factory() as db:
        turns = list(db.scalars(select(ChatTurn).where(ChatTurn.chat_id == UUID(chat_id)).order_by(ChatTurn.turn_no)))
        assert len(turns) == 2 and "me@example.com" not in turns[0].user_content
    deleted = client.delete(path, headers=owner)
    assert deleted.status_code == 204 and deleted.content == b""
    assert client.get(messages_url, headers=owner).status_code == 404
    assert client.get(context_url, headers=owner).status_code == 404
    assert client.get(design, headers=owner).json()["data"]["active_revision"]["revision_id"] == revision_id
    with client.app.state.session_factory() as db:
        assert db.get(ChatSession, UUID(chat_id)) is None
        assert db.scalar(select(ChatTurn).where(ChatTurn.chat_id == UUID(chat_id))) is None


def test_chat_and_message_pagination_keep_stable_order(client):
    owner = bearer(login(client)["tokens"])
    root = "/api/v1/chats"
    chat_ids = [client.post(root, headers=owner, json={"chat_type": "RECOMMENDATION"}).json()["data"]["chat"]["chat_id"]
                for _ in range(2)]
    messages_url = f"{root}/{chat_ids[0]}/messages"
    for _ in range(2):
        assert client.post(messages_url, headers=owner, json={"content": "안녕하세요", "client_message_id": str(uuid4())}).status_code == 200
    first = client.get(root, headers=owner, params={"limit": 1}).json()["data"]
    second = client.get(root, headers=owner, params={"limit": 1, "cursor": first["next_cursor"]}).json()["data"]
    assert [data["items"][0]["chat_id"] for data in (first, second)] == chat_ids

    cursor = None
    messages = []
    for _ in range(4):
        params = {"limit": 1}
        if cursor is not None:
            params["cursor"] = cursor
        page = client.get(messages_url, headers=owner, params=params).json()["data"]
        messages.extend(page["items"])
        cursor = page.get("next_cursor")
    assert [message["role"] for message in messages] == ["USER", "ASSISTANT", "USER", "ASSISTANT"]
    assert len({message["message_id"] for message in messages}) == 4 and cursor is None
    invalid = client.get(messages_url, headers=owner, params={"cursor": first["next_cursor"]})
    assert invalid.status_code == 400 and invalid.json()["error"]["code"] == "INVALID_CURSOR"


def test_region_and_sample_location_search_feed_design_and_recommendation(client):
    regions_url = "/api/v1/regions"
    search_url = f"{regions_url}/search"
    locations_url = "/api/v1/locations/search"
    for url in (regions_url, search_url, locations_url):
        assert client.get(url, params={"q": "관악"}).status_code == 401
    owner = bearer(login(client)["tokens"])
    response = client.get(regions_url, headers=owner)
    assert response.status_code == 200
    hierarchy = response.json()["data"]
    assert hierarchy["data_version"] == "api_design_v3-region-fixtures-v1"
    dongs = [d for district in hierarchy["items"] for d in district["dongs"]]
    assert {d["admin_dong_id"] for d in dongs} == {candidate.code for candidate in CANDIDATES}
    assert len(dongs) == len(CANDIDATES)

    params = {"q": "관악구", "limit": 1}
    first = client.get(search_url, headers=owner, params=params).json()["data"]
    assert first["items"][0]["dong_name"] == "보라매동"
    second = client.get(search_url, headers=owner, params={**params, "cursor": first["next_cursor"]}).json()["data"]
    assert second["items"][0]["admin_dong_id"] != first["items"][0]["admin_dong_id"]
    exact = client.get(search_url, headers=owner, params={"q": "1162052500"}).json()["data"]
    assert exact == {"items": first["items"]}
    bad_cursor = client.get(search_url, headers=owner, params={**params, "q": "종로", "cursor": first["next_cursor"]})
    assert bad_cursor.status_code == 400 and bad_cursor.json()["error"]["code"] == "INVALID_CURSOR"
    for url in (search_url, locations_url):
        for invalid in ({}, {"q": "  "}, {"q": "x" * 101}, {"q": "관악", "limit": 0}):
            result = client.get(url, headers=owner, params=invalid)
            assert result.status_code == 422 and result.json()["error"]["code"] == "INVALID_QUERY"
        empty = client.get(url, headers=owner, params={"q": "검색 결과 없음"})
        assert empty.status_code == 200 and empty.json()["data"] == {"items": []}

    loc_params = {"q": "테스트", "limit": 1}
    locations = client.get(locations_url, headers=owner, params=loc_params).json()["data"]
    place = locations["items"][0]
    assert place["name"] == "테스트 관악 목적지" and "admin_dong_id" not in place
    more = client.get(locations_url, headers=owner, params={**loc_params, "cursor": locations["next_cursor"]})
    assert more.json()["data"]["items"][0]["name"] == "테스트 동작 목적지"
    location_input = {
        "region_selections": [{"region_level": "SIGUNGU", "region_code": first["items"][0]["district_id"]}],
        "destination_name": place["name"], "destination": place["coordinate"], "max_commute_minutes": 40,
    }
    path, _, revision_id, weight_id = prepare_recommendation(client, owner, location_input=location_input)
    assert client.get(path, headers=owner).json()["data"]["location"] == {"selected_dong_ids": [], **location_input}
    recommendations = "/api/v1/recommendations"
    preview = client.post(f"{recommendations}/candidates", headers=owner, json={"revision_id": revision_id})
    assert preview.status_code == 200 and preview.json()["data"]["selected_count"] == 3
    queued = client.post(recommendations, headers=owner, json={"revision_id": revision_id, "weight_id": weight_id})
    assert queued.status_code == 202
    job_id = queued.json()["data"]["job"]["job_id"]
    assert run_recommendation_job(client) is True
    result = client.get(f"{recommendations}/{job_id}/items", headers=owner)
    assert result.status_code == 200
    rows = result.json()["data"]["lists"][0]
    assert rows["region_scope"] == "SELECTED"
    assert {item["admin_dong_id"] for item in rows["items"]} == {"1162052500", "1162054500"}


def test_recommendation_detail_dong_has_boundary_facilities_and_prices(client):
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    root = "/api/v1/recommendations"
    accepted = client.post(root, headers=owner, json={"revision_id": revision_id, "weight_id": weight_id})
    assert accepted.status_code == 202
    job_id = accepted.json()["data"]["job"]["job_id"]
    assert run_recommendation_job(client) is True
    items = client.get(f"{root}/{job_id}/items", headers=owner).json()["data"]["lists"][0]["items"]
    # Use the identifiers returned by the list/detail flow, as the frontend does.
    item = next(row for row in items if row["admin_dong_id"] == "1162052500")
    detail = client.get(f"{root}/{job_id}/items/{item['item_id']}", headers=owner)
    assert detail.status_code == 200
    dong_id = detail.json()["data"]["item"]["admin_dong_id"]
    region = f"/api/v1/regions/{dong_id}"

    boundary = client.get(f"{region}/boundary", headers=owner)
    assert boundary.status_code == 200
    shape = boundary.json()["data"]
    assert shape["data_status"] == "ESTIMATED" and shape["boundary"]["type"] == "Feature"
    assert shape["boundary"]["properties"]["admin_dong_id"] == dong_id
    assert shape["boundary"]["properties"]["dong_name"] == "보라매동"
    ring = shape["boundary"]["geometry"]["coordinates"][0]
    assert ring[0] == ring[-1] and 126 < ring[0][0] < 128 and 37 < ring[0][1] < 38

    facilities = client.get(f"{region}/facilities", headers=owner, params={"category": "FOOD", "limit": 1})
    assert facilities.status_code == 200
    first = facilities.json()["data"]
    assert first["data_status"] == "ESTIMATED" and first["items"][0]["category"] == "restaurant"
    more = client.get(f"{region}/facilities", headers=owner,
                      params={"category": "FOOD", "limit": 1, "cursor": first["next_cursor"]})
    assert more.status_code == 200 and more.json()["data"]["items"][0]["category"] == "cafe"
    assert "next_cursor" not in more.json()["data"]

    types = [("housing_types", "APARTMENT"), ("housing_types", "MULTI_FAMILY")]
    prices = client.get(f"{region}/price-distribution", headers=owner, params=types)
    assert prices.status_code == 200
    distribution = prices.json()["data"]["distribution"]
    assert distribution["sample_count"] == 64 and distribution["data_status"] == "ESTIMATED"
    assert (distribution["deposit_p25"], distribution["deposit_median"], distribution["deposit_p75"]) == (
        8_000_000, 8_000_000, 9_000_000,
    )
    assert distribution["rent_median"] == 400_000
    narrower = client.get(f"{region}/price-distribution", headers=owner,
                          params=[*types, ("min_deposit", 8_500_000), ("max_area_m2", 25)])
    assert narrower.json()["data"]["distribution"]["sample_count"] == 32

    legal_prices = client.get(f"{region}/legal-dong-prices", headers=owner, params={"housing_types": "APARTMENT"})
    assert legal_prices.status_code == 200
    legal, = legal_prices.json()["data"]["items"]
    assert legal["legal_dong_id"] == "1162010100" and legal["distribution"]["sample_count"] == 36


def test_legal_dong_prices_use_the_same_trades_across_administrative_dongs(client, monkeypatch):
    owner = bearer(login(client)["tokens"])
    bora = "/api/v1/regions/1162052500/legal-dong-prices"
    cheongnim = "/api/v1/regions/1162054500/legal-dong-prices"
    shared_code = "1162010100"
    monkeypatch.setitem(region_details.ADMIN_TO_LEGAL, "1162052500", (shared_code, shared_code))
    params = {"housing_types": "APARTMENT"}
    responses = [client.get(path, headers=owner, params=params) for path in (bora, cheongnim)]
    assert all(response.status_code == 200 for response in responses)
    first, second = (response.json()["data"] for response in responses)
    assert first == second
    assert first["data_version"] == "api_design_v3-legal-price-fixtures-v1"
    legal, = first["items"]
    assert legal["legal_dong_id"] == shared_code and legal["legal_dong_name"] == "봉천동"
    distribution = legal["distribution"]
    assert distribution["sample_count"] == 36 and distribution["data_status"] == "ESTIMATED"
    assert (distribution["deposit_p25"], distribution["deposit_median"], distribution["deposit_p75"]) == (
        8_000_000, 8_000_000, 10_000_000,
    )
    assert (distribution["rent_p25"], distribution["rent_median"], distribution["rent_p75"]) == (420_000, 420_000, 500_000)
    assert (distribution["period_start"], distribution["period_end"]) == ("2026-10-01", "2026-10-31")

    combined = client.get(bora, headers=owner, params=[("housing_types", "APARTMENT"), ("housing_types", "MULTI_FAMILY")])
    assert combined.json()["data"]["items"][0]["distribution"]["sample_count"] == 44
    filtered = client.get(bora, headers=owner, params={**params, "min_deposit": 9_000_000, "max_area_m2": 30})
    assert filtered.json()["data"]["items"][0]["distribution"]["sample_count"] == 16


def test_legal_dong_prices_distinguish_unmapped_missing_and_insufficient_data(client):
    owner = bearer(login(client)["tokens"])
    bora = "/api/v1/regions/1162052500/legal-dong-prices"
    unmapped = "/api/v1/regions/1111053000/legal-dong-prices"
    response = client.get(unmapped, headers=owner)
    assert response.status_code == 200 and response.json()["data"]["items"] == []
    for housing, expected_count, expected_status in (("OFFICETEL", 0, "MISSING_DATA"),
                                                       ("MULTI_FAMILY", 8, "INSUFFICIENT_SAMPLE")):
        response = client.get(bora, headers=owner, params={"housing_types": housing})
        assert response.status_code == 200
        item, = response.json()["data"]["items"]
        assert item["legal_dong_id"] == "1162010100"
        distribution = item["distribution"]
        assert distribution["sample_count"] == expected_count and distribution["data_status"] == expected_status
        assert "deposit_median" not in distribution and "rent_median" not in distribution

    unauthorized = client.get(bora)
    assert unauthorized.status_code == 401 and unauthorized.json()["error"]["code"] == "UNAUTHENTICATED"
    wrong_kind = client.get("/api/v1/regions/1162010100/legal-dong-prices", headers=owner)
    assert wrong_kind.status_code == 404 and wrong_kind.json()["error"]["code"] == "REGION_NOT_FOUND"
    invalid_range = client.get(unmapped, headers=owner, params={"min_deposit": 10, "max_deposit": 1})
    assert invalid_range.status_code == 422 and invalid_range.json()["error"]["code"] == "INVALID_RANGE"


def test_region_detail_endpoints_distinguish_empty_incomplete_and_unavailable_data(client, monkeypatch):
    owner = bearer(login(client)["tokens"])
    bora = "/api/v1/regions/1162052500"
    sangdo = "/api/v1/regions/1159053000"
    for endpoint in ("boundary", "facilities", "price-distribution"):
        response = client.get(f"{bora}/{endpoint}")
        assert response.status_code == 401 and response.json()["error"]["code"] == "UNAUTHENTICATED"
        unknown = client.get(f"/api/v1/regions/1100000000/{endpoint}", headers=owner)
        assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "REGION_NOT_FOUND"

    multi = client.get(f"{sangdo}/boundary", headers=owner).json()["data"]["boundary"]["geometry"]
    assert multi["type"] == "MultiPolygon" and len(multi["coordinates"]) == 2
    assert all(polygon[0][0] == polygon[0][-1] for polygon in multi["coordinates"])
    for category, status in (("pharmacy", "NO_FACILITY"), ("shopping", "MISSING_DATA")):
        response = client.get(f"{bora}/facilities", headers=owner, params={"category": category})
        assert response.status_code == 200
        assert response.json()["data"]["items"] == [] and response.json()["data"]["data_status"] == status
    invalid_facility_cursor = client.get(f"{bora}/facilities", headers=owner, params={"cursor": "bad"})
    assert invalid_facility_cursor.status_code == 422
    assert invalid_facility_cursor.json()["error"]["code"] == "INVALID_INPUT"

    low = client.get(f"{sangdo}/price-distribution", headers=owner, params={"housing_types": "APARTMENT"})
    zero = client.get(f"{sangdo}/price-distribution", headers=owner,
                      params={"housing_types": "APARTMENT", "max_area_m2": 10})
    for response, count, status in ((low, 8, "INSUFFICIENT_SAMPLE"), (zero, 0, "MISSING_DATA")):
        assert response.status_code == 200
        distribution = response.json()["data"]["distribution"]
        assert distribution["sample_count"] == count and distribution["data_status"] == status
        assert "deposit_median" not in distribution and "rent_median" not in distribution
    for params in ({"min_deposit": 10, "max_deposit": 1}, {"min_area_m2": 26, "max_area_m2": 25},
                   {"max_deposit": -1}, {"min_area_m2": "NaN"}):
        invalid = client.get(f"{bora}/price-distribution", headers=owner, params=params)
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_RANGE"

    monkeypatch.setattr(region_details, "BOUNDARIES", {})
    monkeypatch.setattr(region_details, "FACILITY_INVENTORY", {})
    for endpoint, code in (("boundary", "GEOMETRY_UNAVAILABLE"), ("facilities", "DATA_UNAVAILABLE")):
        unavailable = client.get(f"{bora}/{endpoint}", headers=owner)
        assert unavailable.status_code == 503 and unavailable.json()["error"]["code"] == code


def test_kakao_local_address_and_keyword_pages_use_v03_contract(client):
    owner = bearer(login(client)["tokens"])
    path = "/api/v1/locations/search"
    requests = []

    def handle(request):
        assert request.headers["Authorization"] == "KakaoAK local-test-key"
        assert request.url.host == "dapi.kakao.com"
        params = request.url.params
        requests.append((request.url.path, params["query"], params["page"]))
        if params["query"] == "테스트 시간 초과":
            raise httpx.ReadTimeout("local timeout", request=request)
        if params["query"] == "테스트 제공자 오류":
            return httpx.Response(403, json={"error": "forbidden"})
        if request.url.path.endswith("address.json"):
            assert params["analyze_type"] == "exact"
            if params["query"] == "서울 관악구 예시로 10":
                return httpx.Response(200, json={"meta": {"is_end": True}, "documents": [{
                    "address_name": "서울 관악구 예시동 10", "address_type": "ROAD_ADDR",
                    "road_address": {"address_name": "서울 관악구 예시로 10"},
                    "address": {"h_code": "1162052500"}, "x": "127.02", "y": "37.49",
                }]})
            return httpx.Response(200, json={"meta": {"is_end": True}, "documents": []})
        assert request.url.path.endswith("keyword.json")
        places = [{"place_name": "예시역", "address_name": "서울 관악구 예시동 1", "x": "127.03", "y": "37.5"},
                  {"place_name": "서울 밖 역", "address_name": "경기 예시구 1", "x": "127.0", "y": "37.4"}]
        if params["page"] == "2":
            return httpx.Response(200, json={"meta": {"is_end": True}, "documents": places[:1]})
        return httpx.Response(200, json={"meta": {"is_end": False}, "documents": places})

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        client.app.state.kakao_local = KakaoLocalClient(http, "local-test-key")
        address = client.get(path, headers=owner, params={"q": "서울 관악구 예시로 10"}).json()["data"]["items"][0]
        assert address == {"name": "서울 관악구 예시로 10", "address": "서울 관악구 예시로 10",
                           "coordinate": {"longitude": 127.02, "latitude": 37.49}, "admin_dong_id": "1162052500"}
        first = client.get(path, headers=owner, params={"q": "예시역"}).json()["data"]
        assert [p["name"] for p in first["items"]] == ["예시역"]
        assert "admin_dong_id" not in first["items"][0]
        second = client.get(path, headers=owner, params={"q": "예시역", "cursor": first["next_cursor"]})
        assert second.status_code == 200 and "next_cursor" not in second.json()["data"]
        assert [r[0].rsplit("/", 1)[1] for r in requests] == ["address.json", "address.json", "keyword.json", "keyword.json"]
        assert requests[-1][-1] == "2"
        for q, expected in (("테스트 제공자 오류", (502, "LOCATION_UPSTREAM_ERROR")),
                            ("테스트 시간 초과", (504, "LOCATION_TIMEOUT"))):
            response = client.get(path, headers=owner, params={"q": q})
            assert (response.status_code, response.json()["error"]["code"]) == expected


def test_recommendation_lifecycle_freezes_inputs_and_preserves_past_results(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version, revision_id, weight_id = prepare_recommendation(client, owner)
    url = "/api/v1/recommendations"
    preview = client.post(f"{url}/candidates", headers=owner, json={"revision_id": revision_id})
    assert preview.status_code == 200
    assert preview.json()["data"]["candidate_count"] == 7 and preview.json()["data"]["selected_count"] == 3
    assert preview.json()["data"]["warnings"][0]["code"] == "FIXTURE_DATA"
    assert client.post(f"{url}/candidates", headers=other, json={"revision_id": revision_id}).status_code == 422
    assert run_recommendation_job(client) is False

    body = {"revision_id": revision_id, "weight_id": weight_id}
    key = {**owner, "Idempotency-Key": "recommendation-original"}
    original = client.post(url, headers=key, json=body)
    assert original.status_code == 202, original.text
    job = original.json()["data"]["job"]
    job_path = f"{url}/{job['job_id']}"
    assert job["status"] == "QUEUED" and job["progress"] == 0
    assert client.post(url, headers=key, json=body).json()["data"]["job"] == job
    conflict = client.post(url, headers=key, json={"revision_id": revision_id})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "JOB_CONFLICT"
    queued = client.get(f"{job_path}/items", headers=owner)
    assert queued.status_code == 409 and queued.json()["error"]["code"] == "JOB_NOT_COMPLETED"
    assert client.get(job_path, headers=other).json()["error"]["code"] == "JOB_NOT_FOUND"
    assert client.post(f"{job_path}/retry", headers=owner).json()["error"]["code"] == "JOB_NOT_RETRYABLE"

    assert run_recommendation_job(client) is True
    assert client.get(job_path, headers=owner).json()["data"]["job"]["status"] == "SUCCEEDED"
    listing = client.get(f"{job_path}/items", headers=owner).json()["data"]
    assert len(listing["lists"]) == 4 and listing["commute_unknown_count"] == 1
    assert listing["within_limits_count"] == 2
    assert all(len(group["items"]) <= 3 for group in listing["lists"])
    assert "1162056500" not in {item["admin_dong_id"] for group in listing["lists"] for item in group["items"]}
    ranked = {}
    for group in listing["lists"]:
        for item in group["items"]:
            assert ranked.setdefault(item["admin_dong_id"], item["total_rank"]) == item["total_rank"]
    item = listing["lists"][0]["items"][0]
    item_url = f"{job_path}/items/{item['item_id']}"
    detail = client.get(item_url, headers=owner).json()["data"]
    assert detail["item"] == item and detail["score_breakdown"]["total_score"] == item["score"]
    assert detail["representative_points"] and detail["data_version"] == preview.json()["data"]["data_version"]
    assert client.get(item_url, headers=other).status_code == 404

    new_weights = client.put(f"{path}/weights", headers=owner, json={
        "version": version, "revision_id": revision_id,
        "weights": {"housing_cost_weight": 0, "commute_weight": 0, "facility_weight": 1,
                    "facility_weights": {"hospital": 1}},
    }).json()["data"]
    # The original V03 request body remains usable and picks the latest saved weights.
    new_job = client.post(url, headers=owner, json={"revision_id": revision_id}).json()["data"]["job"]
    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, UUID(job["job_id"])).weight_id == UUID(weight_id)
        assert db.get(RecommendationJob, UUID(new_job["job_id"])).weight_id == UUID(new_weights["weight_id"])
    assert run_recommendation_job(client) is True
    new_path = f"{url}/{new_job['job_id']}"
    assert client.get(f"{new_path}/items/{item['item_id']}", headers=owner).json()["error"]["code"] == "ITEM_NOT_FOUND"
    assert client.get(f"{job_path}/items", headers=owner).json()["data"] == listing


def test_failed_recommendation_retry_uses_same_snapshot_and_does_not_duplicate(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    url = "/api/v1/recommendations"
    job = client.post(url, headers=owner, json={"revision_id": revision_id, "weight_id": weight_id}).json()["data"]["job"]
    job_path = f"{url}/{job['job_id']}"
    assert run_recommendation_job(client, fail_once=True) is True
    failed = client.get(job_path, headers=owner).json()["data"]["job"]
    assert failed["status"] == "FAILED" and failed["error_code"] == "INTERNAL_ERROR"
    with client.app.state.session_factory() as db:
        snapshot = db.get(RecommendationJob, UUID(job["job_id"])).snapshot
    retry_url = f"{job_path}/retry"
    assert client.post(retry_url, headers=other).status_code == 404
    key = {**owner, "Idempotency-Key": "recommendation-retry"}
    accepted = client.post(retry_url, headers=key)
    assert accepted.status_code == 202
    new_job = accepted.json()["data"]["job"]
    assert new_job["job_id"] != job["job_id"]
    assert client.post(retry_url, headers=key).json()["data"]["job"] == new_job
    assert client.post(retry_url, headers=owner).json()["data"]["job"] == new_job
    with client.app.state.session_factory() as db:
        retried = db.get(RecommendationJob, UUID(new_job["job_id"]))
        assert retried.snapshot == snapshot and retried.retry_of == UUID(job["job_id"])
        assert len(db.scalars(select(RecommendationJob)).all()) == 2
    assert run_recommendation_job(client) is True
    assert client.get(f"{url}/{new_job['job_id']}/items", headers=owner).status_code == 200
    assert client.get(job_path, headers=owner).json()["data"]["job"] == failed
    assert client.post(f"{url}/{new_job['job_id']}/retry", headers=owner).status_code == 409


@pytest.mark.parametrize(
    "monthly_expenses_won",
    [0, 1_400_000],
)
def test_direct_monthly_expenses(
    client,
    monthly_expenses_won,
):
    headers = bearer(login(client)["tokens"])

    path, version = create_confirmation_draft(
        client, headers
    )

    # 생활비 합계 직접 저장
    response = client.put(
        f"{path}/expenses",
        headers=headers,
        json={
            "version": version,
            "monthly_expenses_won": monthly_expenses_won,
        },
    )

    assert response.status_code == 200

    version += 1
    saved = response.json()["data"]

    assert saved["version"] == version
    assert saved["total_won"] == monthly_expenses_won
    assert saved["monthly_expenses_won"] == monthly_expenses_won
    assert saved["expenses"] == []

    # 상세 조회 검증
    detail = client.get(
        path, headers=headers
    ).json()["data"]

    assert detail["monthly_expenses_won"] == monthly_expenses_won
    assert detail["expenses"] == []

    # 세부 지출 누락 검사
    response = client.post(
        f"{path}/missing-expenses/check",
        headers=headers,
    )

    assert response.status_code == 200
    assert response.json()["data"]["is_complete"] is True

    # 동일 입력 재저장 시 버전 유지
    response = client.put(
        f"{path}/expenses",
        headers=headers,
        json={
            "version": version,
            "monthly_expenses_won": monthly_expenses_won,
        },
    )

    assert response.status_code == 200
    assert response.json()["data"]["version"] == version

    # 기존 예산 계산 로직과 연동 검증
    response = client.post(
        f"{path}/calculate",
        headers=headers,
        json={"version": version},
    )

    assert response.status_code == 200, response.text

    budget = response.json()["data"]["calculation"]

    assert budget["available_monthly_rent"] == (
        2_500_000 - monthly_expenses_won
    )


def test_direct_monthly_expenses_invalid_input(client):
    headers = bearer(login(client)["tokens"])

    created = client.post(
        DESIGNS,
        headers=headers,
        json={"title": "생활비 입력 검증"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]
    path = f"{DESIGNS}/{design['design_id']}"

    invalid_cases = [
        {},
        {"monthly_expenses_won": None},
        {"monthly_expenses_won": -1},
        {"monthly_expenses_won": True},
        {"monthly_expenses_won": "1000000"},
        {
            "monthly_expenses_won": 1_000_000,
            "expenses": [
                {
                    "category": "FOOD",
                    "monthly_amount": 400_000,
                }
            ],
        },
    ]

    for fields in invalid_cases:
        response = client.put(
            f"{path}/expenses",
            headers=headers,
            json={
                "version": design["version"],
                **fields,
            },
        )

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "INVALID_INPUT"

    # 실패한 요청으로 기존 설계가 변경되지 않아야 한다.
    detail = client.get(
        path, headers=headers
    ).json()["data"]

    assert detail["design"]["version"] == design["version"]
    assert detail["expenses"] == []
    assert "monthly_expenses_won" not in detail


class IntegrationBudgetLimitProvider:
    """상한 계산 API 통합 테스트용 Provider."""

    def calculate(self, payload):
        from backend.app.modules.designs.budget_limit_schemas import (
            BudgetLimitResult,
        )

        assert payload.monthly_income_won == 3_000_000
        assert payload.monthly_expenses_won == 1_400_000
        assert payload.monthly_savings_won == 600_000
        assert payload.assets_won is None
        assert payload.emergency_reserve_won is None

        return BudgetLimitResult(
            calculated_rent_limit_won=1_000_000,
            calculated_deposit_limit_won=None,
            raw_monthly_surplus_won=1_000_000,
            effective_monthly_living_expenses_won=1_400_000,
            living_expense_source="DIRECT",
            monthly_shortfall_won=0,
            initial_funding_shortfall_won=None,
            missing_fields=[
                "assets_won",
                "initial_cost_won",
                "emergency_reserve_won",
            ],
            formula_version="2.6",
        )


def test_calculate_budget_limits_without_housing(
    client, monkeypatch
):
    monkeypatch.setattr(
        client.app.state,
        "budget_limit_provider",
        IntegrationBudgetLimitProvider(),
        raising=False,
    )

    headers = bearer(login(client)["tokens"])

    created = client.post(
        DESIGNS,
        headers=headers,
        json={
            "title": "상한 계산 테스트",
            "monthly_income": 3_000_000,
        },
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]
    design_id = design["design_id"]
    path = f"{DESIGNS}/{design_id}"

    updated = client.patch(
        path,
        headers=headers,
        json={
            "version": 1,
            "savings_goal_won": 600_000,
        },
    )

    assert updated.status_code == 200

    saved = client.put(
        f"{path}/expenses",
        headers=headers,
        json={
            "version": 2,
            "monthly_expenses_won": 1_400_000,
        },
    )

    assert saved.status_code == 200

    body = {
        "version": 3,
        "mode": "LIMITS",
    }

    response = client.post(
        f"{path}/calculate",
        headers=headers,
        json=body,
    )

    assert response.status_code == 200, response.text

    data = response.json()["data"]
    calculation = data["calculation"]

    assert data["mode"] == "LIMITS"
    assert data["formula_version"] == "2.6"

    assert calculation["calculated_rent_limit_won"] == 1_000_000
    assert calculation["calculated_deposit_limit_won"] is None

    # DB 스냅샷 저장 검증
    with client.app.state.session_factory() as db:
        snapshot = db.get(
            DesignCalculation,
            (UUID(design_id), 3),
        )

        assert snapshot is not None
        assert snapshot.input["mode"] == "LIMITS"
        assert snapshot.calculation == calculation

    # 동일 입력 재요청 시 계산 ID 유지
    repeated = client.post(
        f"{path}/calculate",
        headers=headers,
        json=body,
    )

    assert repeated.status_code == 200

    assert (
        repeated.json()["data"]["calculation_id"]
        == data["calculation_id"]
    )

    # 상한 계산만으로 설계 확정할 수 없다.
    confirmation = client.post(
        f"{path}/revisions",
        headers=headers,
        json={
            "version": 3,
            "calculation_id": data["calculation_id"],
        },
    )

    assert confirmation.status_code == 422

    assert (
        confirmation.json()["error"]["code"]
        == "INCOMPLETE_DESIGN"
    )

    # 이전 설계 버전 사용 차단
    stale = client.post(
        f"{path}/calculate",
        headers=headers,
        json={
            "version": 2,
            "mode": "LIMITS",
        },
    )

    assert stale.status_code == 409


def test_budget_limit_provider_unavailable(
    client, monkeypatch
):
    monkeypatch.setattr(
        client.app.state,
        "budget_limit_provider",
        None,
        raising=False,
    )

    headers = bearer(login(client)["tokens"])

    created = client.post(
        DESIGNS,
        headers=headers,
        json={
            "title": "모델 서비스 연결 실패",
            "monthly_income": 3_000_000,
        },
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    response = client.post(
        f"{DESIGNS}/{design['design_id']}/calculate",
        headers=headers,
        json={
            "version": design["version"],
            "mode": "LIMITS",
        },
    )

    assert response.status_code == 503

    assert (
        response.json()["error"]["code"]
        == "BUDGET_PROVIDER_UNAVAILABLE"
    )

    with client.app.state.session_factory() as db:
        snapshot = db.get(
            DesignCalculation,
            (
                UUID(design["design_id"]),
                design["version"],
            ),
        )

        assert snapshot is None


@pytest.mark.parametrize(
    "assets, reserve",
    [
        (None, 0),
        (10_000_000, None),
        (None, None),
        (0, 0),
    ],
)
def test_final_budget_optional_assets(
    client,
    assets,
    reserve,
):
    headers = bearer(login(client)["tokens"])

    path, version = create_confirmation_draft(
        client, headers
    )

    updated = client.patch(
        path,
        headers=headers,
        json={
            "version": version,
            "assets": assets,
            "emergency_reserve_won": reserve,
        },
    )

    assert updated.status_code == 200
    version = updated.json()["data"]["design"]["version"]

    response = client.post(
        f"{path}/calculate",
        headers=headers,
        json={
            "version": version,
            "mode": "FINAL",
        },
    )

    assert response.status_code == 200, response.text

    budget = response.json()["data"]["calculation"]

    assert budget["available_monthly_rent"] == 2_500_000
    assert budget["target_deposit_won"] == 12_000_000
    assert budget["target_monthly_rent_won"] == 400_000

    assert budget["monthly_balance_before_rent_won"] == 2_500_000
    assert budget["monthly_balance_after_rent_won"] == 2_100_000

    assert budget["brokerage_fee"] == 208_000
    assert budget["initial_cost"] == 12_208_000

    if assets is None or reserve is None:
        assert budget["max_deposit"] is None
        assert budget["shortfall_won"] is None
        assert budget["preparation_months"] is None

    else:
        assert budget["max_deposit"] == 0
        assert budget["shortfall_won"] == 12_208_000


def test_final_budget_recalculate_after_rent_change(client):
    headers = bearer(login(client)["tokens"])

    path, version = create_confirmation_draft(
        client, headers
    )

    calculate_url = f"{path}/calculate"

    first = client.post(
        calculate_url,
        headers=headers,
        json={"version": version},
    )

    assert first.status_code == 200

    first_data = first.json()["data"]

    # 희망 월세 변경
    updated = client.put(
        f"{path}/housing-conditions",
        headers=headers,
        json={
            "version": version,
            "housing": {
                "housing_types": ["APARTMENT"],
                "max_deposit": 12_000_000,
                "rent_limit_won": 600_000,
            },
        },
    )

    assert updated.status_code == 200

    new_version = updated.json()["data"]["version"]
    assert new_version == version + 1

    detail = client.get(
        path, headers=headers
    ).json()["data"]

    assert detail["design"]["calculation_stale"] is True

    # 변경 이전 버전으로 계산하는 요청은 거부
    stale = client.post(
        calculate_url,
        headers=headers,
        json={"version": version},
    )

    assert stale.status_code == 409

    # 최신 버전으로 재계산
    second = client.post(
        calculate_url,
        headers=headers,
        json={
            "version": new_version,
            "mode": "FINAL",
        },
    )

    assert second.status_code == 200

    second_data = second.json()["data"]
    budget = second_data["calculation"]

    assert (
        second_data["calculation_id"]
        != first_data["calculation_id"]
    )

    assert budget["target_monthly_rent_won"] == 600_000

    # 희망 월세만 변경되었으므로 가용 월세 자체는 동일하다.
    assert budget["available_monthly_rent"] == (
        first_data["calculation"]["available_monthly_rent"]
    )

    assert budget["monthly_balance_after_rent_won"] == 1_900_000
    assert budget["brokerage_fee"] == 288_000

    detail = client.get(
        path, headers=headers
    ).json()["data"]

    assert detail["design"]["calculation_stale"] is False


def test_guest_calculation_with_direct_expenses(client):
    draft, _ = guest_example()

    draft.pop("expenses")

    draft.update({
        "monthly_expenses_won": 430_000,
        "assets": None,
        "emergency_reserve_won": None,
    })

    response = client.post(
        "/api/v1/guest/designs/calculate",
        json={"input": draft},
    )

    assert response.status_code == 200, response.text

    budget = response.json()["data"]["calculation"]

    assert budget["available_monthly_rent"] == 1_770_000
    assert budget["max_deposit"] is None
    assert budget["shortfall_won"] is None

    assert budget["monthly_balance_after_rent_won"] == 1_270_000

    # 비회원 데이터는 DB에 저장하지 않는다.
    with client.app.state.session_factory() as db:
        assert db.scalar(select(Design).limit(1)) is None
        assert db.scalar(
            select(DesignCalculation).limit(1)
        ) is None


def test_confirm_revision_with_optional_assets(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers)

    updated = client.patch(path, headers=headers, json={
        "version": version, "assets": None, "emergency_reserve_won": None,
    })
    assert updated.status_code == 200, updated.text
    version = updated.json()["data"]["design"]["version"]

    saved = client.put(f"{path}/expenses", headers=headers, json={
        "version": version, "monthly_expenses_won": 1_400_000,
    })
    assert saved.status_code == 200, saved.text
    version = saved.json()["data"]["version"]

    calculated = client.post(f"{path}/calculate", headers=headers, json={"version": version})
    assert calculated.status_code == 200, calculated.text
    data = calculated.json()["data"]
    assert data["calculation"]["max_deposit"] is None
    assert data["calculation"]["shortfall_won"] is None

    confirmed = client.post(f"{path}/revisions", headers=headers, json={
        "version": version, "calculation_id": data["calculation_id"],
    })
    assert confirmed.status_code == 201, confirmed.text
    revision = confirmed.json()["data"]["revision"]
    assert revision["input"]["assets"] is None
    assert revision["input"]["emergency_reserve_won"] is None
    assert revision["calculation"]["max_deposit"] is None

    detail = client.get(path, headers=headers).json()["data"]
    assert detail["design"]["status"] == "CONFIRMED"
    assert detail["active_revision"]["revision_id"] == revision["revision_id"]


@pytest.mark.parametrize("location, missing_field", [
    ({}, "location.destination"),
    ({"max_commute_minutes": 40}, "location.destination"),
    ({"destination": {"longitude": 127.03, "latitude": 37.5}}, "location.max_commute_minutes"),
])
def test_confirm_revision_requires_commute_conditions(client, location, missing_field):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers, with_location=False)

    saved = client.put(f"{path}/location", headers=headers, json={
        "version": version, "location": location,
    })
    assert saved.status_code == 200, saved.text
    version = saved.json()["data"]["version"]

    calculated = client.post(f"{path}/calculate", headers=headers, json={"version": version})
    assert calculated.status_code == 200, calculated.text

    rejected = client.post(f"{path}/revisions", headers=headers, json={
        "version": version,
        "calculation_id": calculated.json()["data"]["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert rejected.status_code == 422, rejected.text
    error = rejected.json()["error"]
    assert error["code"] == "INCOMPLETE_DESIGN"
    assert missing_field in error["message"]
    assert client.get(f"{path}/revisions", headers=headers).json()["data"]["items"] == []


def test_confirm_revision_requires_budget_overrun_ack(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers)

    calculated = client.post(f"{path}/calculate", headers=headers, json={"version": version})
    assert calculated.status_code == 200, calculated.text
    body = {"version": version, "calculation_id": calculated.json()["data"]["calculation_id"]}
    url = f"{path}/revisions"

    # 초과 확인이 없거나 False이면 확정하지 않는다.
    for fields in ({}, {"budget_overrun_confirmed": False}):
        rejected = client.post(url, headers=headers, json={**body, **fields})
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["error"]["code"] == "BUDGET_CONFIRMATION_REQUIRED"

    # 문자열 또는 숫자로 전달된 확인값은 허용하지 않는다.
    for invalid_value in ("true", 1):
        invalid = client.post(url, headers=headers, json={**body, "budget_overrun_confirmed": invalid_value})
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["error"]["code"] == "INVALID_INPUT"

    assert client.get(url, headers=headers).json()["data"]["items"] == []
    confirmed = client.post(url, headers=headers, json={**body, "budget_overrun_confirmed": True})
    assert confirmed.status_code == 201, confirmed.text
    revision = confirmed.json()["data"]["revision"]
    assert revision["input"]["budget_overrun_confirmed"] is True


def test_confirm_revision_rejects_different_target_conditions(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers)

    calculated = client.post(f"{path}/calculate", headers=headers, json={
        "version": version, "target_deposit_won": 5_000_000, "target_monthly_rent_won": 300_000,
    })
    assert calculated.status_code == 200, calculated.text

    rejected = client.post(f"{path}/revisions", headers=headers, json={
        "version": version,
        "calculation_id": calculated.json()["data"]["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["error"]["code"] == "FINAL_CONDITIONS_MISMATCH"
    assert client.get(f"{path}/revisions", headers=headers).json()["data"]["items"] == []


def test_confirm_revision_with_confirmed_expense_breakdown(client):
    headers = bearer(login(client)["tokens"])
    path, version = create_confirmation_draft(client, headers, missing_telecom=True)

    calculated = client.post(f"{path}/calculate", headers=headers, json={
        "version": version, "breakdown_confirmed": True,
    })
    assert calculated.status_code == 200, calculated.text

    confirmed = client.post(f"{path}/revisions", headers=headers, json={
        "version": version,
        "calculation_id": calculated.json()["data"]["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201, confirmed.text
    assert confirmed.json()["data"]["revision"]["input"]["breakdown_confirmed"] is True


def seed_market_comparison_data(client, *, active: bool):
    """SQLite 통합 테스트용 실거래 데이터 구성."""

    from backend.app.modules.market_comparison.trade_repository import (
        market_period,
    )

    # API 조회 기준일과 동일하게 한국 날짜를 사용한다.
    as_of_date = (datetime.now(UTC) + timedelta(hours=9)).date()
    contract_date = as_of_date.isoformat()
    period_start, period_end = market_period(as_of_date)

    # 합성 데이터 전용 승인 및 기간 정보.
    manifest = json.dumps({
        "service_eligible": active,
        "rent_coverage": {
            "complete": True,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
        },
    })

    with client.app.state.session_factory() as db:
        connection = db.connection()

        # 실제 서비스와 동일한 스키마 명칭을 사용한다.
        connection.exec_driver_sql(
            "ATTACH DATABASE ':memory:' AS ops"
        )

        connection.exec_driver_sql(
            "ATTACH DATABASE ':memory:' AS core"
        )

        connection.exec_driver_sql("""
            CREATE TABLE ops.data_releases (
                release_id INTEGER PRIMARY KEY,
                active BOOLEAN NOT NULL,
                manifest TEXT NOT NULL
            )
        """)

        connection.exec_driver_sql("""
            CREATE TABLE core.rent_transactions (
                release_id INTEGER NOT NULL,
                record_id TEXT NOT NULL,
                gu TEXT NOT NULL,
                housing_type TEXT NOT NULL,
                contract_date DATE NOT NULL,
                contract_type TEXT NOT NULL,
                rent_type TEXT NOT NULL,
                deposit_won INTEGER NOT NULL,
                monthly_rent_won INTEGER NOT NULL,
                exclusive_area NUMERIC,
                cancellation_status TEXT,

                PRIMARY KEY (
                    release_id,
                    record_id
                )
            )
        """)

        connection.exec_driver_sql("""
            CREATE TABLE core.rent_assignments (
                release_id INTEGER NOT NULL,
                record_id TEXT NOT NULL,
                dong TEXT,
                quality TEXT NOT NULL,

                PRIMARY KEY (
                    release_id,
                    record_id
                )
            )
        """)

        connection.exec_driver_sql(
            """
            INSERT INTO ops.data_releases
            VALUES (?, ?, ?)
            """,
            (1, active, manifest),
        )

        trades = [
            ("trade-1", 800_000, "1168051000"),
            ("trade-2", 1_200_000, "1168051000"),
            ("trade-3", 1_400_000, "1168051000"),
            ("trade-4", 100_000, "1168052100"),
        ]

        for record_id, rent, dong in trades:
            connection.exec_driver_sql(
                """
                INSERT INTO core.rent_transactions
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    1,
                    record_id,
                    "11680",
                    "APARTMENT",
                    contract_date,
                    "NEW",
                    "MONTHLY_RENT",
                    5_000_000,
                    rent,
                    20,
                    "NOT_CANCELLED",
                ),
            )

            connection.exec_driver_sql(
                """
                INSERT INTO core.rent_assignments
                VALUES (?, ?, ?, ?)
                """,
                (
                    1,
                    record_id,
                    dong,
                    "CONFIRMED",
                ),
            )

        db.commit()


@pytest.mark.parametrize("active_release", [True, False])
def test_member_budget_market_comparison_flow(
    client,
    monkeypatch,
    active_release,
):
    """회원 로그인부터 예산 계산 및 시장 비교까지 검증."""

    monkeypatch.setattr(
        client.app.state,
        "budget_limit_provider",
        IntegrationBudgetLimitProvider(),
        raising=False,
    )

    commute_provider = Mock()

    commute_provider.evaluate.return_value = {
        "minutes_by_dong": {
            "1168051000": 30,
            "1168052100": 60,
        },
        "method_version": "integration-test-v1",
        "data_version": "release:1",
    }

    monkeypatch.setattr(
        client.app.state,
        "market_commute_provider",
        commute_provider,
        raising=False,
    )

    # 테스트 전용 기준이며 실제 서비스 정책이 아니다.
    monkeypatch.setattr(
        client.app.state,
        "market_comparison_min_samples",
        3,
        raising=False,
    )

    seed_market_comparison_data(
        client,
        active=active_release,
    )

    # 1. 회원 로그인 및 설계 생성
    owner = bearer(login(client, "123")["tokens"])
    other = bearer(login(client, "456")["tokens"])

    created = client.post(
        DESIGNS,
        headers=owner,
        json={
            "title": "시장 비교 통합 테스트",
            "monthly_income": 3_000_000,
        },
    )

    assert created.status_code == 201, created.text

    design = created.json()["data"]["design"]
    path = f"{DESIGNS}/{design['design_id']}"
    version = design["version"]

    # 2. 월 저축 목표 저장
    updated = client.patch(
        path,
        headers=owner,
        json={
            "version": version,
            "savings_goal_won": 600_000,
        },
    )

    assert updated.status_code == 200, updated.text

    version = updated.json()["data"]["design"]["version"]

    # 3. 월 생활비 합계 저장
    expenses = client.put(
        f"{path}/expenses",
        headers=owner,
        json={
            "version": version,
            "monthly_expenses_won": 1_400_000,
        },
    )

    assert expenses.status_code == 200, expenses.text

    version = expenses.json()["data"]["version"]

    # 4. 희망 월세 미확정 상태의 주거 조건 저장
    housing = client.put(
        f"{path}/housing-conditions",
        headers=owner,
        json={
            "version": version,
            "housing": {
                "housing_types": ["APARTMENT"],
                "max_deposit": 10_000_000,
                "rent_limit_won": None,
            },
        },
    )

    assert housing.status_code == 200, housing.text

    version = housing.json()["data"]["version"]

    # 5. 통근 목적지 및 최대 시간 저장
    location = client.put(
        f"{path}/location",
        headers=owner,
        json={
            "version": version,
            "location": {
                "destination": {
                    "latitude": 37.5,
                    "longitude": 127.03,
                },
                "max_commute_minutes": 40,
            },
        },
    )

    assert location.status_code == 200, location.text

    version = location.json()["data"]["version"]

    # 6. 가용 예산 상한 계산
    calculated = client.post(
        f"{path}/calculate",
        headers=owner,
        json={
            "version": version,
            "mode": "LIMITS",
        },
    )

    assert calculated.status_code == 200, calculated.text

    calculation = calculated.json()["data"]

    assert calculation["calculation"][
        "calculated_rent_limit_won"
    ] == 1_000_000

    body = {
        "version": version,
        "calculation_id": calculation["calculation_id"],
    }

    compare_path = f"{path}/budget/compare"

    # 7. 비인증 사용자 접근 차단
    anonymous = client.post(
        compare_path,
        json=body,
    )

    assert anonymous.status_code == 401

    # 8. 다른 회원의 설계 접근 차단
    forbidden = client.post(
        compare_path,
        headers=other,
        json=body,
    )

    assert forbidden.status_code == 404

    # 9. 잘못된 계산 ID 차단
    stale = client.post(
        compare_path,
        headers=owner,
        json={
            **body,
            "calculation_id": str(uuid4()),
        },
    )

    assert stale.status_code == 409

    commute_provider.evaluate.assert_not_called()

    # 10. 정상 시장 비교 요청
    compared = client.post(
        compare_path,
        headers=owner,
        json=body,
    )

    if not active_release:
        assert compared.status_code == 503

        assert compared.json()["error"]["code"] == (
            "MARKET_DATA_UNAVAILABLE"
        )

        commute_provider.evaluate.assert_not_called()

        return

    assert compared.status_code == 200, compared.text

    result = compared.json()["data"]

    assert result["status"] == "OK"
    assert result["comparison_status"] == "SHORT"
    assert result["comparison_rent_won"] == 1_000_000
    assert result["monthly_rent_q2_won"] == 1_200_000
    assert result["sample_count"] == 3

    assert result["coverage"]["evaluated_regions"] == 2
    assert result["coverage"]["within_regions"] == 1
    assert result["coverage"]["unknown_regions"] == 0

    assert result["scope_status"] == "COMPLETE"
    assert result["data_version"] == "release:1"
    assert result["warnings"] == []

    assert compared.headers["Cache-Control"] == "no-store"

    commute_provider.evaluate.assert_called_once()

    # 11. 시장 비교가 설계 및 계산 스냅샷을 변경하지 않는지 확인
    with client.app.state.session_factory() as db:
        snapshot = db.get(
            DesignCalculation,
            (
                UUID(design["design_id"]),
                version,
            ),
        )

        assert snapshot is not None

        assert str(snapshot.calculation_id) == (
            body["calculation_id"]
        )

        assert snapshot.calculation == calculation["calculation"]


def make_supervisor_response(
    *,
    extracted_values=None,
    next_question_key=None,
    assistant_message="입력하신 조건을 확인해 주세요.",
):
    from backend.app.modules.chats.model_contract import (
        SupervisorResponse,
    )

    return SupervisorResponse(
        intent="COLLECT_CONDITION",
        answer_status="NEEDS_INPUT",
        assistant_message=assistant_message,
        extracted_values=extracted_values or {},
        field_states={},
        next_question_key=next_question_key,
        target_question_key=None,
        handoff_target=None,
        legal_answer_status=None,
        tool_results=[],
    )


def test_member_chat_model_integration(client):
    owner = bearer(
        login(client)["tokens"]
    )

    other = bearer(
        login(client, "456")["tokens"]
    )

    root = "/api/v1/chats"

    created = client.post(
        root,
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
        },
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"]["chat_id"]

    path = f"{root}/{chat_id}/messages"
    context_path = f"{root}/{chat_id}/context"

    provider = Mock()

    provider.respond.return_value = (
        make_supervisor_response(
            extracted_values={
                "monthly_income": 3_000_000,
            },
            next_question_key="monthly_income",
        )
    )

    client.app.state.recommendation_model_provider = (
        provider
    )

    body = {
        "client_message_id": str(uuid4()),
        "context_version": 1,
        "content": (
            "월급은 300만 원입니다. "
            "이메일은 sample@example.com입니다."
        ),
    }

    # 다른 회원은 모델 호출 자체가 불가능하다.
    rejected = client.post(
        path,
        headers=other,
        json=body,
    )

    assert rejected.status_code == 404

    provider.respond.assert_not_called()

    sent = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert sent.status_code == 200, sent.text

    first = sent.json()["data"]

    assert (
        first["context"]["values"]["monthly_income"]
        == 3_000_000
    )

    assert (
        first["context"]["item_statuses"]["monthly_income"]
        == "SUGGESTED"
    )

    assert first["context"]["version"] == 2

    payload = provider.respond.call_args.args[0]

    assert payload.chat_type == "RECOMMEND"
    assert payload.current_question_key == "monthly_income"
    assert payload.recent_messages == []

    assert "sample@example.com" not in (
        payload.message.text
    )

    assert "[가림]" in payload.message.text

    # 동일 메시지 재전송은 모델을 다시 호출하지 않는다.
    replay = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert replay.status_code == 200
    assert replay.json()["data"] == first

    assert provider.respond.call_count == 1

    # 사용자 확인은 별도 PATCH로 처리한다.
    confirmed = client.patch(
        context_path,
        headers=owner,
        json={
            "version": 2,
            "values": {},
            "item_statuses": {
                "monthly_income": "CONFIRMED",
            },
        },
    )

    assert confirmed.status_code == 200

    provider.respond.return_value = (
        make_supervisor_response(
            extracted_values={
                # 확정된 월소득 변경 시도
                "monthly_income": 4_000_000,
                "monthly_expenses_won": 1_400_000,
            },
            next_question_key="monthly_expenses_won",
        )
    )

    follow_up = client.post(
        path,
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": 3,
            "content": "생활비는 월 140만 원입니다.",
        },
    )

    assert follow_up.status_code == 200, (
        follow_up.text
    )

    result = follow_up.json()["data"]

    values = result["context"]["values"]

    assert values["monthly_income"] == 3_000_000
    assert values["monthly_expenses_won"] == 1_400_000

    payload = provider.respond.call_args.args[0]

    assert len(payload.recent_messages) == 2

    assert payload.current_question_key == (
        "monthly_expenses_won"
    )

    assert (
        payload.structured_context.field_states[
            "monthly_income"
        ]
        == "CONFIRMED"
    )


@pytest.mark.parametrize(
    "status, code",
    [
        (504, "MODEL_TIMEOUT"),
        (503, "MODEL_PROVIDER_UNAVAILABLE"),
    ],
)
def test_member_chat_model_failure_does_not_save(
    client,
    status,
    code,
):
    from backend.app.api.errors import ApiError

    owner = bearer(
        login(client)["tokens"]
    )

    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={"chat_type": "RECOMMENDATION"},
    )

    chat_id = created.json()["data"]["chat"]["chat_id"]

    path = f"/api/v1/chats/{chat_id}/messages"

    provider = Mock()

    provider.respond.side_effect = ApiError(
        status,
        code,
        "모델 서버 오류",
    )

    client.app.state.recommendation_model_provider = (
        provider
    )

    body = {
        "client_message_id": str(uuid4()),
        "context_version": 1,
        "content": "월급은 300만 원입니다.",
    }

    failed = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert failed.status_code == status

    assert failed.json()["error"]["code"] == code

    with client.app.state.session_factory() as db:

        chat = db.get(
            ChatSession,
            UUID(chat_id),
        )

        assert chat.context_version == 1
        assert chat.context_entries == {}
        assert chat.last_turn == 0

        assert db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        ) is None

    # 모델 장애가 해소되면 같은 요청으로 재시도 가능
    provider.respond.side_effect = None

    provider.respond.return_value = (
        make_supervisor_response(
            extracted_values={
                "monthly_income": 3_000_000,
            },
            next_question_key="monthly_income",
        )
    )

    retried = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert retried.status_code == 200


def test_member_chat_rejects_stale_model_response(client):
    owner = bearer(
        login(client)["tokens"]
    )

    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={"chat_type": "RECOMMENDATION"},
    )

    chat_id = created.json()["data"]["chat"]["chat_id"]

    path = f"/api/v1/chats/{chat_id}/messages"

    provider = Mock()

    def respond(payload):
        # 모델 응답 대기 중 다른 요청이 컨텍스트를 수정한 상황
        with client.app.state.session_factory() as db:

            chat = db.get(
                ChatSession,
                UUID(chat_id),
            )

            chat.context_entries = {
                "monthly_income": {
                    "status": "CONFIRMED",
                    "value": 3_500_000,
                }
            }

            chat.context_version = 2
            db.commit()

        return make_supervisor_response(
            extracted_values={
                "monthly_income": 3_000_000,
            },
            next_question_key="monthly_income",
        )

    provider.respond.side_effect = respond

    client.app.state.recommendation_model_provider = (
        provider
    )

    result = client.post(
        path,
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": 1,
            "content": "월급은 300만 원입니다.",
        },
    )

    assert result.status_code == 409

    assert result.json()["error"]["code"] == (
        "CONTEXT_CONFLICT"
    )

    with client.app.state.session_factory() as db:

        chat = db.get(
            ChatSession,
            UUID(chat_id),
        )

        assert chat.context_version == 2
        assert chat.last_turn == 0

        assert chat.context_entries[
            "monthly_income"
        ] == {
            "status": "CONFIRMED",
            "value": 3_500_000,
        }


def test_member_chat_uses_verified_budget_snapshot(client):
    from backend.app.integrations.budget_model import (
        BudgetLimitModelClient,
    )

    from backend.app.integrations.recommendation_model import (
        RecommendationModelClient,
    )

    owner = bearer(login(client)["tokens"])

    calls = []

    def model_handler(request):
        assert request.headers["Authorization"] == (
            "Bearer test-service-token"
        )

        payload = json.loads(request.content)

        calls.append({
            "path": request.url.path,
            "payload": payload,
        })

        if request.url.path == "/budget":
            assert payload["monthly_income_won"] == (
                3_000_000
            )

            assert payload["monthly_expenses_won"] == (
                1_400_000
            )

            assert payload["monthly_savings_won"] == (
                600_000
            )

            return httpx.Response(
                200,
                json={
                    "status": "PARTIAL",
                    "data": {
                        "calculated_rent_limit_won": 1_000_000,
                        "calculated_deposit_limit_won": None,
                        "raw_monthly_surplus_won": 1_000_000,
                        "effective_monthly_living_expenses_won": (
                            1_400_000
                        ),
                        "living_expense_source": "DIRECT",
                        "monthly_shortfall_won": 0,
                        "initial_funding_shortfall_won": None,
                        "missing_fields": [
                            "assets_won",
                            "initial_cost_won",
                            "emergency_reserve_won",
                        ],
                        "formula_version": "2.6",
                    },
                    "warnings": [],
                    "error": None,
                },
            )

        assert request.url.path == "/recommend"

        context = payload["structured_context"]

        budget = context.get("verified_budget")

        if budget is not None:
            assert budget[
                "calculated_rent_limit_won"
            ] == 1_000_000

            response = make_supervisor_response(
                assistant_message=(
                    "가용 월세 상한은 100만 원입니다. "
                    "희망 보증금을 알려 주세요."
                ),
                next_question_key="housing.max_deposit",
            )

        else:
            response = make_supervisor_response(
                assistant_message=(
                    "현재 경제 조건으로 예산을 "
                    "다시 계산해 주세요."
                ),
            )

        return httpx.Response(
            200,
            json=response.model_dump(mode="json"),
        )

    with httpx.Client(
        transport=httpx.MockTransport(model_handler),
    ) as model_http:

        client.app.state.budget_limit_provider = (
            BudgetLimitModelClient(
                model_http,
                "https://model.example.test/budget",
                "test-service-token",
            )
        )

        client.app.state.recommendation_model_provider = (
            RecommendationModelClient(
                model_http,
                "https://model.example.test/recommend",
                "test-service-token",
            )
        )

        # 1. 설계 생성
        created = client.post(
            DESIGNS,
            headers=owner,
            json={
                "title": "챗봇 예산 연동 테스트",
                "monthly_income": 3_000_000,
            },
        )

        assert created.status_code == 201

        design = created.json()["data"]["design"]

        design_id = design["design_id"]

        design_path = f"{DESIGNS}/{design_id}"

        version = design["version"]

        # 2. 월 저축 목표 저장
        updated = client.patch(
            design_path,
            headers=owner,
            json={
                "version": version,
                "savings_goal_won": 600_000,
            },
        )

        assert updated.status_code == 200

        version = updated.json()["data"]["design"][
            "version"
        ]

        # 3. 생활비 저장
        expenses = client.put(
            f"{design_path}/expenses",
            headers=owner,
            json={
                "version": version,
                "monthly_expenses_won": 1_400_000,
            },
        )

        assert expenses.status_code == 200

        version = expenses.json()["data"]["version"]

        # 4. 추천 챗봇 생성
        created_chat = client.post(
            "/api/v1/chats",
            headers=owner,
            json={
                "chat_type": "RECOMMENDATION",
                "design_id": design_id,
            },
        )

        assert created_chat.status_code == 201

        chat_id = created_chat.json()["data"]["chat"][
            "chat_id"
        ]

        chat_path = f"/api/v1/chats/{chat_id}"

        # 5. 사용자가 경제 조건을 명시적으로 확인
        confirmed = client.patch(
            f"{chat_path}/context",
            headers=owner,
            json={
                "version": 1,
                "values": {
                    "monthly_income": 3_000_000,
                    "monthly_expenses_won": 1_400_000,
                    "savings_goal_won": 600_000,
                },
                "item_statuses": {
                    "monthly_income": "CONFIRMED",
                    "monthly_expenses_won": "CONFIRMED",
                    "savings_goal_won": "CONFIRMED",
                },
            },
        )

        assert confirmed.status_code == 200

        context_version = confirmed.json()["data"][
            "context"
        ]["version"]

        # 6. API-017 → 실제 HTTP Adapter → R1-T01
        calculated = client.post(
            f"{design_path}/calculate",
            headers=owner,
            json={
                "version": version,
                "mode": "LIMITS",
            },
        )

        assert calculated.status_code == 200, (
            calculated.text
        )

        calculation = calculated.json()["data"]

        assert calculation["calculation"][
            "calculated_rent_limit_won"
        ] == 1_000_000

        # 7. API-068 → 실제 HTTP Adapter → R0
        response = client.post(
            f"{chat_path}/messages",
            headers=owner,
            json={
                "client_message_id": str(uuid4()),
                "context_version": context_version,
                "content": "가용 예산을 알려 주세요.",
            },
        )

        assert response.status_code == 200, response.text

        result = response.json()["data"]

        assert "100만 원" in result[
            "assistant_message"
        ]["content"]

        assert [
            call["path"] for call in calls
        ] == [
            "/budget",
            "/recommend",
        ]

        model_payload = calls[-1]["payload"]

        assert model_payload[
            "current_question_key"
        ] == "housing.max_deposit"

        assert model_payload["structured_context"][
            "verified_budget"
        ]["calculated_rent_limit_won"] == 1_000_000

        # 8. 계산 이후 경제 조건 변경
        changed = client.patch(
            design_path,
            headers=owner,
            json={
                "version": version,
                "savings_goal_won": 700_000,
            },
        )

        assert changed.status_code == 200

        # 9. 기존 예산 계산 근거가 모델에 전달되지 않아야 한다.
        follow_up = client.post(
            f"{chat_path}/messages",
            headers=owner,
            json={
                "client_message_id": str(uuid4()),
                "context_version": context_version,
                "content": "예산을 다시 확인해 주세요.",
            },
        )

        assert follow_up.status_code == 200, (
            follow_up.text
        )

        latest_payload = calls[-1]["payload"]

        assert latest_payload[
            "structured_context"
        ].get("verified_budget") is None

        assert latest_payload[
            "available_actions"
        ] == ["CALCULATE_LIMITS"]

        # 과거 계산 스냅샷은 이력으로 유지한다.
        with client.app.state.session_factory() as db:

            snapshot = db.get(
                DesignCalculation,
                (UUID(design_id), version),
            )

            assert snapshot is not None

            assert str(snapshot.calculation_id) == (
                calculation["calculation_id"]
            )


def test_member_chat_model_mode_requires_provider(
    client,
):
    from dataclasses import replace

    owner = bearer(login(client)["tokens"])

    client.app.state.settings = replace(
        client.app.state.settings,
        recommendation_chat_mode="MODEL",
    )

    client.app.state.recommendation_model_provider = None

    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
        },
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"]["chat_id"]

    response = client.post(
        f"/api/v1/chats/{chat_id}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": 1,
            "content": "월급은 300만 원입니다.",
        },
    )

    assert response.status_code == 503

    assert response.json()["error"]["code"] == (
        "MODEL_PROVIDER_UNAVAILABLE"
    )

    with client.app.state.session_factory() as db:

        chat = db.get(
            ChatSession,
            UUID(chat_id),
        )

        assert chat.last_turn == 0
        assert chat.context_version == 1
        assert chat.context_entries == {}


@pytest.mark.parametrize(
    "invalid_response_type",
    [
        "unknown_question",
        "confirmed_question",
        "invalid_housing_range",
    ],
)
def test_member_chat_rejects_invalid_model_output(
    client,
    invalid_response_type,
):
    owner = bearer(login(client)["tokens"])

    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
        },
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"]["chat_id"]

    path = f"/api/v1/chats/{chat_id}"

    confirmed = client.patch(
        f"{path}/context",
        headers=owner,
        json={
            "version": 1,
            "values": {
                "monthly_income": 3_000_000,
            },
            "item_statuses": {
                "monthly_income": "CONFIRMED",
            },
        },
    )

    assert confirmed.status_code == 200

    before = confirmed.json()["data"]["context"]

    if invalid_response_type == "unknown_question":

        model_response = make_supervisor_response(
            next_question_key="unknown_field",
        )

    elif invalid_response_type == "confirmed_question":

        model_response = make_supervisor_response(
            next_question_key="monthly_income",
        )

    else:

        model_response = make_supervisor_response(
            extracted_values={
                "housing": {
                    "min_deposit": 20_000_000,
                    "max_deposit": 10_000_000,
                },
            },
        )

    provider = Mock()

    provider.respond.return_value = model_response

    client.app.state.recommendation_model_provider = (
        provider
    )

    response = client.post(
        f"{path}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": before["version"],
            "content": "다음 조건을 입력하겠습니다.",
        },
    )

    assert response.status_code == 502

    assert response.json()["error"]["code"] == (
        "INVALID_MODEL_RESPONSE"
    )

    # 잘못된 모델 응답으로 컨텍스트가 변경되면 안 된다.
    current = client.get(
        f"{path}/context",
        headers=owner,
    ).json()["data"]["context"]

    assert current == before

    with client.app.state.session_factory() as db:

        chat = db.get(
            ChatSession,
            UUID(chat_id),
        )

        assert chat.last_turn == 0

        assert db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        ) is None


@pytest.mark.parametrize(
    "scenario",
    [
        "short",
        "sufficient",
        "partial",
        "unavailable",
        "missing_provider",
        "premature_rent_question",
    ],
)
def test_member_chat_market_comparison_integration(
    client,
    scenario,
):
    owner = bearer(login(client)["tokens"])

    income = 3_000_000
    expenses = 1_400_000
    savings = 600_000

    client.app.state.budget_limit_provider = (
        IntegrationBudgetLimitProvider()
    )

    commute_provider = Mock()

    commute_provider.evaluate.return_value = {
        "minutes_by_dong": {
            "1168051000": 30,
            "1168052100": 60,
        },
        "method_version": "integration-test-v1",
        "data_version": "release:1",
    }

    client.app.state.market_commute_provider = (
        None
        if scenario == "missing_provider"
        else commute_provider
    )

    # 합성 테스트 전용 표본 기준
    client.app.state.market_comparison_min_samples = (
        10 if scenario == "partial" else 3
    )

    seed_market_comparison_data(
        client,
        active=(scenario != "unavailable"),
    )

    # 시장 월세가 가용 월세보다 낮은 합성 사례
    if scenario == "sufficient":
        with client.app.state.session_factory() as db:
            db.connection().exec_driver_sql(
                """
                UPDATE core.rent_transactions
                SET monthly_rent_won = 800000
                WHERE record_id IN (
                    'trade-1',
                    'trade-2',
                    'trade-3'
                )
                """
            )
            db.commit()

    # 1. 설계 생성
    created = client.post(
        DESIGNS,
        headers=owner,
        json={
            "title": "챗봇 시장 비교 테스트",
            "monthly_income": income,
        },
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    design_id = design["design_id"]
    design_path = f"{DESIGNS}/{design_id}"

    version = design["version"]

    # 2. 저축 목표 저장
    updated = client.patch(
        design_path,
        headers=owner,
        json={
            "version": version,
            "savings_goal_won": savings,
        },
    )

    assert updated.status_code == 200

    version = updated.json()["data"]["design"][
        "version"
    ]

    # 3. 생활비 합계 저장
    updated = client.put(
        f"{design_path}/expenses",
        headers=owner,
        json={
            "version": version,
            "monthly_expenses_won": expenses,
        },
    )

    assert updated.status_code == 200

    version = updated.json()["data"]["version"]

    housing = {
        "max_deposit": 10_000_000,
        "housing_types": ["APARTMENT"],
    }

    location = {
        "destination": {
            "latitude": 37.5,
            "longitude": 127.03,
        },
        "max_commute_minutes": 40,
    }

    # 4. 주거 조건 저장
    updated = client.put(
        f"{design_path}/housing-conditions",
        headers=owner,
        json={
            "version": version,
            "housing": housing,
        },
    )

    assert updated.status_code == 200

    version = updated.json()["data"]["version"]

    # 5. 통근 조건 저장
    updated = client.put(
        f"{design_path}/location",
        headers=owner,
        json={
            "version": version,
            "location": location,
        },
    )

    assert updated.status_code == 200

    version = updated.json()["data"]["version"]

    # 6. 최신 설계 버전으로 예산 상한 계산
    calculated = client.post(
        f"{design_path}/calculate",
        headers=owner,
        json={
            "version": version,
            "mode": "LIMITS",
        },
    )

    assert calculated.status_code == 200

    # 7. 챗봇 생성
    created = client.post(
        "/api/v1/chats",
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
            "design_id": design_id,
        },
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"][
        "chat_id"
    ]

    chat_path = f"/api/v1/chats/{chat_id}"

    # 8. 챗봇 경제 및 주거 조건 확인
    confirmed = client.patch(
        f"{chat_path}/context",
        headers=owner,
        json={
            "version": 1,
            "values": {
                "monthly_income": income,
                "monthly_expenses_won": expenses,
                "savings_goal_won": savings,
                "housing": housing,
                "location": location,
            },
            "item_statuses": {
                "monthly_income": "CONFIRMED",
                "monthly_expenses_won": "CONFIRMED",
                "savings_goal_won": "CONFIRMED",
                "housing.max_deposit": "CONFIRMED",
                "housing.housing_types": "CONFIRMED",
                "location.destination": "CONFIRMED",
                "location.max_commute_minutes": (
                    "CONFIRMED"
                ),
            },
        },
    )

    assert confirmed.status_code == 200, (
        confirmed.text
    )

    before = confirmed.json()["data"]["context"]

    recommendation_provider = Mock()

    def respond(payload):
        market = (
            payload.structured_context.verified_market
        )

        assert market is not None

        if scenario in {
            "unavailable",
            "missing_provider",
        }:
            assert market.status == "UNAVAILABLE"
            assert market.data is None

            assert payload.available_actions == [
                "COMPARE_MARKET"
            ]

            return make_supervisor_response(
                assistant_message=(
                    "현재 시장 시세를 조회할 수 없습니다."
                )
            )

        assert market.data is not None

        # 모델에 내부 설계 및 계산 ID를 전달하지 않는다.
        assert "design_id" not in market.data.model_dump()
        assert "calculation_id" not in market.data.model_dump()

        if scenario == "partial":
            assert market.status == "PARTIAL"

            assert market.data.comparison_status is None

            assert payload.available_actions == [
                "COMPARE_MARKET"
            ]

            return make_supervisor_response(
                assistant_message=(
                    "거래 표본이 부족하여 "
                    "시장 시세를 확정할 수 없습니다."
                )
            )

        if scenario == "premature_rent_question":
            assert market.status == "PARTIAL"

            return make_supervisor_response(
                next_question_key="housing.rent_limit_won",
            )

        assert market.status == "OK"
        assert market.data.sample_count == 3

        assert payload.current_question_key == (
            "housing.rent_limit_won"
        )

        if scenario == "short":
            assert market.data.comparison_status == (
                "SHORT"
            )

            assert market.data.monthly_rent_q2_won == (
                1_200_000
            )

            message = (
                "가용 월세는 100만 원이며 "
                "시장 월세 중앙값은 120만 원입니다. "
                "희망 월세를 확인해 주세요."
            )

        else:
            assert market.data.comparison_status == (
                "SUFFICIENT"
            )

            assert market.data.monthly_rent_q2_won == (
                800_000
            )

            message = (
                "가용 월세가 시장 월세 중앙값보다 높습니다. "
                "희망 월세를 확인해 주세요."
            )

        return make_supervisor_response(
            assistant_message=message,
            next_question_key="housing.rent_limit_won",
        )

    if scenario == "premature_rent_question":
        client.app.state.market_comparison_min_samples = 10

    recommendation_provider.respond.side_effect = (
        respond
    )

    client.app.state.recommendation_model_provider = (
        recommendation_provider
    )

    # 9. 시장 비교 및 챗봇 응답
    response = client.post(
        f"{chat_path}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": before["version"],
            "content": "현재 조건으로 시장 시세를 알려 주세요.",
        },
    )

    recommendation_provider.respond.assert_called_once()

    if scenario == "premature_rent_question":
        assert response.status_code == 502

        assert response.json()["error"]["code"] == (
            "INVALID_MODEL_RESPONSE"
        )

        with client.app.state.session_factory() as db:
            chat = db.get(ChatSession, UUID(chat_id))
            assert chat.last_turn == 0

        return

    assert response.status_code == 200, response.text

    # 시장 비교 결과가 사용자 입력을 자동 확정하지 않는다.
    assert response.json()["data"]["context"] == before

    if scenario in {
        "unavailable",
        "missing_provider",
    }:
        commute_provider.evaluate.assert_not_called()

    else:
        commute_provider.evaluate.assert_called_once()


def test_member_draft_lifestyle_analysis(client):
    owner = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])

    created = client.post(
        DESIGNS,
        headers=owner,
        json={"title": "생활 유형 초안 분석"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    path = f"{DESIGNS}/{design['design_id']}"

    question_url = f"{path}/lifestyle/questions"
    analyze_url = f"{path}/lifestyle/analyze"

    request_body = {
        "mode": "draft_preferences",
        "version": 1,
        "max_questions": 2,
    }

    # 타인의 설계에는 접근할 수 없다.
    assert client.post(
        question_url,
        headers=other,
        json=request_body,
    ).status_code == 404

    # revision_id 없이 질문 생성
    response = client.post(
        question_url,
        headers=owner,
        json=request_body,
    )

    assert response.status_code == 200, response.text

    questions = response.json()["data"]

    assert questions["version"] == 1
    assert len(questions["questions"]) == 2

    # 같은 버전에서는 동일한 질문 세트를 반환한다.
    repeated = client.post(
        question_url,
        headers=owner,
        json=request_body,
    )

    assert repeated.json()["data"] == questions

    question = questions["questions"][0]

    answer = {
        "question_id": question["question_id"],
        "answer": question["options"][0],
    }

    # 이미 답변한 질문은 다시 제공하지 않는다.
    follow_up = client.post(
        question_url,
        headers=owner,
        json={
            **request_body,
            "answers": [answer],
            "max_questions": 1,
        },
    )

    assert follow_up.status_code == 200

    assert follow_up.json()["data"]["questions"] == (
        questions["questions"][1:]
    )

    provider = Mock()

    provider.analyze.return_value = {
        "lifestyle_type": "예산 우선",
        "rationale": "주거비를 중요하게 선택했습니다.",
        "weights": {
            "housing_cost_weight": 0.45,
            "commute_weight": 0.35,
            "facility_weight": 0.20,
            "facility_weights": {
                "hospital": 0.5,
                "pharmacy": 0.5,
            },
        },
    }

    client.app.state.lifestyle_ai = provider

    body = {
        "mode": "draft_preferences",
        "version": 1,
        "question_set_id": questions["question_set_id"],
        "answers": [answer],
    }

    assert client.post(
        analyze_url,
        headers=other,
        json=body,
    ).status_code == 404

    provider.analyze.assert_not_called()

    analyzed = client.post(
        analyze_url,
        headers=owner,
        json=body,
    )

    assert analyzed.status_code == 200, analyzed.text

    result = analyzed.json()["data"]

    assert result["version"] == 1
    assert result["requires_confirmation"] is True
    assert result["lifestyle_type"] == "예산 우선"

    assert "profile_id" not in result
    assert "weight_id" not in result

    assert result["weights"]["housing_cost_weight"] == (
        0.45
    )

    provider.analyze.assert_called_once()

    # 확정본 및 가중치를 자동 생성하지 않는다.
    with client.app.state.session_factory() as db:

        saved = db.get(
            Design,
            UUID(design["design_id"]),
        )

        assert saved.active_revision_id is None
        assert saved.version == 1

        for model in (
            LifestyleQuestionSet,
            LifestyleProfile,
            RecommendationWeights,
            DesignRevision,
        ):
            assert db.scalar(select(model)) is None


@pytest.mark.parametrize(
    "invalid_type",
    [
        "question_set",
        "question_id",
        "answer",
        "duplicate_answer",
        "stale_version",
    ],
)
def test_member_draft_lifestyle_rejects_invalid_input(
    client,
    invalid_type,
):
    owner = bearer(login(client)["tokens"])

    created = client.post(
        DESIGNS,
        headers=owner,
        json={"title": "초안 생활 유형 검증"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    path = f"{DESIGNS}/{design['design_id']}"

    issued = client.post(
        f"{path}/lifestyle/questions",
        headers=owner,
        json={
            "mode": "draft_preferences",
            "version": 1,
            "max_questions": 1,
        },
    )

    assert issued.status_code == 200

    questions = issued.json()["data"]
    question = questions["questions"][0]

    answer = {
        "question_id": question["question_id"],
        "answer": question["options"][0],
    }

    body = {
        "mode": "draft_preferences",
        "version": 1,
        "question_set_id": questions["question_set_id"],
        "answers": [answer],
    }

    if invalid_type == "question_set":
        body["question_set_id"] = str(uuid4())

    elif invalid_type == "question_id":
        answer["question_id"] = str(uuid4())

    elif invalid_type == "answer":
        answer["answer"] = "존재하지 않는 선택지"

    elif invalid_type == "duplicate_answer":
        body["answers"].append(answer.copy())

    else:
        changed = client.patch(
            path,
            headers=owner,
            json={
                "version": 1,
                "monthly_income": 3_000_000,
            },
        )

        assert changed.status_code == 200

    provider = Mock()
    client.app.state.lifestyle_ai = provider

    rejected = client.post(
        f"{path}/lifestyle/analyze",
        headers=owner,
        json=body,
    )

    assert rejected.status_code == (
        409 if invalid_type == "stale_version" else 422
    )

    provider.analyze.assert_not_called()


@pytest.mark.parametrize(
    "scenario",
    [
        "success",
        "no_data",
        "invalid_evidence",
        "unknown_facility",
        "missing_provider",
        "stale_design",
    ],
)
def test_member_chat_lifestyle_analysis(
    client,
    scenario,
):
    owner = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])

    created = client.post(
        DESIGNS,
        headers=owner,
        json={"title": "대화 기반 생활 유형 분석"},
    )

    assert created.status_code == 201

    design = created.json()["data"]["design"]

    design_id = design["design_id"]
    path = f"{DESIGNS}/{design_id}"

    # 실제 회원 추천 대화 생성
    created_chat = client.post(
        "/api/v1/chats",
        headers=owner,
        json={
            "chat_type": "RECOMMENDATION",
            "design_id": design_id,
        },
    )

    assert created_chat.status_code == 201

    chat_id = created_chat.json()["data"]["chat"][
        "chat_id"
    ]

    chat_path = f"/api/v1/chats/{chat_id}"

    message = client.post(
        f"{chat_path}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "context_version": 1,
            "content": (
                "퇴근 후 운동을 하고 "
                "집에서 고양이를 키웁니다."
            ),
        },
    )

    assert message.status_code == 200, message.text

    user_message_id = message.json()["data"][
        "user_message"
    ]["message_id"]

    provider = Mock()

    def classify(payload):

        assert len(payload.messages) == 1

        assert payload.messages[0].id == (
            user_message_id
        )

        assert payload.messages[0].role == "user"

        assert "고양이" in payload.messages[0].text

        if scenario == "no_data":
            return {
                "status": "NO_DATA",
                "data": None,
                "warnings": [],
                "error": None,
            }

        evidence_id = (
            "fabricated-id"
            if scenario == "invalid_evidence"
            else user_message_id
        )

        return {
            "status": "OK",
            "data": {
                "candidates": [
                    {
                        "type": "health",
                        "evidence_message_ids": [
                            evidence_id
                        ],
                        "rationale": "운동 선호",
                    },
                    {
                        "type": "pet",
                        "evidence_message_ids": [
                            user_message_id
                        ],
                        "rationale": "반려동물 선호",
                    },
                ],
                "missing_categories": [],
                "followup_question": None,
            },
            "warnings": [],
            "error": None,
        }

    def suggest_weights(payload):

        # 모델이 제안한 유형은 자동 확정되지 않는다.
        assert payload.lifestyle_type is None

        assert payload.priority == "commute"

        assert "fitness" in (
            payload.active_facility_codes
        )

        if scenario == "stale_design":

            changed = client.patch(
                path,
                headers=owner,
                json={
                    "version": 1,
                    "monthly_income": 3_000_000,
                },
            )

            assert changed.status_code == 200

        facilities = {
            "fitness": 0.6,
            "animal_hospital": 0.4,
        }

        if scenario == "unknown_facility":

            facilities = {
                "unknown_facility": 0.6,
                "animal_hospital": 0.4,
            }

        return {
            "status": "OK",
            "data": {
                "upper": {
                    "housing_cost": 0.25,
                    "commute": 0.55,
                    "facility": 0.20,
                },
                "facility_weights": facilities,
                "rationale": "운동 및 반려동물 선호 반영",
                "requires_confirmation": True,
                "weight_rule_version": "test-v1",
            },
            "warnings": [],
            "error": None,
        }

    provider.classify.side_effect = classify

    provider.suggest_weights.side_effect = (
        suggest_weights
    )

    client.app.state.lifestyle_model_provider = (
        None
        if scenario == "missing_provider"
        else provider
    )

    body = {
        "mode": "chat_preferences",
        "version": 1,
        "chat_id": chat_id,
        "priority": "commute",
    }

    url = f"{path}/lifestyle/analyze"

    # 다른 회원의 설계 및 대화 분석 차단
    forbidden = client.post(
        url,
        headers=other,
        json=body,
    )

    assert forbidden.status_code == 404

    provider.classify.assert_not_called()

    analyzed = client.post(
        url,
        headers=owner,
        json=body,
    )

    expected_errors = {
        "invalid_evidence": (
            502,
            "INVALID_LIFESTYLE_EVIDENCE",
        ),
        "unknown_facility": (
            502,
            "INVALID_WEIGHT_SUGGESTION",
        ),
        "missing_provider": (
            503,
            "MODEL_PROVIDER_UNAVAILABLE",
        ),
        "stale_design": (
            409,
            "VERSION_CONFLICT",
        ),
    }

    if scenario in expected_errors:

        status, code = expected_errors[scenario]

        assert analyzed.status_code == status, (
            analyzed.text
        )

        assert analyzed.json()["error"]["code"] == code

    else:

        assert analyzed.status_code == 200, (
            analyzed.text
        )

        result = analyzed.json()["data"]

        assert result["requires_confirmation"] is True

        if scenario == "no_data":

            assert result["classification_status"] == (
                "NO_DATA"
            )

            assert result["suggested_weights"] is None

            provider.suggest_weights.assert_not_called()

        else:

            assert result["classification_status"] == "OK"

            assert result["weight_status"] == "OK"

            candidates = result["classification"][
                "candidates"
            ]

            assert [
                item["type"]
                for item in candidates
            ] == ["health", "pet"]

            assert result["suggested_weights"] == {
                "housing_cost_weight": 0.25,
                "commute_weight": 0.55,
                "facility_weight": 0.2,
                "facility_weights": {
                    "fitness": 0.6,
                    "animal_hospital": 0.4,
                },
            }

            provider.suggest_weights.assert_called_once()

    # 어떤 분석 결과도 확정 가중치를 자동 생성하지 않는다.
    with client.app.state.session_factory() as db:

        assert db.scalar(
            select(RecommendationWeights)
        ) is None

        assert db.scalar(
            select(LifestyleProfile)
        ) is None


LATEST_WEIGHTS = "/api/v1/users/me/weights/latest"


def test_latest_weights_without_history(client):

    owner = bearer(login(client)["tokens"])

    assert client.get(
        LATEST_WEIGHTS
    ).status_code == 401

    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.status_code == 200

    assert response.json()["data"] == {
        "status": "NO_HISTORY",
        "latest": None,
    }


def test_latest_weights_across_designs(client):

    owner = bearer(login(client)["tokens"])

    other = bearer(
        login(client, "456")["tokens"]
    )

    path1, version1, revision1 = (
        create_lifestyle_revision(client, owner)
    )

    path2, version2, revision2 = (
        create_lifestyle_revision(client, owner)
    )

    def save_weights(
        path,
        version,
        revision,
        housing,
        commute,
    ):
        body = {
            "version": version,
            "revision_id": revision,
            "weights": {
                "housing_cost_weight": housing,
                "commute_weight": commute,
                "facility_weight": 0,
            },
        }

        result = client.put(
            f"{path}/weights",
            headers=owner,
            json=body,
        )

        assert result.status_code == 200, result.text

        return result.json()["data"], body

    first, _ = save_weights(
        path1, version1, revision1, 0.5, 0.5
    )

    second, _ = save_weights(
        path1, version1, revision1, 0.6, 0.4
    )

    latest, latest_body = save_weights(
        path2, version2, revision2, 0.2, 0.8
    )

    assert second["version"] == 2
    assert latest["version"] == 1

    # 설계별 version이 아닌 실제 저장 시각을 비교한다.
    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.status_code == 200

    result = response.json()["data"]

    assert result["status"] == "AVAILABLE"

    assert result["latest"]["weight_id"] == (
        latest["weight_id"]
    )

    assert result["latest"]["revision_id"] == revision2

    assert result["latest"]["created_at"] is not None

    # 동일 요청은 새 가중치 버전을 생성하지 않는다.
    repeated = client.put(
        f"{path2}/weights",
        headers=owner,
        json=latest_body,
    )

    assert repeated.json()["data"] == latest

    # 타 회원의 가중치는 조회할 수 없다.
    foreign = client.get(
        LATEST_WEIGHTS,
        headers=other,
    )

    assert foreign.json()["data"] == {
        "status": "NO_HISTORY",
        "latest": None,
    }

    # 기존 가중치 이력을 보존한다.
    with client.app.state.session_factory() as db:

        assert db.get(
            RecommendationWeights,
            UUID(first["weight_id"]),
        ) is not None

        assert db.get(
            RecommendationWeights,
            UUID(second["weight_id"]),
        ) is not None


def test_latest_weights_legacy_unknown(client):

    owner = bearer(login(client)["tokens"])

    path, version, revision_id = (
        create_lifestyle_revision(client, owner)
    )

    body = {
        "version": version,
        "revision_id": revision_id,
        "weights": {
            "housing_cost_weight": 0.5,
            "commute_weight": 0.5,
            "facility_weight": 0,
        },
    }

    saved = client.put(
        f"{path}/weights",
        headers=owner,
        json=body,
    )

    assert saved.status_code == 200

    first_id = saved.json()["data"]["weight_id"]

    # 마이그레이션 이전 기록을 재현한다.
    with client.app.state.session_factory() as db:

        item = db.get(
            RecommendationWeights,
            UUID(first_id),
        )

        item.created_at = None

        db.commit()

    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.json()["data"] == {
        "status": "LEGACY_UNKNOWN",
        "latest": None,
    }

    # 사용자가 다시 확정하면 신규 저장 시각을 기록한다.
    renewed = client.put(
        f"{path}/weights",
        headers=owner,
        json=body,
    )

    assert renewed.status_code == 200

    result = renewed.json()["data"]

    assert result["version"] == 2
    assert result["weight_id"] != first_id

    current = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    ).json()["data"]

    assert current["status"] == "AVAILABLE"

    assert current["latest"]["weight_id"] == (
        result["weight_id"]
    )


def test_weights_reject_unconfirmed_revision_changes(
    client,
):

    owner = bearer(login(client)["tokens"])

    path, version, revision_id = (
        create_lifestyle_revision(client, owner)
    )

    changed = client.patch(
        path,
        headers=owner,
        json={
            "version": version,
            "monthly_income": 3_500_000,
        },
    )

    assert changed.status_code == 200

    current_version = changed.json()["data"][
        "design"
    ]["version"]

    rejected = client.put(
        f"{path}/weights",
        headers=owner,
        json={
            "version": current_version,
            "revision_id": revision_id,
            "weights": {
                "housing_cost_weight": 0.5,
                "commute_weight": 0.5,
                "facility_weight": 0,
            },
        },
    )

    assert rejected.status_code == 409

    assert rejected.json()["error"]["code"] == (
        "REVISION_CONFLICT"
    )

    with client.app.state.session_factory() as db:

        assert db.scalar(
            select(RecommendationWeights)
        ) is None


LATEST_WEIGHTS = "/api/v1/users/me/weights/latest"


def test_latest_weights_without_history(client):

    owner = bearer(login(client)["tokens"])

    assert client.get(
        LATEST_WEIGHTS
    ).status_code == 401

    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.status_code == 200

    assert response.json()["data"] == {
        "status": "NO_HISTORY",
        "latest": None,
    }


def test_latest_weights_across_designs(client):

    owner = bearer(login(client)["tokens"])

    other = bearer(
        login(client, "456")["tokens"]
    )

    path1, version1, revision1 = (
        create_lifestyle_revision(client, owner)
    )

    path2, version2, revision2 = (
        create_lifestyle_revision(client, owner)
    )

    def save_weights(
        path,
        version,
        revision,
        housing,
        commute,
    ):
        body = {
            "version": version,
            "revision_id": revision,
            "weights": {
                "housing_cost_weight": housing,
                "commute_weight": commute,
                "facility_weight": 0,
            },
        }

        result = client.put(
            f"{path}/weights",
            headers=owner,
            json=body,
        )

        assert result.status_code == 200, result.text

        return result.json()["data"], body

    first, _ = save_weights(
        path1, version1, revision1, 0.5, 0.5
    )

    second, _ = save_weights(
        path1, version1, revision1, 0.6, 0.4
    )

    latest, latest_body = save_weights(
        path2, version2, revision2, 0.2, 0.8
    )

    assert second["version"] == 2
    assert latest["version"] == 1

    # 설계별 version이 아닌 실제 저장 시각을 비교한다.
    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.status_code == 200

    result = response.json()["data"]

    assert result["status"] == "AVAILABLE"

    assert result["latest"]["weight_id"] == (
        latest["weight_id"]
    )

    assert result["latest"]["revision_id"] == revision2

    assert result["latest"]["created_at"] is not None

    # 동일 요청은 새 가중치 버전을 생성하지 않는다.
    repeated = client.put(
        f"{path2}/weights",
        headers=owner,
        json=latest_body,
    )

    assert repeated.json()["data"] == latest

    # 타 회원의 가중치는 조회할 수 없다.
    foreign = client.get(
        LATEST_WEIGHTS,
        headers=other,
    )

    assert foreign.json()["data"] == {
        "status": "NO_HISTORY",
        "latest": None,
    }

    # 기존 가중치 이력을 보존한다.
    with client.app.state.session_factory() as db:

        assert db.get(
            RecommendationWeights,
            UUID(first["weight_id"]),
        ) is not None

        assert db.get(
            RecommendationWeights,
            UUID(second["weight_id"]),
        ) is not None


def test_latest_weights_legacy_unknown(client):

    owner = bearer(login(client)["tokens"])

    path, version, revision_id = (
        create_lifestyle_revision(client, owner)
    )

    body = {
        "version": version,
        "revision_id": revision_id,
        "weights": {
            "housing_cost_weight": 0.5,
            "commute_weight": 0.5,
            "facility_weight": 0,
        },
    }

    saved = client.put(
        f"{path}/weights",
        headers=owner,
        json=body,
    )

    assert saved.status_code == 200

    first_id = saved.json()["data"]["weight_id"]

    # 마이그레이션 이전 기록을 재현한다.
    with client.app.state.session_factory() as db:

        item = db.get(
            RecommendationWeights,
            UUID(first_id),
        )

        item.created_at = None

        db.commit()

    response = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    )

    assert response.json()["data"] == {
        "status": "LEGACY_UNKNOWN",
        "latest": None,
    }

    # 사용자가 다시 확정하면 신규 저장 시각을 기록한다.
    renewed = client.put(
        f"{path}/weights",
        headers=owner,
        json=body,
    )

    assert renewed.status_code == 200

    result = renewed.json()["data"]

    assert result["version"] == 2
    assert result["weight_id"] != first_id

    current = client.get(
        LATEST_WEIGHTS,
        headers=owner,
    ).json()["data"]

    assert current["status"] == "AVAILABLE"

    assert current["latest"]["weight_id"] == (
        result["weight_id"]
    )


def test_weights_reject_unconfirmed_revision_changes(
    client,
):

    owner = bearer(login(client)["tokens"])

    path, version, revision_id = (
        create_lifestyle_revision(client, owner)
    )

    changed = client.patch(
        path,
        headers=owner,
        json={
            "version": version,
            "monthly_income": 3_500_000,
        },
    )

    assert changed.status_code == 200

    current_version = changed.json()["data"][
        "design"
    ]["version"]

    rejected = client.put(
        f"{path}/weights",
        headers=owner,
        json={
            "version": current_version,
            "revision_id": revision_id,
            "weights": {
                "housing_cost_weight": 0.5,
                "commute_weight": 0.5,
                "facility_weight": 0,
            },
        },
    )

    assert rejected.status_code == 409

    assert rejected.json()["error"]["code"] == (
        "REVISION_CONFLICT"
    )

    with client.app.state.session_factory() as db:

        assert db.scalar(
            select(RecommendationWeights)
        ) is None

def test_development_recommendation_queue_isolation(client):
    from datetime import date
    from pathlib import Path

    from backend.app.modules.recommendations.housing_aggregation import HousingSamplePolicy
    from backend.app.modules.recommendations.job_snapshot import DevelopmentJobProfile
    from backend.app.modules.recommendations.parquet_provider import MappedParquetBinding, PinnedParquet
    from backend.app.modules.recommendations.scoring import RankingPolicy

    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    url = "/api/v1/recommendations"

    # 기존 Fixture Job 생성
    fixture_id = start_report_recommendation(client, owner, revision_id, weight_id)

    # 합성 Provider를 통해 개발 모드 API 및 Worker 분리를 검증한다.
    def source(name):
        return PinnedParquet(Path(name), "0" * 64)

    provider = Mock()
    provider.binding = MappedParquetBinding(
        ledger=source("ledger.parquet"),
        assignments=source("assignments.parquet"),
        price_samples=source("samples.parquet"),
        data_version="test-development-data",
    )
    provider.master = source("master.parquet")
    provider.period_start = date(2025, 12, 1)
    provider.period_end = date(2026, 11, 30)
    provider.geography_reference_date = date(2026, 10, 30)
    provider.expected_region_count = 2
    provider.policy = HousingSamplePolicy(
        include_estimated=False,
        include_unknown_cancellation=False,
        min_sample_count=30,
    )
    provider.load_regions.return_value = {
        "1162052500": "테스트 관악 A",
        "1168051000": "테스트 강남 A",
    }

    profile = DevelopmentJobProfile(
        housing_provider=provider,
        ranking_policy=RankingPolicy(
            formula_version="test-development-formula",
            min_sample_count=30,
            min_dong_matches=10,
            limit=3,
        ),
        legal_to_admin={},
    )
    client.app.state.recommendation_development_profile = profile

    preview = client.post(
        f"{url}/candidates", headers=owner,
        json={"revision_id": revision_id},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["candidate_count"] == 2
    assert preview.json()["data"]["selected_count"] == 1
    assert preview.json()["data"]["data_version"] == "test-development-data"
    assert preview.json()["data"]["warnings"][0]["code"] == "DEVELOPMENT_DATA"

    development_id = start_report_recommendation(
        client, owner, revision_id, weight_id,
    )

    with client.app.state.session_factory() as db:
        fixture = db.get(RecommendationJob, UUID(fixture_id))
        development = db.get(RecommendationJob, UUID(development_id))

        assert "execution_mode" not in fixture.snapshot
        assert development.snapshot["execution_mode"] == "MOCK"
        profile.validate_snapshot(development.snapshot)

    # 기존 Worker는 Fixture Job만 처리해야 한다.
    assert run_recommendation_job(client) is True
    assert run_recommendation_job(client) is False

    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, UUID(fixture_id)).status == "SUCCEEDED"
        assert db.get(RecommendationJob, UUID(development_id)).status == "QUEUED"

    # 신규 Worker는 개발용 Job만 처리한다.
    executor = Mock()
    executor.supports.return_value = True
    executor.execute.return_value = {
        "listing": {
            "lists": [],
            "within_limits_count": 0,
            "commute_unknown_count": 0,
            "warnings": [],
        },
        "details": {},
    }

    with client.app.state.session_factory() as db:
        assert process_next_recommendation(
            db, executor=executor, job_mode="DEVELOPMENT",
        ) is True

    executor.execute.assert_called_once()

    with client.app.state.session_factory() as db:
        development = db.get(RecommendationJob, UUID(development_id))
        assert development.status == "SUCCEEDED"

    with client.app.state.session_factory() as db:
        assert process_next_recommendation(
            db, executor=executor, job_mode="DEVELOPMENT",
        ) is False


def test_development_worker_requires_executor(client):
    with client.app.state.session_factory() as db:
        with pytest.raises(ValueError, match="Development recommendation executor is required"):
            process_next_recommendation(db, job_mode="DEVELOPMENT")


def test_development_running_job_not_reclaimed(client):
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = start_report_recommendation(client, owner, revision_id, weight_id)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, UUID(job_id))
        job.snapshot = {**job.snapshot, "execution_mode": "MOCK"}
        job.status = "RUNNING"
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        job.claim_id = uuid4()
        db.commit()

    executor = Mock()

    with client.app.state.session_factory() as db:
        assert process_next_recommendation(
            db, executor=executor, job_mode="DEVELOPMENT",
        ) is False

    assert run_recommendation_job(client) is False
    executor.execute.assert_not_called()

    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, UUID(job_id)).status == "RUNNING"

def create_running_development_job(client):
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = UUID(start_report_recommendation(client, owner, revision_id, weight_id))
    claim_id = uuid4()

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        job.snapshot = {**job.snapshot, "execution_mode": "MOCK"}
        job.status = "RUNNING"
        job.started_at = datetime.now(UTC) - timedelta(seconds=30)
        job.claim_id = claim_id
        db.commit()

    return owner, job_id, claim_id


def test_development_lease_renewal(client):
    from backend.app.modules.recommendations.lease import renew_development_claim
    owner, job_id, claim_id = create_running_development_job(client)

    with client.app.state.session_factory() as db:
        assert renew_development_claim(db, job_id, uuid4()) is False
        assert renew_development_claim(db, job_id, claim_id) is True

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        assert job.status == "RUNNING"
        assert job.claim_id == claim_id


def test_development_lease_recovery(client):
    from backend.app.modules.recommendations.lease import (
        recover_expired_development_jobs, renew_development_claim,
    )
    owner, job_id, claim_id = create_running_development_job(client)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()

    with client.app.state.session_factory() as db:
        assert renew_development_claim(db, job_id, claim_id) is False
        assert recover_expired_development_jobs(db) == 1
        assert recover_expired_development_jobs(db) == 0

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        assert job.status == "FAILED"
        assert job.error_code == "WORKER_LEASE_EXPIRED"
        assert job.claim_id is None
        assert job.result is None


def test_development_late_completion_is_rejected(client):
    from backend.app.modules.recommendations.service import (
        ClaimedRecommendation, _finish_recommendation,
    )
    owner, job_id, claim_id = create_running_development_job(client)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        snapshot = job.snapshot
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()

    claim = ClaimedRecommendation(job_id, claim_id, snapshot)

    with client.app.state.session_factory() as db:
        _finish_recommendation(db, claim, {"unexpected": True}, None)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        assert job.status == "FAILED"
        assert job.error_code == "WORKER_LEASE_EXPIRED"
        assert job.result is None


def test_development_stale_worker_cannot_overwrite_recovered_job(client):
    from backend.app.modules.recommendations.lease import recover_expired_development_jobs
    from backend.app.modules.recommendations.service import (
        ClaimedRecommendation, _finish_recommendation,
    )
    owner, job_id, claim_id = create_running_development_job(client)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        snapshot = job.snapshot
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()

    with client.app.state.session_factory() as db:
        assert recover_expired_development_jobs(db) == 1

    claim = ClaimedRecommendation(job_id, claim_id, snapshot)

    with client.app.state.session_factory() as db:
        _finish_recommendation(db, claim, {"unexpected": True}, None)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        assert job.status == "FAILED"
        assert job.error_code == "WORKER_LEASE_EXPIRED"
        assert job.result is None


def test_development_recovery_does_not_touch_fixture_job(client):
    from backend.app.modules.recommendations.lease import recover_expired_development_jobs

    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = UUID(start_report_recommendation(client, owner, revision_id, weight_id))

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        job.status = "RUNNING"
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        job.claim_id = uuid4()
        db.commit()

    with client.app.state.session_factory() as db:
        assert recover_expired_development_jobs(db) == 0

    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, job_id).status == "RUNNING"