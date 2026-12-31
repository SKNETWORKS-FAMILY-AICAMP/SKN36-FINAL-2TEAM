from sqlalchemy import text
from sqlalchemy.orm import Session

from ...db.v08 import ensure_service_role
from ...integrations.kakao import KakaoClient, KakaoUnavailable


def unlink_pending(db: Session, kakao: KakaoClient) -> bool:
    with db.begin():
        ensure_service_role(db, "eh_v08_identity")
        row = db.execute(text("""
            SELECT s.social_id,s.provider_subject FROM auth.social_accounts s JOIN auth.users u USING(user_id)
            WHERE u.status='DELETING' AND s.provider='KAKAO' AND s.unlinked_at IS NULL
              AND (s.unlink_requested_at IS NULL OR s.unlink_requested_at<=now()-interval '1 minute')
            ORDER BY s.unlink_requested_at NULLS FIRST,s.social_id LIMIT 1 FOR UPDATE OF s SKIP LOCKED
        """)).one_or_none()
        if row is None:
            return False
        db.execute(text("UPDATE auth.social_accounts SET unlink_requested_at=now() WHERE social_id=:id"),
                   {"id": row.social_id})
        try:
            kakao.unlink(row.provider_subject)
        except KakaoUnavailable:
            return True
        db.execute(text("UPDATE auth.social_accounts SET unlinked_at=clock_timestamp() WHERE social_id=:id"),
                   {"id": row.social_id})
        return True


def erase_next(db: Session) -> bool:
    with db.begin():
        ensure_service_role(db, "eh_r3_eraser")
        return db.scalar(text("SELECT auth.erase_next()")) is not None
