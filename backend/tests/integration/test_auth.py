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
from backend.app.integrations.lifestyle_ai import LifestyleAIClient
from backend.app.main import create_app
from backend.app.modules.account.deletion import process_next_deletion
from backend.app.modules.account.models import (
    AccountDeletion, AuthSession, DeletionAuthorization, KakaoAccount, KakaoFlow, KakaoSignup,
    PushDevice, User, UserConsent, UserProfile,
)
from backend.app.modules.account.rate_limit import LoginRateLimiter
from backend.app.modules.designs.models import Design, DesignCalculation, DesignRevision, LifestyleProfile, RecommendationWeights
from backend.app.modules.recommendations.models import RecommendationJob
from backend.app.modules.recommendations.service import process_next_recommendation
from backend.app.security import refresh_token_hash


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

    engine = engine.execution_options(schema_translate_map={"account": None, "design": None, "ops": None})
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


def test_housing_rent_limit_required_for_writes_and_legacy_housing_readable(client):
    headers = bearer(login(client)["tokens"])
    design_id = client.post(DESIGNS, headers=headers, json={"title": "기존 주거 조건"}).json()["data"]["design"]["design_id"]
    path = f"{DESIGNS}/{design_id}"
    old_housing = {"min_deposit": 0, "max_deposit": 10_000_000, "housing_types": ["MULTI_FAMILY"]}
    with client.app.state.session_factory.begin() as db:
        db.get(Design, UUID(design_id)).housing = old_housing

    assert client.get(path, headers=headers).json()["data"]["housing"] == old_housing
    invalid = [old_housing] + [{**old_housing, "rent_limit_won": value} for value in (None, -1, "600000", True)]
    for housing in invalid:
        response = client.put(f"{path}/housing-conditions", headers=headers, json={"version": 1, "housing": housing})
        assert response.status_code == 422 and response.json()["error"]["code"] == "INVALID_INPUT"
    assert client.get(path, headers=headers).json()["data"]["housing"] == old_housing

    saved = {**old_housing, "rent_limit_won": 0}
    response = client.put(f"{path}/housing-conditions", headers=headers, json={"version": 1, "housing": saved})
    assert response.status_code == 200 and response.json()["data"] == {"version": 2, "housing": saved}
    assert client.get(path, headers=headers).json()["data"]["housing"] == saved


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


def create_confirmation_draft(client, headers, *, missing_telecom=False):
    draft = client.post(DESIGNS, headers=headers, json={
        "title": "확정 테스트", "assets": 10_000_000, "monthly_income": 2_500_000, "income_type": "ACTUAL",
    })
    assert draft.status_code == 201
    path = f"{DESIGNS}/{draft.json()['data']['design']['design_id']}"
    assert client.patch(path, headers=headers, json={
        "version": 1, "emergency_reserve_won": 0, "savings_goal_won": 0,
    }).status_code == 200
    expenses = [{"category": code, "monthly_amount": 0} for code in ("FOOD", "TRANSPORT", "TELECOM")]
    assert client.put(f"{path}/expenses", headers=headers, json={
        "version": 2, "expenses": expenses[:-1] if missing_telecom else expenses,
    }).status_code == 200
    assert client.put(f"{path}/housing-conditions", headers=headers, json={
        "version": 3, "housing": {"max_deposit": 12_000_000, "rent_limit_won": 400_000, "housing_types": ["APARTMENT"]},
    }).status_code == 200
    return path, 4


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
    body = {"version": version, "calculation_id": latest["calculation_id"]}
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
    saved = client.post(revisions, headers=owner, json={"version": version + 1, "calculation_id": newer["calculation_id"]})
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
    missing_reserve = client.post(f"{path}/revisions", headers=headers, json={
        "version": version + 1, "calculation_id": calculated.json()["data"]["calculation_id"],
    })
    assert missing_reserve.status_code == 422 and "emergency_reserve_won" in missing_reserve.json()["error"]["message"]


def create_lifestyle_revision(client, headers):
    path, version = create_confirmation_draft(client, headers)
    calculation = client.post(f"{path}/calculate", headers=headers, json={"version": version}).json()["data"]
    confirmed = client.post(f"{path}/revisions", headers=headers, json={
        "version": version, "calculation_id": calculation["calculation_id"],
    })
    assert confirmed.status_code == 201
    return path, version, confirmed.json()["data"]["revision"]["revision_id"]


def test_extracted_conditions_require_explicit_save_and_weights_do_not_change_budget(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version = create_confirmation_draft(client, owner)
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


def prepare_recommendation(client, owner):
    path, version = create_confirmation_draft(client, owner)
    housing = client.put(f"{path}/housing-conditions", headers=owner, json={
        "version": version, "housing": {
            "max_deposit": 10_000_000, "rent_limit_won": 500_000, "housing_types": ["APARTMENT"],
        },
    })
    assert housing.status_code == 200
    version = housing.json()["data"]["version"]
    location = client.put(f"{path}/location", headers=owner, json={
        "version": version, "location": {
            "region_selections": [{"region_level": "SIGUNGU", "region_code": "11620"}],
            "destination": {"longitude": 127.03, "latitude": 37.5}, "max_commute_minutes": 40,
        },
    })
    assert location.status_code == 200
    version = location.json()["data"]["version"]
    calculation = client.post(f"{path}/calculate", headers=owner, json={"version": version}).json()["data"]
    confirmed = client.post(f"{path}/revisions", headers=owner, json={
        "version": version, "calculation_id": calculation["calculation_id"],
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
