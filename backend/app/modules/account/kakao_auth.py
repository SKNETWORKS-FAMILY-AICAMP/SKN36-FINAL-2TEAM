from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...config import Settings
from ...integrations.kakao import KakaoClient, KakaoIdentity, KakaoRejected, KakaoUnavailable
from ...security import new_refresh_token, refresh_token_hash
from .models import KakaoAccount, KakaoFlow, KakaoSignup, User, UserConsent
from .schemas import (
    Consent, ConsentVersion, KakaoCode, KakaoConsentData, KakaoLogin, KakaoSignupRequest, KakaoStartResponse,
    LegacyKakaoSignupRequest, LoginResponse,
)
from .service import get_profile, issue_login_session


FLOW_TTL = timedelta(minutes=5)


def begin_flow(db: Session, kakao: KakaoClient, redirect_uri: str,
               user_id: UUID | None = None, session_id: UUID | None = None) -> KakaoStartResponse:
    if not kakao.settings.kakao_redirect_uris:
        raise ApiError(503, "KAKAO_UNAVAILABLE", "카카오 로그인 설정이 준비되지 않았습니다.")
    if redirect_uri not in kakao.settings.kakao_redirect_uris:
        raise ApiError(422, "INVALID_REDIRECT_URI", "등록된 카카오 콜백 주소를 사용해 주세요.")

    now = datetime.now(UTC)
    state, nonce, proof = (new_refresh_token() for _ in range(3))
    try:
        url = kakao.authorization_url(redirect_uri, state, nonce, reauthenticate=user_id is not None)
    except KakaoUnavailable:
        raise ApiError(503, "KAKAO_UNAVAILABLE", "카카오 로그인 설정이 준비되지 않았습니다.") from None

    db.execute(delete(KakaoFlow).where(KakaoFlow.expires_at <= now))
    db.execute(delete(KakaoSignup).where(KakaoSignup.expires_at <= now))
    db.add(KakaoFlow(state_hash=refresh_token_hash(state), proof_hash=refresh_token_hash(proof), nonce=nonce,
                     redirect_uri=redirect_uri, started_at=now, expires_at=now + FLOW_TTL,
                     user_id=user_id, session_id=session_id))
    db.commit()
    return KakaoStartResponse(authorization_url=url, flow_token=proof)


def exchange_code(db: Session, kakao: KakaoClient, body: KakaoCode,
                  user_id: UUID | None = None, session_id: UUID | None = None) -> KakaoIdentity:
    if body.redirect_uri not in kakao.settings.kakao_redirect_uris:
        raise ApiError(422, "INVALID_REDIRECT_URI", "등록된 카카오 콜백 주소를 사용해 주세요.")
    nonce, started_at = _consume_flow(db, body, user_id, session_id)
    try:
        return kakao.exchange(body.authorization_code.get_secret_value(), body.redirect_uri, nonce,
                              reauth_started_at=int(started_at.timestamp()) if user_id is not None else None)
    except KakaoRejected:
        raise ApiError(401, "KAKAO_AUTH_FAILED", "카카오 인증을 다시 진행해 주세요.") from None
    except KakaoUnavailable:
        raise ApiError(502, "KAKAO_UNAVAILABLE", "카카오 인증을 처리할 수 없습니다. 잠시 후 다시 시도해 주세요.") from None


def _consume_flow(db: Session, body: KakaoCode, user_id: UUID | None,
                  session_id: UUID | None) -> tuple[str, datetime]:
    flow = db.execute(
        delete(KakaoFlow).where(
            KakaoFlow.state_hash == refresh_token_hash(body.state.get_secret_value()),
            KakaoFlow.proof_hash == refresh_token_hash(body.flow_token.get_secret_value()),
            KakaoFlow.redirect_uri == body.redirect_uri,
            KakaoFlow.expires_at > datetime.now(UTC),
            KakaoFlow.user_id == user_id,
            KakaoFlow.session_id == session_id,
        ).returning(KakaoFlow.nonce, KakaoFlow.started_at)
    ).one_or_none()
    if flow is None:
        raise ApiError(401, "INVALID_KAKAO_FLOW", "카카오 인증을 처음부터 다시 시작해 주세요.")
    db.commit()  # Consume the attempt before the network call, including on provider errors.
    started_at = flow.started_at.replace(tzinfo=UTC) if flow.started_at.tzinfo is None else flow.started_at
    return flow.nonce, started_at


def login_with_code(db: Session, kakao: KakaoClient, body: KakaoLogin) -> LoginResponse | KakaoConsentData:
    identity = exchange_code(db, kakao, body)
    settings = kakao.settings
    user = _find_user(db, identity.kakao_id)
    if user is not None:
        return _complete_login(db, settings, user, is_new_user=False)

    if body.consent is not None:
        _validate_consent(settings, body.consent)
        return _create_account(db, settings, identity)

    ticket = new_refresh_token()
    db.add(KakaoSignup(token_hash=refresh_token_hash(ticket),
                       proof_hash=refresh_token_hash(body.flow_token.get_secret_value()),
                       kakao_id=identity.kakao_id, nickname=identity.nickname,
                       expires_at=datetime.now(UTC) + FLOW_TTL))
    db.commit()
    return KakaoConsentData(signup_token=ticket, consent_version=settings.consent_version,
                            required_consents=_required_consents(settings))


def finish_signup(db: Session, settings: Settings, body: KakaoSignupRequest | LegacyKakaoSignupRequest) -> LoginResponse:
    if isinstance(body, LegacyKakaoSignupRequest):
        _validate_consent(settings, body.consent)
    else:
        accepted = {entry.consent_type: entry.version for entry in body.consents if entry.accepted}
        required = {entry.consent_type: entry.version for entry in _required_consents(settings)}
        if accepted != required:
            raise _invalid_consent()
    pending = db.execute(
        delete(KakaoSignup).where(
            KakaoSignup.token_hash == refresh_token_hash(body.signup_token.get_secret_value()),
            KakaoSignup.proof_hash == refresh_token_hash(body.flow_token.get_secret_value()),
            KakaoSignup.expires_at > datetime.now(UTC),
        ).returning(KakaoSignup.kakao_id, KakaoSignup.nickname)
    ).one_or_none()
    if pending is None:
        raise ApiError(401, "INVALID_SIGNUP_TOKEN", "카카오 인증을 처음부터 다시 시작해 주세요.")
    return _create_account(db, settings, KakaoIdentity(pending.kakao_id, pending.nickname))


def _validate_consent(settings: Settings, consent: Consent) -> None:
    if not consent.accepted or consent.version != settings.consent_version:
        raise _invalid_consent()


def _required_consents(settings: Settings) -> list[ConsentVersion]:
    return [
        ConsentVersion(consent_type="TERMS", version=settings.terms_version),
        ConsentVersion(consent_type="PRIVACY", version=settings.privacy_version),
    ]


def _invalid_consent() -> ApiError:
    return ApiError(422, "INVALID_CONSENT", "현행 이용약관과 개인정보 처리방침을 확인하고 동의해 주세요.")


def _find_user(db: Session, kakao_id: str) -> User | None:
    return db.scalar(select(User).join(KakaoAccount).where(KakaoAccount.kakao_id == kakao_id)
                     .with_for_update(of=User, key_share=True))


def _create_account(db: Session, settings: Settings, identity: KakaoIdentity) -> LoginResponse:
    user = _find_user(db, identity.kakao_id)
    if user is not None:
        return _complete_login(db, settings, user, is_new_user=False)

    try:
        with db.begin_nested():
            user = User(nickname=identity.nickname)
            db.add(user)
            db.flush()
            db.add(KakaoAccount(user_id=user.user_id, kakao_id=identity.kakao_id))
            now = datetime.now(UTC)
            db.add_all((UserConsent(user_id=user.user_id, consent_type="TERMS", policy_version=settings.terms_version, agreed_at=now),
                        UserConsent(user_id=user.user_id, consent_type="PRIVACY", policy_version=settings.privacy_version, agreed_at=now)))
    except IntegrityError:
        existing = _find_user(db, identity.kakao_id)
        if existing is None:
            raise
        return _complete_login(db, settings, existing, is_new_user=False)
    return _complete_login(db, settings, user, is_new_user=True)


def _complete_login(db: Session, settings: Settings, user: User, *, is_new_user: bool) -> LoginResponse:
    if user.disabled_at is not None:
        raise ApiError(409, "DELETION_PENDING", "회원 탈퇴를 처리 중입니다.")
    data = LoginResponse(user=get_profile(db, user), tokens=issue_login_session(db, settings, user.user_id),
                         is_new_user=is_new_user)
    db.commit()
    return data
