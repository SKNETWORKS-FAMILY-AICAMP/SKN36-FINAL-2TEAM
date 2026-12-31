from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from .schemas import Inbox, NotificationData, PaymentData, ReadCounts


def _unread(db: Session, owner: UUID) -> int:
    return db.scalar(text("SELECT count(*) FROM life.notifications WHERE user_id=:owner AND read_at IS NULL"),
                     {"owner": owner})


def _data(row) -> NotificationData:
    kinds = {"MOVING": "MOVE_IN", "DOCUMENT_DUE": "DOCUMENT_DEADLINE", "CONTRACT_EXPIRY": "CONTRACT_END"}
    return NotificationData(
        notification_id=row.notification_id, title=row.title, message=row.body or "", created_at=row.created_at,
        event_at=row.due_at, notification_type=kinds.get(row.kind, row.kind), read_at=row.read_at,
        target=None, payment_status=_payment(row), paid_at=row.paid_at,
    )


def _payment(row):
    return ("CONFIRMED" if row.paid_at is not None else "UNCONFIRMED") if row.kind == "RENT_DUE" else None


def list_inbox(db: Session, owner: UUID, unread_only: bool) -> Inbox:
    rows = db.execute(text("""
        SELECT * FROM life.notifications WHERE user_id=:owner AND (NOT :unread OR read_at IS NULL)
        ORDER BY created_at DESC,notification_id DESC
    """), {"owner": owner, "unread": unread_only})
    return Inbox(items=[_data(row) for row in rows], unread_count=_unread(db, owner))


def read_one(db: Session, owner: UUID, notification_id: UUID) -> NotificationData:
    row = db.execute(text("""
        UPDATE life.notifications SET read_at=coalesce(read_at,now())
         WHERE user_id=:owner AND notification_id=:id RETURNING *
    """), {"owner": owner, "id": notification_id}).one_or_none()
    if row is None:
        raise ApiError(404, "NOTIFICATION_NOT_FOUND", "알림을 찾을 수 없습니다.")
    result = _data(row)
    db.commit()
    return result


def read_many(db: Session, owner: UUID, ids: list[UUID] | None = None) -> ReadCounts:
    params = {"owner": owner}
    predicates = "user_id=:owner AND read_at IS NULL"
    if ids is not None:
        params["ids"] = list(set(ids))
        found = set(db.scalars(text("""
            SELECT notification_id FROM life.notifications
            WHERE user_id=:owner AND notification_id=ANY(:ids)
            ORDER BY notification_id FOR UPDATE
        """), params))
        if found != set(ids):
            raise ApiError(404, "NOTIFICATION_NOT_FOUND", "알림을 찾을 수 없습니다.")
        predicates += " AND notification_id=ANY(:ids)"
    changed = db.execute(text("UPDATE life.notifications SET read_at=now() WHERE " + predicates), params).rowcount
    result = ReadCounts(updated_count=changed, unread_count=_unread(db, owner))
    db.commit()
    return result


def payment(db: Session, owner: UUID, notification_id: UUID, confirmed: bool) -> PaymentData:
    params = {"owner": owner, "id": notification_id, "confirmed": confirmed}
    kind = db.scalar(text("""
        SELECT kind FROM life.notifications WHERE user_id=:owner AND notification_id=:id FOR UPDATE
    """), params)
    if kind is None:
        raise ApiError(404, "NOTIFICATION_NOT_FOUND", "알림을 찾을 수 없습니다.")
    if kind != "RENT_DUE":
        raise ApiError(422, "INVALID_NOTIFICATION_TYPE", "월세 알림에서만 납부를 확인할 수 있습니다.")
    row = db.execute(text("""
        UPDATE life.notifications SET paid_at=CASE WHEN :confirmed THEN coalesce(paid_at,now()) ELSE NULL END
         WHERE user_id=:owner AND notification_id=:id RETURNING notification_id,kind,paid_at
    """), params).one()
    result = PaymentData(notification_id=row.notification_id, payment_status=_payment(row), paid_at=row.paid_at)
    db.commit()
    return result
