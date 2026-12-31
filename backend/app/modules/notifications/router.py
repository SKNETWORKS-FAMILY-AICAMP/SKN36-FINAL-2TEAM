from datetime import UTC, datetime, time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from ..regions.region_codes import seoul_region_codes
from . import inbox, rules, v08_devices, v08_inbox, v08_rules
from .devices import detach_device, register_device
from .schemas import (
    CreateRule, DeviceData, DeviceInput, Inbox, PatchRule, Payment, PaymentData, PolicyRule, PriceRule, ReadBatch,
    ReadCounts, ReadOne, RulePage, SavedRule,
)
from .sources import load_sources


router = APIRouter(tags=["notifications"],
                   responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)})


def reply[T](request: Request, response: Response, data: T) -> SuccessResponse[T]:
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/notification-rules", operation_id="listNotificationRules", responses={400: {"model": ErrorResponse}})
def list_rules(request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
               cursor: Annotated[str | None, Query(max_length=64)] = None,
               limit: Annotated[int, Query(ge=1, le=100)] = 20) -> SuccessResponse[RulePage]:
    adapter = v08_rules if uses_v08(db) else rules
    return reply(request, response, adapter.list_rules(db, user.user_id, cursor, limit))


@router.post("/notification-rules", status_code=201, operation_id="createNotificationRule")
def create_rule(body: CreateRule, request: Request, response: Response, db: DatabaseSession,
                user: CurrentUser) -> SuccessResponse[SavedRule]:
    adapter = v08_rules if uses_v08(db) else rules
    return reply(request, response, SavedRule(rule=adapter.create_rules(db, user.user_id, body)))


@router.patch("/notification-rules/{rule_id}", operation_id="updateNotificationRule")
def patch_rule(rule_id: UUID, body: PatchRule, request: Request, response: Response, db: DatabaseSession,
               user: CurrentUser) -> SuccessResponse[SavedRule]:
    if uses_v08(db):
        return reply(request, response, SavedRule(rule=v08_rules.patch_rules(db, user.user_id, rule_id, body)))
    selected, rows = rules.lock_rules(db, user.user_id, rule_id)
    return reply(request, response, SavedRule(rule=rules.patch_rules(db, selected, rows, body)))


@router.delete("/notification-rules/{rule_id}", status_code=204, operation_id="deleteNotificationRule")
def delete_rule(rule_id: UUID, db: DatabaseSession, user: CurrentUser) -> Response:
    if uses_v08(db):
        v08_rules.delete_rules(db, user.user_id, rule_id)
    else:
        _, rows = rules.lock_rules(db, user.user_id, rule_id)
        for row in rows:
            db.delete(row)
        db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.post("/notification-rules/price-watch", status_code=201, operation_id="createPriceWatchRule")
def price_watch(body: PriceRule, request: Request, response: Response, db: DatabaseSession,
                user: CurrentUser) -> SuccessResponse[SavedRule]:
    codes = seoul_region_codes()
    if body.admin_dong_id not in codes["ADMIN_DONG"]:
        raise ApiError(404, "REGION_NOT_FOUND", "행정동을 찾을 수 없습니다.")
    sources = load_sources(request.app.state.settings.notification_sources_file)
    source = body.model_dump(mode="json")
    if sources.price(source) is None:
        raise ApiError(503, "PRICE_DATA_UNAVAILABLE", "합의된 기준의 시세 데이터를 사용할 수 없습니다.")
    if uses_v08(db):
        return reply(request, response, SavedRule(rule=v08_rules.price_watch(db, user.user_id, body)))
    row = rules.add_rule(db, user.user_id, rule_type="PRICE_WATCH", title="지역 시세 변동",
                         enabled=True, recurrence="ONCE", day_of_month=None, lead_days=1,
                         scheduled_at=datetime.now(UTC), source=source)
    result = SavedRule(rule=rules.rule_data(row))
    db.commit()
    return reply(request, response, result)


@router.post("/notification-rules/policy-deadline", status_code=201, operation_id="createPolicyDeadlineRule")
def policy_deadline(body: PolicyRule, request: Request, response: Response, db: DatabaseSession,
                    user: CurrentUser) -> SuccessResponse[SavedRule]:
    if uses_v08(db):
        return reply(request, response, SavedRule(rule=v08_rules.policy_deadline(db, user.user_id, body)))
    settings = request.app.state.settings
    sources = load_sources(settings.notification_sources_file)
    if not sources.policies:
        raise ApiError(503, "POLICY_DATA_UNAVAILABLE", "검증된 정책 마감 데이터를 사용할 수 없습니다.")
    policy = sources.policy(body.policy_id)
    if policy is None:
        raise ApiError(404, "POLICY_NOT_FOUND", "주거 정책을 찾을 수 없습니다.")
    if policy.status not in {"OPEN", "UPCOMING"} or policy.deadline < datetime.now(rules.KST).date():
        raise ApiError(422, "POLICY_DEADLINE_UNAVAILABLE", "알림을 등록할 수 있는 신청 마감일이 없습니다.")
    row = rules.add_rule(db, user.user_id, rule_type="POLICY_DEADLINE", title="주거정책 신청 마감",
                         enabled=True, recurrence="ONCE", day_of_month=None, lead_days=body.lead_days,
                         scheduled_at=datetime.combine(policy.deadline, time(9), rules.KST),
                         source={"policy_id": body.policy_id, "version": policy.version})
    # Recheck the source before the actual due time as policy deadlines may move earlier.
    row.next_at = datetime.now(UTC)
    result = SavedRule(rule=rules.rule_data(row))
    db.commit()
    return reply(request, response, result)


@router.get("/notifications", operation_id="listNotifications")
def list_notifications(request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
                       unread_only: bool = False) -> SuccessResponse[Inbox]:
    adapter = v08_inbox if uses_v08(db) else inbox
    return reply(request, response, adapter.list_inbox(db, user.user_id, unread_only))


@router.patch("/notifications/{notification_id}/read", operation_id="readNotification")
def read_one(notification_id: UUID, request: Request, response: Response, db: DatabaseSession,
             user: CurrentUser) -> SuccessResponse[ReadOne]:
    if uses_v08(db):
        return reply(request, response, ReadOne(notification=v08_inbox.read_one(db, user.user_id, notification_id)))
    row = inbox.owned_notification(db, user.user_id, notification_id)
    row.read_at = row.read_at or datetime.now(UTC)
    result = ReadOne(notification=inbox.notification_data(row))
    db.commit()
    return reply(request, response, result)


@router.post("/notifications/read-all", operation_id="readAllNotifications")
def read_all(request: Request, response: Response, db: DatabaseSession, user: CurrentUser) -> SuccessResponse[ReadCounts]:
    adapter = v08_inbox if uses_v08(db) else inbox
    return reply(request, response, adapter.read_many(db, user.user_id))


@router.post("/notifications/read-batch", operation_id="readSelectedNotifications")
def read_batch(body: ReadBatch, request: Request, response: Response, db: DatabaseSession,
               user: CurrentUser) -> SuccessResponse[ReadCounts]:
    adapter = v08_inbox if uses_v08(db) else inbox
    return reply(request, response, adapter.read_many(db, user.user_id, body.notification_ids))


@router.patch("/notifications/{notification_id}/payment", operation_id="confirmRentPayment")
def payment(notification_id: UUID, body: Payment, request: Request, response: Response, db: DatabaseSession,
            user: CurrentUser) -> SuccessResponse[PaymentData]:
    if uses_v08(db):
        return reply(request, response, v08_inbox.payment(db, user.user_id, notification_id, body.confirmed))
    row = inbox.owned_notification(db, user.user_id, notification_id)
    return reply(request, response, inbox.set_payment(db, row, body.confirmed))


@router.post("/users/me/devices", status_code=201, operation_id="registerPushDevice")
def device(body: DeviceInput, request: Request, response: Response, db: DatabaseSession,
           user: CurrentUser) -> SuccessResponse[DeviceData]:
    if uses_v08(db):
        key = request.app.state.settings.database_push_token_key
        return reply(request, response, v08_devices.register_device(db, user.user_id, body, key))
    return reply(request, response, register_device(db, user.user_id, body))


@router.delete("/users/me/devices/{device_id}", status_code=204, operation_id="detachPushDevice")
def remove_device(device_id: UUID, db: DatabaseSession, user: CurrentUser) -> Response:
    adapter = v08_devices.detach_device if uses_v08(db) else detach_device
    adapter(db, user.user_id, device_id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})
