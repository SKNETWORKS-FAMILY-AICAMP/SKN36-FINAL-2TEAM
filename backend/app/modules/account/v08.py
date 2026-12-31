from datetime import UTC, datetime, timedelta
from json import dumps, loads
from uuid import UUID, uuid4

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...integrations.kakao import KakaoClient, KakaoIdentity, KakaoRejected, KakaoUnavailable
from ...security import issue_access_token, new_refresh_token, refresh_token_hash
from . import kakao_auth
from .schemas import KakaoConsentData, KakaoStartResponse, LegacyKakaoSignupRequest, LoginResponse, Tokens, UserData
from .service import public_age_bands


AGE_FROM_DB = {"19-24": "20-24", "40+": "40_PLUS"}
AGE_TO_DB = {"20-24": "19-24", "25-29": "25-29", "30-34": "30-34", "35-39": "35-39", "40_PLUS": "40+"}


def public_user(row) -> UserData:
    age, detail = public_age_bands(row.age_code or AGE_FROM_DB.get(row.age_band, row.age_band))
    return UserData(user_id=row.user_id, email=row.email, nickname=row.nickname, created_at=row.created_at,
                    age_band=age, age_band_detail=detail, employment_type=row.employment_type,
                    household_size=row.household_size)


def active_session(db: Session, owner: UUID, session_id: UUID) -> UserData | None:
    row = db.execute(text("""
        SELECT u.user_id,u.email,u.nickname,u.created_at,u.age_band,u.employment_type,p.age_code,p.household_size
          FROM auth.users u JOIN auth.refresh_sessions s USING(user_id)
          LEFT JOIN auth.api_profile_fields p USING(user_id)
         WHERE u.user_id=:owner AND s.session_id=:session AND s.revoked_at IS NULL
           AND s.expires_at>now() AND u.status='ACTIVE'
    """), {"owner": owner, "session": session_id}).one_or_none()
    return public_user(row) if row else None


def update_profile(db: Session, owner: UUID, body) -> UserData:
    from .service import update_stored_age_band

    with db.info["identity_sessions"]() as identity:
        query = """
            SELECT u.user_id,u.nickname,u.email,u.created_at,u.age_band,u.employment_type,p.age_code,p.household_size
            FROM auth.users u LEFT JOIN auth.api_profile_fields p USING(user_id)
            WHERE u.user_id=:owner AND u.status='ACTIVE'
        """
        row = identity.execute(text(query + " FOR UPDATE OF u"), {"owner": owner}).one_or_none()
        if row is None:
            raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")
        values = body.model_dump(include={"nickname", "employment_type"}, exclude_unset=True)
        age_code = row.age_code
        if {"age_band", "age_band_detail"} & body.model_fields_set:
            age = update_stored_age_band(row.age_code or AGE_FROM_DB.get(row.age_band, row.age_band), body)
            age_code = age if age not in AGE_TO_DB else None
            values["age_band"] = AGE_TO_DB.get(age)
        if values:
            columns = ", ".join(f"{col}=:{col}" for col in values)
            identity.execute(text("UPDATE auth.users SET " + columns + " WHERE user_id=:owner"), values | {"owner": owner})
        if age_code != row.age_code or "household_size" in body.model_fields_set:
            identity.execute(text("""
                INSERT INTO auth.api_profile_fields(user_id,age_code,household_size)
                VALUES (:owner,:age,:size) ON CONFLICT(user_id) DO UPDATE
                SET age_code=excluded.age_code,household_size=excluded.household_size
            """), {"owner": owner, "age": age_code, "size": body.household_size
                   if "household_size" in body.model_fields_set else row.household_size})
        row = identity.execute(text(query), {"owner": owner}).one()
        identity.commit()
        return public_user(row)


def _cipher(settings):
    return Fernet(settings.database_auth_state_key.encode())


def _store_challenge(db: Session, settings, token: str, purpose: str, payload: dict,
                     redirect_uri: str | None = None, *, owner: UUID | None = None) -> None:
    now = datetime.now(UTC)
    db.execute(text("""
        DELETE FROM auth.auth_challenges WHERE challenge_id IN (
            SELECT challenge_id FROM auth.auth_challenges WHERE expires_at<=:issued
            ORDER BY expires_at LIMIT 100
        )
    """), {"issued": now})
    db.execute(text("""
        INSERT INTO auth.auth_challenges(user_id,purpose,state_hash,pending_cipher,redirect_uri,issued_at,expires_at)
        VALUES (:owner,:purpose,:state,:pending,:redirect,:issued,:expires)
    """), {"owner": owner, "purpose": purpose, "state": refresh_token_hash(token),
           "pending": _cipher(settings).encrypt(dumps(payload).encode()), "redirect": redirect_uri,
           "issued": now, "expires": now + kakao_auth.FLOW_TTL})
    db.commit()


def _consume(db: Session, settings, state: str, proof: str, purpose: str, redirect: str | None = None, *,
             owner: UUID | None = None, session_id: UUID | None = None) -> dict | None:
    from secrets import compare_digest

    digest = refresh_token_hash(state)
    row = db.execute(text("""
        SELECT pending_cipher,redirect_uri FROM auth.auth_challenges
        WHERE state_hash=:state AND purpose=:purpose AND user_id IS NOT DISTINCT FROM CAST(:owner AS uuid)
          AND consumed_at IS NULL AND expires_at>clock_timestamp()
    """), {"state": digest, "purpose": purpose, "owner": owner}).one_or_none()
    if row is None or row.pending_cipher is None or row.redirect_uri != redirect:
        return None
    try:
        data = loads(_cipher(settings).decrypt(bytes(row.pending_cipher)))
    except (InvalidToken, ValueError):
        return None
    if (not compare_digest(data["proof"], refresh_token_hash(proof))
            or (session_id is not None and data.get("session") != str(session_id))):
        return None
    consumed = db.scalar(text("SELECT auth.consume_challenge(:state,:purpose,CAST(:owner AS uuid))"),
                         {"state": digest, "purpose": purpose, "owner": owner})
    db.commit()
    return data if consumed is not None else None


def _check_redirect(kakao: KakaoClient, redirect: str) -> None:
    if not kakao.settings.kakao_redirect_uris:
        raise ApiError(503, "KAKAO_UNAVAILABLE", "카카오 로그인 설정이 준비되지 않았습니다.")
    if redirect not in kakao.settings.kakao_redirect_uris:
        raise ApiError(422, "INVALID_REDIRECT_URI", "등록된 카카오 콜백 주소를 사용해 주세요.")


def begin_flow(db: Session, kakao: KakaoClient, redirect: str, owner: UUID | None = None,
               session_id: UUID | None = None) -> KakaoStartResponse:
    _check_redirect(kakao, redirect)
    state, nonce, proof = (new_refresh_token() for _ in range(3))
    try:
        url = kakao.authorization_url(redirect, state, nonce, reauthenticate=owner is not None)
    except KakaoUnavailable:
        raise ApiError(503, "KAKAO_UNAVAILABLE", "카카오 로그인 설정이 준비되지 않았습니다.") from None
    _store_challenge(db, kakao.settings, state, "KAKAO",
                     {"proof": refresh_token_hash(proof), "nonce": nonce,
                      "session": str(session_id) if session_id is not None else None,
                      "issued": int(datetime.now(UTC).timestamp())}, redirect, owner=owner)
    return KakaoStartResponse(authorization_url=url, flow_token=proof)


def _find_user(db: Session, provider_id: str):
    return db.execute(text("""
        SELECT u.user_id,u.email,u.nickname,u.created_at,u.age_band,u.employment_type,u.status,p.age_code,p.household_size
          FROM auth.users u JOIN auth.social_accounts s USING(user_id)
          LEFT JOIN auth.api_profile_fields p USING(user_id)
         WHERE s.provider='KAKAO' AND s.provider_subject=:subject AND s.unlinked_at IS NULL
    """), {"subject": provider_id}).one_or_none()


def _new_session(db: Session, settings, owner: UUID, expires: datetime, parent: UUID | None = None,
                 root: UUID | None = None) -> Tokens:
    session, token = uuid4(), new_refresh_token()
    db.execute(text("""
        INSERT INTO auth.refresh_sessions(session_id,user_id,token_hash,expires_at,rotated_from)
        VALUES (:session,:owner,:token,:expires,:parent)
    """), {"session": session, "owner": owner, "token": refresh_token_hash(token),
           "expires": expires, "parent": parent})
    return Tokens(access_token=issue_access_token(owner, root or session, settings), refresh_token=token,
                  expires_in=settings.access_ttl_seconds, refresh_expires_at=expires)


def _complete_login(db: Session, settings, user, *, is_new: bool) -> LoginResponse:
    if user.status != "ACTIVE":
        raise ApiError(409, "DELETION_PENDING", "현재 계정으로 로그인할 수 없습니다.")
    expires = datetime.now(UTC) + timedelta(seconds=settings.refresh_ttl_seconds)
    result = LoginResponse(user=public_user(user), tokens=_new_session(db, settings, user.user_id, expires),
                           is_new_user=is_new)
    db.commit()
    return result


def _create_user(db: Session, settings, identity: KakaoIdentity) -> LoginResponse:
    owner = uuid4()
    try:
        with db.begin_nested():
            db.execute(text("INSERT INTO auth.users(user_id,nickname) VALUES (:owner,:nickname)"),
                       {"owner": owner, "nickname": identity.nickname})
            db.execute(text("""
                INSERT INTO auth.social_accounts(user_id,provider,provider_subject)
                VALUES (:owner,'KAKAO',:subject)
            """), {"owner": owner, "subject": identity.kakao_id})
            db.execute(text("""
                INSERT INTO auth.user_consents(user_id,purpose,policy_version)
                VALUES (:owner,'TERMS',:terms),(:owner,'PRIVACY',:privacy)
            """), {"owner": owner, "terms": settings.terms_version, "privacy": settings.privacy_version})
    except IntegrityError:
        user = _find_user(db, identity.kakao_id)
        if user is None:
            raise
        return _complete_login(db, settings, user, is_new=False)
    return _complete_login(db, settings, _find_user(db, identity.kakao_id), is_new=True)


def login_with_code(db: Session, kakao: KakaoClient, body) -> LoginResponse | KakaoConsentData:
    _check_redirect(kakao, body.redirect_uri)
    settings = kakao.settings
    proof = body.flow_token.get_secret_value()
    flow = _consume(db, settings, body.state.get_secret_value(), proof, "KAKAO", body.redirect_uri)
    if flow is None:
        raise ApiError(401, "INVALID_KAKAO_FLOW", "카카오 인증을 처음부터 다시 시작해 주세요.")
    try:
        identity = kakao.exchange(body.authorization_code.get_secret_value(), body.redirect_uri, flow["nonce"],
                                  reauth_started_at=None)
    except KakaoRejected:
        raise ApiError(401, "KAKAO_AUTH_FAILED", "카카오 인증을 다시 진행해 주세요.") from None
    except KakaoUnavailable:
        raise ApiError(502, "KAKAO_UNAVAILABLE", "카카오 인증을 처리할 수 없습니다.") from None
    user = _find_user(db, identity.kakao_id)
    if user is not None:
        return _complete_login(db, settings, user, is_new=False)
    if body.consent is not None:
        kakao_auth._validate_consent(settings, body.consent)
        return _create_user(db, settings, identity)
    ticket = new_refresh_token()
    _store_challenge(db, settings, ticket, "SIGNUP", {"proof": refresh_token_hash(proof),
                     "subject": identity.kakao_id, "nickname": identity.nickname})
    return KakaoConsentData(signup_token=ticket, consent_version=settings.consent_version,
                            required_consents=kakao_auth._required_consents(settings))


def finish_signup(db: Session, settings, body) -> LoginResponse:
    if isinstance(body, LegacyKakaoSignupRequest):
        kakao_auth._validate_consent(settings, body.consent)
    else:
        actual = {entry.consent_type: entry.version for entry in body.consents if entry.accepted}
        expected = {entry.consent_type: entry.version for entry in kakao_auth._required_consents(settings)}
        if actual != expected:
            raise kakao_auth._invalid_consent()
    pending = _consume(db, settings, body.signup_token.get_secret_value(), body.flow_token.get_secret_value(), "SIGNUP")
    if pending is None:
        raise ApiError(401, "INVALID_SIGNUP_TOKEN", "카카오 인증을 처음부터 다시 시작해 주세요.")
    return _create_user(db, settings, KakaoIdentity(pending["subject"], pending["nickname"]))


def _root_lock(db: Session, token: str):
    if len(token) != 43:
        return None, None
    digest = refresh_token_hash(token)
    root = db.scalar(text("""
        WITH RECURSIVE parents AS (
            SELECT session_id,rotated_from FROM auth.refresh_sessions WHERE token_hash=:token
            UNION ALL
            SELECT s.session_id,s.rotated_from FROM auth.refresh_sessions s
            JOIN parents p ON s.session_id=p.rotated_from
        )
        SELECT session_id FROM auth.refresh_sessions
        WHERE session_id=(SELECT session_id FROM parents WHERE rotated_from IS NULL) FOR UPDATE
    """), {"token": digest})
    if root is None:
        return None, None
    return root, db.execute(text("""
        SELECT s.session_id,s.user_id,s.expires_at,s.revoked_at,u.status,
            EXISTS(SELECT 1 FROM auth.refresh_sessions n WHERE n.rotated_from=s.session_id) AS rotated
        FROM auth.refresh_sessions s JOIN auth.users u USING(user_id)
        WHERE s.token_hash=:token
    """), {"token": digest}).one()


def _revoke(db: Session, root: UUID) -> None:
    db.execute(text("""
        WITH RECURSIVE family AS (
            SELECT session_id FROM auth.refresh_sessions WHERE session_id=:root
            UNION ALL
            SELECT s.session_id FROM auth.refresh_sessions s JOIN family f ON s.rotated_from=f.session_id
        )
        UPDATE auth.refresh_sessions SET revoked_at=now()
        WHERE session_id IN (SELECT session_id FROM family) AND revoked_at IS NULL
    """), {"root": root})


def refresh(db: Session, token: str, settings) -> Tokens:
    with db.begin():
        root, row = _root_lock(db, token)
        if row is not None and row.revoked_at is None and row.expires_at > datetime.now(UTC):
            if row.rotated or row.status != "ACTIVE":
                _revoke(db, root)
            else:
                return _new_session(db, settings, row.user_id, row.expires_at, row.session_id, root)
    raise ApiError(401, "INVALID_REFRESH_TOKEN", "로그인 세션을 다시 확인해 주세요.")


def logout(db: Session, owner: UUID, session_id: UUID, token: str, device_id: UUID | None, *,
           member_db: Session) -> None:
    from ...db.v08 import bind_actor

    with db.begin():
        root, row = _root_lock(db, token)
        if row is None or row.user_id != owner or root != session_id:
            raise ApiError(401, "INVALID_TOKEN", "로그인 세션을 다시 확인해 주세요.")
        if device_id is not None and row.revoked_at is None and row.status == "ACTIVE":
            bind_actor(member_db, owner)
            member_db.execute(text("""
                UPDATE life.push_devices SET revoked_at=coalesce(revoked_at,now())
                 WHERE user_id=:owner AND device_id=:device
            """), {"owner": owner, "device": device_id})
            # Apply the idempotent detach before revoking the session. A failed detach leaves logout retryable.
            member_db.commit()
        _revoke(db, root)


def logout_with_cookie(db: Session, token: str | None) -> None:
    if token:
        with db.begin():
            root, _ = _root_lock(db, token)
            if root is not None:
                _revoke(db, root)


def reauthenticate_for_deletion(db: Session, kakao: KakaoClient, body, owner: UUID, session_id: UUID) -> str:
    _check_redirect(kakao, body.redirect_uri)
    flow = _consume(db, kakao.settings, body.state.get_secret_value(), body.flow_token.get_secret_value(),
                    "KAKAO", body.redirect_uri, owner=owner, session_id=session_id)
    if flow is None:
        raise ApiError(401, "INVALID_KAKAO_FLOW", "카카오 인증을 처음부터 다시 시작해 주세요.")
    try:
        result = kakao.exchange(body.authorization_code.get_secret_value(), body.redirect_uri, flow["nonce"],
                                reauth_started_at=flow["issued"])
    except KakaoRejected:
        raise ApiError(401, "KAKAO_AUTH_FAILED", "카카오 인증을 다시 진행해 주세요.") from None
    except KakaoUnavailable:
        raise ApiError(502, "KAKAO_UNAVAILABLE", "카카오 인증을 처리할 수 없습니다.") from None
    account = _find_user(db, result.kakao_id)
    if account is None or account.user_id != owner:
        raise ApiError(403, "KAKAO_ACCOUNT_MISMATCH", "현재 계정에 연결된 카카오 계정으로 인증해 주세요.")
    if active_session(db, owner, session_id) is None:
        raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")
    token = new_refresh_token()
    _store_challenge(db, kakao.settings, token, "DELETE",
                     {"proof": refresh_token_hash(token), "session": str(session_id)}, owner=owner)
    return token


def request_deletion(member: Session, identity: Session, settings, owner: UUID, session_id: UUID, token: str) -> None:
    if _consume(identity, settings, token, token, "DELETE", owner=owner, session_id=session_id) is None:
        raise ApiError(401, "INVALID_REAUTH_TOKEN", "탈퇴를 위해 다시 본인 확인을 해 주세요.")
    member.execute(text("SELECT auth.my_purge()"))
    member.commit()
