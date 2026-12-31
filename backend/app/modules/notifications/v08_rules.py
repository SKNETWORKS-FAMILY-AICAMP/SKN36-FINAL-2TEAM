from datetime import UTC, datetime, time
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from . import rules
from .models import Rule
from .schemas import RulePage


TO_KIND = {"MOVE_IN": "MOVING", "DOCUMENT_DEADLINE": "DOCUMENT_DUE", "CONTRACT_END": "CONTRACT_EXPIRY"}
FROM_KIND = {kind: name for name, kind in TO_KIND.items()}


def _dto(row) -> Rule:
    return Rule(rule_id=row.rule_id, owner_id=row.user_id, rule_type=FROM_KIND.get(row.kind, row.kind),
                title=row.title, enabled=row.enabled, version=row.version, recurrence=row.repeat_rule or "ONCE",
                day_of_month=row.day_of_month, lead_days=row.lead_days,
                scheduled_at=row.scheduled_at, next_at=row.next_at, event_id=row.event_id,
                contract_id=row.contract_id,
                source={} if row.policy_id is not None or row.dong is not None else None)


def _reply(row):
    if row.scheduled_at is None:
        raise ApiError(503, "NOTIFICATION_SCHEDULE_UNAVAILABLE", "기존 알림 규칙의 기준 일정을 확인할 수 없습니다.")
    return rules.rule_data(_dto(row))


def list_rules(db: Session, owner: UUID, cursor: str | None, limit: int):
    params = {"owner": owner, "limit": limit + 1}
    clause = ""
    if cursor is not None:
        try:
            after = UUID(hex=cursor)
            if after.hex != cursor:
                raise ValueError
        except ValueError:
            raise ApiError(400, "INVALID_CURSOR", "알림 규칙 커서가 올바르지 않습니다.") from None
        params["after"] = after
        clause = " AND rule_id>:after"
    rows = db.execute(text("SELECT * FROM life.notification_rules WHERE user_id=:owner" + clause
                           + " ORDER BY rule_id LIMIT :limit"), params).all()
    return RulePage(items=[_reply(row) for row in rows[:limit]],
                    next_cursor=rows[limit - 1].rule_id.hex if len(rows) > limit else None)


def _insert(db: Session, owner: UUID, *, rule_type: str, title: str, enabled: bool, recurrence: str,
            day_of_month, lead_days: int, scheduled_at, event_id=None, policy_id=None, dong=None,
            threshold=None, housing_codes=None):
    draft = Rule(rule_id=uuid4(), owner_id=owner, rule_type=rule_type, title=title, enabled=enabled, version=1,
                 recurrence=recurrence, day_of_month=day_of_month, lead_days=lead_days, scheduled_at=scheduled_at)
    rules._check_schedule(draft)
    rules.reset_next(draft, datetime.now(UTC))
    db.execute(text("""
        INSERT INTO life.notification_rules(rule_id,user_id,kind,title,enabled,repeat_rule,day_of_month,lead_days,
            scheduled_at,next_at,event_id,policy_id,dong,threshold_pct,housing_codes)
        VALUES (:id,:owner,:kind,:title,:enabled,:repeat,:day,:lead,:anchor,:next,:event,:policy,:dong,:threshold,:types)
    """), {"id": draft.rule_id, "owner": owner, "kind": TO_KIND.get(rule_type, rule_type), "title": title,
           "enabled": enabled, "repeat": recurrence, "day": day_of_month, "lead": lead_days,
           "anchor": scheduled_at, "next": draft.next_at, "event": event_id, "policy": policy_id,
           "dong": dong, "threshold": threshold, "types": housing_codes})
    return draft


def create_rules(db: Session, owner: UUID, body):
    values = body.model_dump()
    if body.rule_type == "MOVE_IN":
        if body.recurrence != "ONCE" or body.lead_days not in {0, 1, 7}:
            raise ApiError(422, "INVALID_SCHEDULE", "이사 일정은 한 번 등록하며 7일·1일 전에 알립니다.")
        event = uuid4()
        first = _insert(db, owner, **(values | {"event_id": event, "lead_days": body.lead_days or 7}))
        _insert(db, owner, **(values | {"event_id": event, "lead_days": 1 if first.lead_days == 7 else 7}))
    else:
        first = _insert(db, owner, **values)
    result = rules.rule_data(first)
    db.commit()
    return result


def _locked(db: Session, owner: UUID, rule_id: UUID):
    params = {"owner": owner, "id": rule_id}
    rows = db.execute(text("""
        SELECT r.* FROM life.notification_rules r JOIN life.notification_rules source
          ON source.user_id=r.user_id AND (r.rule_id=source.rule_id OR r.event_id=source.event_id)
        WHERE source.user_id=:owner AND source.rule_id=:id ORDER BY r.rule_id FOR UPDATE OF r
    """), params).all()
    selected = next((row for row in rows if row.rule_id == rule_id), None)
    if selected is None:
        raise ApiError(404, "RULE_NOT_FOUND", "알림 규칙을 찾을 수 없습니다.")
    return selected, rows


def patch_rules(db: Session, owner: UUID, rule_id: UUID, body):
    selected, rows = _locked(db, owner, rule_id)
    if selected.version != body.version:
        raise ApiError(409, "VERSION_CONFLICT", "최신 알림 규칙을 다시 조회해 주세요.")
    updates = body.model_dump(exclude_unset=True, exclude={"version"})
    if not updates or any(value is None and key != "day_of_month" for key, value in updates.items()):
        raise ApiError(422, "INVALID_SCHEDULE", "변경할 알림 규칙을 확인해 주세요.")
    if any((selected.contract_id, selected.policy_id, selected.dong)) and set(updates) - {"enabled", "title"}:
        raise ApiError(422, "INVALID_SCHEDULE", "연결된 일정은 원본에서 변경해 주세요.")
    if selected.event_id is not None and (
        updates.get("recurrence", "ONCE") != "ONCE" or updates.get("lead_days", selected.lead_days) != selected.lead_days
    ):
        raise ApiError(422, "INVALID_SCHEDULE", "이사 알림의 7일·1일 기준을 유지해 주세요.")
    result = None
    for row in rows:
        draft = _dto(row)
        for key, val in updates.items():
            setattr(draft, key, val)
        if draft.scheduled_at is None:
            raise ApiError(503, "NOTIFICATION_SCHEDULE_UNAVAILABLE", "기존 알림 규칙의 기준 일정을 확인할 수 없습니다.")
        rules._check_schedule(draft)
        rules.reset_next(draft, datetime.now(UTC))
        draft.version += 1
        db.execute(text("""
            UPDATE life.notification_rules SET scheduled_at=:anchor,next_at=:next,version=:version,
                title=:title,enabled=:enabled,repeat_rule=:repeat,day_of_month=:day,lead_days=:lead
            WHERE user_id=:owner AND rule_id=:id
        """), {"owner": owner, "id": row.rule_id, "anchor": draft.scheduled_at, "next": draft.next_at,
               "version": draft.version, "title": draft.title, "enabled": draft.enabled, "repeat": draft.recurrence,
               "day": draft.day_of_month, "lead": draft.lead_days})
        if row.rule_id == rule_id:
            result = rules.rule_data(draft)
    db.commit()
    return result


def delete_rules(db: Session, owner: UUID, rule_id: UUID) -> None:
    _, rows = _locked(db, owner, rule_id)
    db.execute(text("DELETE FROM life.notification_rules WHERE user_id=:owner AND rule_id=ANY(:ids)"),
               {"owner": owner, "ids": [row.rule_id for row in rows]})
    db.commit()


def price_watch(db: Session, owner: UUID, body):
    if db.scalar(text("SELECT dong FROM ref.admin_dongs WHERE dong=:dong"), {"dong": body.admin_dong_id}) is None:
        raise ApiError(404, "REGION_NOT_FOUND", "행정동을 찾을 수 없습니다.")
    row = _insert(db, owner, rule_type="PRICE_WATCH", title="지역 시세 변동", enabled=True, recurrence="ONCE",
                  day_of_month=None, lead_days=1, scheduled_at=datetime.now(UTC), dong=body.admin_dong_id,
                  threshold=body.threshold_pct, housing_codes=body.housing_types)
    result = rules.rule_data(row)
    db.commit()
    return result


def policy_deadline(db: Session, owner: UUID, body):
    row = db.execute(text("""
        SELECT policy_id,closes_on,closes_at_kst FROM policy.published WHERE policy_key=:key
        ORDER BY published_at DESC,policy_id DESC LIMIT 1
    """), {"key": body.policy_id}).one_or_none()
    if row is None:
        raise ApiError(404, "POLICY_NOT_FOUND", "주거 정책을 찾을 수 없습니다.")
    if row.closes_on is None or row.closes_on < datetime.now(rules.KST).date():
        raise ApiError(422, "POLICY_DEADLINE_UNAVAILABLE", "알림을 등록할 수 있는 신청 마감일이 없습니다.")
    draft = _insert(db, owner, rule_type="POLICY_DEADLINE", title="주거정책 신청 마감", enabled=True,
                    recurrence="ONCE", day_of_month=None, lead_days=body.lead_days,
                    scheduled_at=datetime.combine(row.closes_on, row.closes_at_kst or time(9), rules.KST),
                    policy_id=row.policy_id)
    result = rules.rule_data(draft)
    db.commit()
    return result
