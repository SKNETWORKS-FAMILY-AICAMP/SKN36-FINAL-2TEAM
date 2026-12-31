from uuid import UUID

from cryptography.fernet import Fernet
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...security import refresh_token_hash
from .schemas import DeviceData, DeviceInput


def register_device(db: Session, owner: UUID, body: DeviceInput, key: str) -> DeviceData:
    allowed = db.scalar(text("""
        SELECT EXISTS(SELECT 1 FROM auth.user_consents
         WHERE user_id=:owner AND purpose='NOTIFICATION' AND revoked_at IS NULL)
    """), {"owner": owner})
    if not allowed:
        raise ApiError(403, "NOTIFICATION_DISABLED", "푸시 알림에 먼저 동의해 주세요.")
    if not key:
        raise ApiError(503, "PUSH_TOKEN_STORAGE_UNAVAILABLE", "푸시 토큰 저장 설정이 준비되지 않았습니다.")
    token = body.push_token.get_secret_value()
    if not token or any(char.isspace() for char in token):
        raise ApiError(422, "INVALID_PUSH_TOKEN", "푸시 토큰 형식을 확인해 주세요.")
    device_id = db.scalar(text("SELECT life.register_device(:platform,:digest,:cipher)"), {
        "platform": body.platform, "digest": refresh_token_hash(token),
        "cipher": Fernet(key.encode()).encrypt(token.encode()),
    })
    db.commit()
    return DeviceData(device_id=device_id, platform=body.platform)


def detach_device(db: Session, owner: UUID, device_id: UUID) -> None:
    found = db.scalar(text("""
        UPDATE life.push_devices SET revoked_at=coalesce(revoked_at,now())
         WHERE user_id=:owner AND device_id=:device RETURNING device_id
    """), {"owner": owner, "device": device_id})
    if found is None:
        raise ApiError(404, "DEVICE_NOT_FOUND", "등록된 기기를 찾을 수 없습니다.")
    db.commit()
