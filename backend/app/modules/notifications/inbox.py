from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from .models import Notification
from .rules import utc
from .schemas import Inbox, NotificationData, PaymentData, ReadCounts


def payment_status(row: Notification):
    if row.notification_type != "RENT_DUE":
        return None
    return "CONFIRMED" if row.paid_at is not None else "UNCONFIRMED"


def notification_data(row: Notification) -> NotificationData:
    return NotificationData(
        notification_id=row.notification_id, title=row.title, message=row.message,
        created_at=utc(row.created_at), event_at=utc(row.event_at), notification_type=row.notification_type,
        target=row.target, read_at=utc(row.read_at) if row.read_at else None,
        payment_status=payment_status(row), paid_at=utc(row.paid_at) if row.paid_at else None,
    )


def _unread(db: Session, owner: UUID) -> int:
    return db.scalar(select(func.count()).select_from(Notification).where(
        Notification.owner_id == owner, Notification.read_at.is_(None),
    ))


def list_inbox(db: Session, owner: UUID, unread_only: bool) -> Inbox:
    query = select(Notification).where(Notification.owner_id == owner)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    return Inbox(items=[notification_data(row) for row in db.scalars(
        query.order_by(Notification.created_at.desc(), Notification.notification_id.desc())
    )], unread_count=_unread(db, owner))


def owned_notification(db: Session, owner: UUID, notification_id: UUID) -> Notification:
    row = db.scalar(select(Notification).where(Notification.owner_id == owner,
                    Notification.notification_id == notification_id).with_for_update())
    if row is None:
        raise ApiError(404, "NOTIFICATION_NOT_FOUND", "알림을 찾을 수 없습니다.")
    return row


def read_many(db: Session, owner: UUID, ids: list[UUID] | None = None) -> ReadCounts:
    query = update(Notification).where(Notification.owner_id == owner, Notification.read_at.is_(None))
    if ids is not None:
        selected = set(ids)
        owned = set(db.scalars(select(Notification.notification_id).where(
            Notification.owner_id == owner, Notification.notification_id.in_(selected),
        ).order_by(Notification.notification_id).with_for_update()))
        if owned != selected:
            raise ApiError(404, "NOTIFICATION_NOT_FOUND", "알림을 찾을 수 없습니다.")
        query = query.where(Notification.notification_id.in_(selected))
    updated = db.execute(query.values(read_at=datetime.now(UTC))).rowcount
    result = ReadCounts(updated_count=updated, unread_count=_unread(db, owner))
    db.commit()
    return result


def set_payment(db: Session, row: Notification, confirmed: bool) -> PaymentData:
    if row.notification_type != "RENT_DUE":
        raise ApiError(422, "INVALID_NOTIFICATION_TYPE", "월세 알림에서만 납부를 확인할 수 있습니다.")
    row.paid_at = (row.paid_at or datetime.now(UTC)) if confirmed else None
    result = PaymentData(notification_id=row.notification_id, payment_status=payment_status(row),
                         paid_at=utc(row.paid_at) if row.paid_at else None)
    db.commit()
    return result
