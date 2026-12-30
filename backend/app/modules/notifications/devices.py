from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..account.models import PushDevice, User, UserConsent
from .schemas import DeviceData, DeviceInput


def push_allowed(db: Session, owner: UUID) -> bool:
    user = db.get(User, owner)
    if user is None or user.disabled_at is not None:
        return False
    consent = db.scalar(select(UserConsent).where(
        UserConsent.user_id == owner, UserConsent.consent_type == "NOTIFICATION",
    ).order_by(UserConsent.agreed_at.desc(), UserConsent.consent_id.desc()).limit(1))
    return consent is not None and consent.withdrawn_at is None


def register_device(db: Session, owner: UUID, body: DeviceInput) -> DeviceData:
    if not push_allowed(db, owner):
        raise ApiError(403, "NOTIFICATION_DISABLED", "푸시 알림에 먼저 동의해 주세요.")
    token = body.push_token.get_secret_value()
    if not token.strip() or any(character.isspace() for character in token):
        raise ApiError(422, "INVALID_PUSH_TOKEN", "푸시 토큰 형식을 확인해 주세요.")
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else postgres_insert
    values = {"user_id": owner, "platform": body.platform, "enabled": True, "last_seen_at": datetime.now(UTC)}
    stmt = insert(PushDevice).values(device_id=uuid4(), push_token=token, **values)
    device_id = db.scalar(stmt.on_conflict_do_update(index_elements=[PushDevice.push_token], set_=values)
                          .returning(PushDevice.device_id))
    db.commit()
    return DeviceData(device_id=device_id, platform=body.platform)


def detach_device(db: Session, owner: UUID, device_id: UUID) -> None:
    device = db.scalar(select(PushDevice).where(
        PushDevice.device_id == device_id, PushDevice.user_id == owner,
    ).with_for_update())
    if device is None:
        raise ApiError(404, "DEVICE_NOT_FOUND", "등록된 기기를 찾을 수 없습니다.")
    device.enabled = False
    db.commit()
