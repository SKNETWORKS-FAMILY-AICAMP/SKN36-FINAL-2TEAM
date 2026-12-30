from datetime import UTC, datetime, time, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..account.models import PushDevice, User
from .devices import push_allowed
from .models import Notification, PushDelivery, Rule
from .rules import KST, occurrence, utc
from .sources import Sources


def _create_notification(db: Session, rule: Rule, key: str, event: datetime, now: datetime) -> None:
    exists = db.scalar(select(Notification.notification_id).where(
        Notification.rule_id == rule.rule_id, Notification.occurrence_key == key,
    ))
    if exists is not None:
        return
    source = rule.source or {}
    target = ({"screen": "policy", "policy_id": source["policy_id"]} if "policy_id" in source else
              {"screen": "region", "admin_dong_id": source["admin_dong_id"]} if "admin_dong_id" in source else None)
    row = Notification(
        notification_id=uuid4(), rule_id=rule.rule_id, rule_version=rule.version, owner_id=rule.owner_id,
        occurrence_key=key, notification_type=rule.rule_type, title=rule.title, message="등록한 알림을 확인해 주세요.",
        created_at=now, event_at=event, target=target,
    )
    db.add(row)
    if push_allowed(db, rule.owner_id):
        db.flush()
        devices = db.scalars(select(PushDevice.device_id).where(
            PushDevice.user_id == rule.owner_id, PushDevice.enabled.is_(True),
        ))
        db.add_all(PushDelivery(notification_id=row.notification_id, device_id=device, due_at=now, attempts=0)
                   for device in devices)


def process_schedule(db: Session, sources: Sources, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    with db.begin():
        rule = db.scalar(select(Rule).where(Rule.enabled.is_(True), Rule.next_at <= now)
                         .order_by(Rule.next_at, Rule.rule_id).limit(1).with_for_update(skip_locked=True))
        if rule is None:
            return False
        user = db.get(User, rule.owner_id)
        if user is None or user.disabled_at is not None:
            rule.next_at = None
        elif rule.rule_type == "PRICE_WATCH":
            sample = sources.price(rule.source)
            rule.next_at = now + timedelta(minutes=5)
            if sample is not None:
                change = (sample.current / sample.previous - 1) * 100
                movement = {"UP": change, "DOWN": -change, "EITHER": abs(change)}[sources.direction]
                if movement + 1e-9 >= rule.source["threshold_pct"]:
                    _create_notification(db, rule, sample.version, now, now)
        elif rule.rule_type == "POLICY_DEADLINE":
            _process_policy(db, rule, sources, now)
        else:
            event = utc(rule.next_at) + timedelta(days=rule.lead_days)
            key = event.astimezone(KST).strftime("%Y-%m") if rule.recurrence == "MONTHLY" else event.isoformat()
            _create_notification(db, rule, key, event, now)
            rule.next_at = None
            if rule.recurrence == "MONTHLY":
                after = max(now, event + timedelta(seconds=1))
                rule.next_at = occurrence(rule, after) - timedelta(days=rule.lead_days)
        return True


def _process_policy(db: Session, rule: Rule, sources: Sources, now: datetime) -> None:
    row = sources.policy(rule.source["policy_id"])
    if row is None:
        rule.next_at = now + timedelta(minutes=5)
        return
    if row.deadline < now.astimezone(KST).date() or row.status not in {"OPEN", "UPCOMING"}:
        rule.version += 1
        rule.next_at = None
        return
    event = datetime.combine(row.deadline, time(9), KST)
    if rule.source.get("version") != row.version or utc(rule.scheduled_at) != event:
        rule.source = rule.source | {"version": row.version}
        rule.scheduled_at = event
        rule.version += 1
    due = event - timedelta(days=rule.lead_days)
    if due > now:
        rule.next_at = min(due, now + timedelta(minutes=5))
        return
    _create_notification(db, rule, f"{row.deadline}:{row.version}", event, now)
    rule.next_at = now + timedelta(minutes=5)


class PushGateway:
    def __init__(self, client: httpx.Client, url: str, token: str) -> None:
        self.client = client
        self.url = url
        self.token = token

    def send(self, delivery: PushDelivery, device: PushDevice, notice: Notification) -> bool:
        try:
            result = self.client.post(
                self.url, follow_redirects=False,
                headers={"Authorization": f"Bearer {self.token}",
                         "Idempotency-Key": f"{delivery.notification_id}:{delivery.device_id}"},
                json={"push_token": device.push_token, "platform": device.platform,
                      "notification_id": str(notice.notification_id), "title": notice.title, "message": notice.message},
            )
        except httpx.RequestError:
            return False
        return result.is_success


def process_delivery(db: Session, gateway: PushGateway, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    with db.begin():
        delivery = db.scalar(select(PushDelivery).where(PushDelivery.due_at <= now)
                             .order_by(PushDelivery.due_at).limit(1).with_for_update(skip_locked=True))
        if delivery is None:
            return False
        device = db.get(PushDevice, delivery.device_id, with_for_update=True)
        notice = db.get(Notification, delivery.notification_id)
        rule = db.get(Rule, notice.rule_id, with_for_update=True) if notice and notice.rule_id else None
        valid = (device is not None and device.enabled and notice is not None and device.user_id == notice.owner_id
                 and rule is not None and rule.enabled and rule.version == notice.rule_version
                 and push_allowed(db, device.user_id))
        if not valid or gateway.send(delivery, device, notice):
            delivery.due_at = None
        else:
            delivery.attempts += 1
            delivery.due_at = now + timedelta(minutes=2 ** delivery.attempts) if delivery.attempts < 3 else None
        return True
