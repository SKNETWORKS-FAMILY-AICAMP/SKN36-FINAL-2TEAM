"""Integration tests: auth."""

from datetime import UTC, datetime, timedelta
from uuid import UUID
import jwt
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from backend.app.modules.account.deletion import process_next_deletion
from backend.app.modules.account.models import AccountDeletion, AuthSession, DeletionAuthorization, KakaoAccount, KakaoFlow, KakaoSignup, PushDevice, User, UserConsent, UserProfile
from backend.app.modules.account.rate_limit import LoginRateLimiter
from backend.app.modules.designs.models import Design, DesignRevision
from backend.app.security import refresh_token_hash
from backend.tests.integration._support import (
    AUTH,
    CONSENT,
    DESIGNS,
    ME,
    REAUTH,
    REDIRECT,
    authorization,
    bearer,
    confirmed_snapshot,
    login,
    refresh,
)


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
