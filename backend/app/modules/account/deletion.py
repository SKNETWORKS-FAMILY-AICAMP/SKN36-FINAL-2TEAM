from datetime import UTC, datetime, timedelta
from hmac import compare_digest
from logging import getLogger
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...integrations.kakao import KakaoClient, KakaoUnavailable
from ...security import new_refresh_token, refresh_token_hash
from .models import AccountDeletion, AuthSession, DeletionAuthorization, KakaoAccount, KakaoSignup, User


REAUTH_TTL_SECONDS = 300
logger = getLogger(__name__)


def _lock_active_user(db: Session, user_id: UUID) -> User:
    user = db.scalar(select(User).where(User.user_id == user_id, User.disabled_at.is_(None)).with_for_update())
    if user is None:
        raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")
    return user


def authorize_deletion(db: Session, user_id: UUID, session_id: UUID, kakao_id: str) -> str:
    _lock_active_user(db, user_id)
    _require_deletion_identity(db, user_id, session_id, kakao_id)

    token = new_refresh_token()
    authorization = db.get(DeletionAuthorization, user_id)
    if authorization is None:
        authorization = DeletionAuthorization(user_id=user_id)
        db.add(authorization)
    authorization.session_id = session_id
    authorization.token_hash = refresh_token_hash(token)
    authorization.expires_at = datetime.now(UTC) + timedelta(seconds=REAUTH_TTL_SECONDS)
    db.commit()
    return token


def _require_deletion_identity(db: Session, user_id: UUID, session_id: UUID, kakao_id: str) -> None:
    account = db.get(KakaoAccount, user_id)
    if account is None or account.kakao_id != kakao_id:
        raise ApiError(403, "KAKAO_ACCOUNT_MISMATCH", "현재 계정에 연결된 카카오 계정으로 인증해 주세요.")
    session = db.scalar(select(AuthSession.session_id).where(
        AuthSession.session_id == session_id, AuthSession.user_id == user_id,
        AuthSession.revoked_at.is_(None), AuthSession.expires_at > datetime.now(UTC),
    ))
    if session is None:
        raise ApiError(401, "UNAUTHENTICATED", "로그인 세션을 다시 확인해 주세요.")


def request_deletion(db: Session, user_id: UUID, session_id: UUID, token: str) -> None:
    user = _lock_active_user(db, user_id)
    now = datetime.now(UTC)
    authorization = db.scalar(
        select(DeletionAuthorization).where(
            DeletionAuthorization.user_id == user_id,
            DeletionAuthorization.session_id == session_id,
            DeletionAuthorization.expires_at > now,
        )
    )
    if authorization is None or not compare_digest(authorization.token_hash, refresh_token_hash(token)):
        raise ApiError(401, "INVALID_REAUTH_TOKEN", "탈퇴를 위해 다시 본인 확인을 해 주세요.")

    user.disabled_at = now
    db.delete(authorization)
    db.add(AccountDeletion(user_id=user_id, next_attempt_at=now))
    db.commit()


def process_next_deletion(db: Session, kakao: KakaoClient) -> bool:
    with db.begin():
        job = db.scalar(
            select(AccountDeletion)
            .where(AccountDeletion.next_attempt_at <= datetime.now(UTC))
            .order_by(AccountDeletion.next_attempt_at, AccountDeletion.user_id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if job is None:
            return False

        account = db.get(KakaoAccount, job.user_id)
        if account is not None and job.kakao_unlinked_at is None:
            try:
                kakao.unlink(account.kakao_id)
            except KakaoUnavailable:
                _schedule_retry(job, "Kakao unlink")
                return True
            job.kakao_unlinked_at = datetime.now(UTC)

        try:
            _delete_account_data(db, job.user_id, account)
        except SQLAlchemyError:
            _schedule_retry(job, "Database deletion")
    return True


def _delete_account_data(db: Session, user_id: UUID, account: KakaoAccount | None) -> None:
    with db.begin_nested():
        if account is not None:
            db.execute(delete(KakaoSignup).where(KakaoSignup.kakao_id == account.kakao_id))
        # Foreign keys remove account-owned records and the queue entry together.
        db.delete(db.get_one(User, user_id))
        db.flush()


def _schedule_retry(job: AccountDeletion, step: str) -> None:
    job.attempts += 1
    delay = min(300, 2 ** min(job.attempts, 9))
    job.next_attempt_at = datetime.now(UTC) + timedelta(seconds=delay)
    logger.warning("Account deletion step %s failed. Retry scheduled in %s seconds.", step, delay)
