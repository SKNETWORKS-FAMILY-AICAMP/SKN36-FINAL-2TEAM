from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, SecretStr, StringConstraints

from ..contracts.schemas import Version
from ..designs.schemas import DesignInput


Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Day = Annotated[int, Field(strict=True, ge=1, le=31)]
Lead = Annotated[int, Field(strict=True, ge=0, le=365)]
Flag = Annotated[bool, Field(strict=True)]
Platform = Literal["ANDROID", "IOS", "WEB"]
Recurrence = Literal["ONCE", "MONTHLY"]


class CreateRule(DesignInput):
    rule_type: Literal["RENT_DUE", "MOVE_IN", "CONTRACT_END", "DOCUMENT_DEADLINE", "CUSTOM"]
    scheduled_at: AwareDatetime
    title: Title
    enabled: Flag = True
    recurrence: Recurrence = "ONCE"
    day_of_month: Day | None = None
    lead_days: Lead = 0


class PatchRule(DesignInput):
    version: Version
    scheduled_at: AwareDatetime | None = None
    title: Title | None = None
    enabled: Flag | None = None
    recurrence: Recurrence | None = None
    day_of_month: Day | None = None
    lead_days: Lead | None = None


class RuleData(DesignInput):
    rule_id: UUID
    rule_type: str
    title: str
    enabled: bool
    version: int
    recurrence: Recurrence
    day_of_month: int | None
    lead_days: int
    scheduled_at: datetime


class SavedRule(DesignInput):
    rule: RuleData


class RulePage(DesignInput):
    items: list[RuleData]
    next_cursor: str | None


class PriceRule(DesignInput):
    admin_dong_id: Annotated[str, Field(pattern=r"^11[0-9]{8}$")]
    threshold_pct: Annotated[float, Field(gt=0, le=100, allow_inf_nan=False)]
    housing_types: Annotated[list[Literal["APARTMENT", "MULTI_FAMILY", "OFFICETEL", "DETACHED"]], Field(max_length=4)] = Field(default_factory=list)


class PolicyRule(DesignInput):
    policy_id: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")]
    lead_days: Lead


class NotificationData(DesignInput):
    notification_id: UUID
    title: str
    message: str
    created_at: datetime
    notification_type: str
    event_at: datetime
    read_at: datetime | None
    target: dict[str, str] | None
    payment_status: Literal["CONFIRMED", "UNCONFIRMED"] | None
    paid_at: datetime | None


class Inbox(DesignInput):
    items: list[NotificationData]
    unread_count: int


class ReadOne(DesignInput):
    notification: NotificationData


class ReadBatch(DesignInput):
    notification_ids: Annotated[list[UUID], Field(min_length=1, max_length=200)]


class ReadCounts(DesignInput):
    updated_count: int
    unread_count: int


class Payment(DesignInput):
    confirmed: Flag


class PaymentData(DesignInput):
    notification_id: UUID
    payment_status: Literal["CONFIRMED", "UNCONFIRMED"]
    paid_at: datetime | None


class DeviceInput(DesignInput):
    platform: Platform
    push_token: Annotated[SecretStr, Field(min_length=1, max_length=4096)]


class DeviceData(DesignInput):
    device_id: UUID
    platform: Platform
