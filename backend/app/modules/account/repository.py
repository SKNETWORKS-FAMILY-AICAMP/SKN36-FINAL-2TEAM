from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .models import AuthSession, PushDevice, User, UserProfile


def lock_token_session(db: Session, token_hash: str) -> AuthSession | None:
    # Lock the same root row for current and rotated tokens before inspecting state.
    family_id = db.scalar(select(AuthSession.family_id).where(AuthSession.refresh_hash == token_hash))
    if family_id is None:
        return None
    root = db.scalar(select(AuthSession.session_id).where(AuthSession.session_id == family_id).with_for_update())
    if root is None:
        return None
    return db.scalar(select(AuthSession).where(AuthSession.refresh_hash == token_hash))


def revoke_family(db: Session, family_id: UUID, now: datetime) -> None:
    db.execute(
        update(AuthSession)
        .where(AuthSession.family_id == family_id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )


def claim_refresh_rotation(db: Session, session_id: UUID, now: datetime) -> bool:
    claimed = db.scalar(
        update(AuthSession)
        .where(AuthSession.session_id == session_id, AuthSession.rotated_at.is_(None),
               AuthSession.revoked_at.is_(None), AuthSession.expires_at > now)
        .values(rotated_at=now)
        .returning(AuthSession.session_id)
        .execution_options(synchronize_session=False)
    )
    return claimed is not None


def lock_profile_for_update(db: Session, user: User) -> UserProfile | None:
    # Lock the user row so simultaneous first edits cannot both create a profile.
    db.refresh(user, with_for_update=True)
    return db.get(UserProfile, user.user_id)


def unlink_device(db: Session, user_id: UUID, device_id: UUID) -> None:
    db.execute(delete(PushDevice).where(PushDevice.user_id == user_id, PushDevice.device_id == device_id))
