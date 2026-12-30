from calendar import monthrange
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from .models import Rule
from .schemas import CreateRule, PatchRule, RuleData, RulePage


KST = ZoneInfo("Asia/Seoul")


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def occurrence(rule: Rule, now: datetime) -> datetime:
    start = utc(rule.scheduled_at).astimezone(KST)
    if rule.recurrence == "ONCE":
        return start
    today = now.astimezone(KST)
    year, month = max((start.year, start.month), (today.year, today.month))
    candidate = start.replace(year=year, month=month, day=min(rule.day_of_month, monthrange(year, month)[1]))
    if candidate < start or candidate < today:
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        candidate = start.replace(year=year, month=month, day=min(rule.day_of_month, monthrange(year, month)[1]))
    return candidate


def reset_next(rule: Rule, now: datetime) -> None:
    if not rule.enabled:
        rule.next_at = None
    elif rule.rule_type != "PRICE_WATCH":
        rule.next_at = occurrence(rule, now) - timedelta(days=rule.lead_days)
    else:
        rule.next_at = now


def rule_data(row: Rule) -> RuleData:
    return RuleData(rule_id=row.rule_id, rule_type=row.rule_type, title=row.title, enabled=row.enabled,
                    version=row.version, recurrence=row.recurrence, day_of_month=row.day_of_month,
                    lead_days=row.lead_days, scheduled_at=utc(row.scheduled_at))


def list_rules(db: Session, owner: UUID, cursor: str | None, limit: int) -> RulePage:
    query = select(Rule).where(Rule.owner_id == owner)
    if cursor is not None:
        try:
            after = UUID(hex=cursor)
            if after.hex != cursor:
                raise ValueError
        except ValueError:
            raise ApiError(400, "INVALID_CURSOR", "알림 규칙 커서가 올바르지 않습니다.") from None
        query = query.where(Rule.rule_id > after)
    rows = list(db.scalars(query.order_by(Rule.rule_id).limit(limit + 1)))
    return RulePage(items=[rule_data(row) for row in rows[:limit]],
                    next_cursor=rows[limit - 1].rule_id.hex if len(rows) > limit else None)


def add_rule(db: Session, owner: UUID, **values) -> Rule:
    row = Rule(rule_id=uuid4(), owner_id=owner, version=1, **values)
    _check_schedule(row)
    reset_next(row, datetime.now(UTC))
    db.add(row)
    return row


def create_rules(db: Session, owner: UUID, body: CreateRule) -> RuleData:
    values = body.model_dump()
    if body.rule_type == "MOVE_IN":
        if body.recurrence != "ONCE" or body.lead_days not in {0, 1, 7}:
            raise ApiError(422, "INVALID_SCHEDULE", "이사 일정은 한 번 등록하며 7일·1일 전에 알립니다.")
        event_id = uuid4()
        first = add_rule(db, owner, **(values | {"event_id": event_id, "lead_days": body.lead_days or 7}))
        add_rule(db, owner, **(values | {"event_id": event_id, "lead_days": 1 if first.lead_days == 7 else 7}))
    else:
        first = add_rule(db, owner, **values)
    result = rule_data(first)
    db.commit()
    return result


def lock_rules(db: Session, owner: UUID, rule_id: UUID) -> tuple[Rule, list[Rule]]:
    row = db.scalar(select(Rule).where(Rule.rule_id == rule_id, Rule.owner_id == owner))
    if row is None:
        raise ApiError(404, "RULE_NOT_FOUND", "알림 규칙을 찾을 수 없습니다.")
    scope = Rule.event_id == row.event_id if row.event_id else Rule.rule_id == rule_id
    rows = list(db.scalars(select(Rule).where(Rule.owner_id == owner, scope).order_by(Rule.rule_id)
                           .with_for_update().execution_options(populate_existing=True)))
    selected = next((item for item in rows if item.rule_id == rule_id), None)
    if selected is None:
        raise ApiError(404, "RULE_NOT_FOUND", "알림 규칙을 찾을 수 없습니다.")
    return selected, rows


def patch_rules(db: Session, selected: Rule, rows: list[Rule], body: PatchRule) -> RuleData:
    if selected.version != body.version:
        raise ApiError(409, "VERSION_CONFLICT", "최신 알림 규칙을 다시 조회해 주세요.")
    updates = body.model_dump(exclude_unset=True, exclude={"version"})
    if not updates or any(value is None and key != "day_of_month" for key, value in updates.items()):
        raise ApiError(422, "INVALID_SCHEDULE", "변경할 알림 규칙을 확인해 주세요.")
    if selected.contract_id is not None or selected.source is not None:
        if set(updates) - {"enabled", "title"}:
            raise ApiError(422, "INVALID_SCHEDULE", "연결된 일정은 원본에서 변경해 주세요.")
    if selected.event_id is not None and (
        updates.get("recurrence", "ONCE") != "ONCE" or updates.get("lead_days", selected.lead_days) != selected.lead_days
    ):
        raise ApiError(422, "INVALID_SCHEDULE", "이사 알림의 7일·1일 기준을 유지해 주세요.")
    for row in rows:
        for key, value in updates.items():
            setattr(row, key, value)
        _check_schedule(row)
        row.version += 1
        reset_next(row, datetime.now(UTC))
    result = rule_data(selected)
    db.commit()
    return result


def _check_schedule(row: Rule) -> None:
    if (row.recurrence == "MONTHLY") != (row.day_of_month is not None):
        raise ApiError(422, "INVALID_SCHEDULE", "매월 반복에는 납부일을 지정해 주세요.")


def sync_contract_rule(db: Session, owner: UUID, contract_id: UUID, due_on: date | None) -> None:
    rule = db.scalar(select(Rule).where(Rule.contract_id == contract_id).with_for_update())
    if due_on is None:
        if rule is not None:
            db.delete(rule)
        return
    due = datetime.combine(due_on, time(9), KST)
    if rule is None:
        add_rule(db, owner, contract_id=contract_id, rule_type="CONTRACT_END", title="계약 종료일",
                 scheduled_at=due, enabled=True, recurrence="ONCE", day_of_month=None, lead_days=0)
    elif utc(rule.scheduled_at) != due:
        rule.scheduled_at = due
        rule.version += 1
        reset_next(rule, datetime.now(UTC))
