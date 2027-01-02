"""신규 계약의 공용 타입과 확정 enum. 미합의 코드는 문자열로 보존."""
from datetime import date
from enum import StrEnum
from math import isclose
from typing import Annotated, Self, TypeVar

from pydantic import AfterValidator, Field, JsonValue, StrictBool, StrictStr, model_validator

from app.core.enums import AmenityGroup, PriorityDimension
from app.core.types import Count, Weight
from app.schemas.common import BaseSchema, RuntimeContext, ToolError, ToolMeta, ToolResult
from app.schemas.message import Message

Text = Annotated[StrictStr, Field(min_length=1)]
# 기존 행정동 코드 형식과 별개로 V3.1 DTO는 string 식별자를 사용.
# 실제 DB 행정동 ID 확인은 adapter/조회 계층 책임.
RegionId = Text
Step = Annotated[int, Field(strict=True, ge=1, le=7)]
PositiveInt = Annotated[int, Field(strict=True, gt=0)]
NonnegativeNumber = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
SignedNumber = Annotated[float, Field(strict=True, allow_inf_nan=False)]
JsonObject = dict[str, JsonValue]


def validate_date(value: str) -> str:
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return value


IsoDate = Annotated[StrictStr, AfterValidator(validate_date)]


def validate_priority(value: list[PriorityDimension]) -> list[PriorityDimension]:
    if len(value) != 3 or set(value) != set(PriorityDimension):
        raise ValueError("Priority must contain housing, commute, life exactly once")
    return value


PriorityOrder = Annotated[
    list[PriorityDimension], Field(min_length=3, max_length=3),
    AfterValidator(validate_priority),
]


def validate_group_weights(value: dict[AmenityGroup, Weight]) -> dict[AmenityGroup, Weight]:
    if set(value) != set(AmenityGroup):
        raise ValueError("Weights must contain all seven amenity groups")
    if not isclose(sum(value.values()), 1.0, rel_tol=0, abs_tol=1e-6):
        raise ValueError("Group weights must sum to 1")
    return value


GroupWeights = Annotated[dict[AmenityGroup, Weight], AfterValidator(validate_group_weights)]
# 전체 세부 시설 가중치 합은 1. 활성 시설별 균등 배분과 프리셋 대조는 R2에서 검증.
def validate_facility_weights(value: dict[str, float]) -> dict[str, float]:
    if not value or not isclose(sum(value.values()), 1.0, rel_tol=0, abs_tol=1e-6):
        raise ValueError("Facility weights must be nonempty and sum to 1")
    return value


FacilityWeights = Annotated[dict[Text, Weight], AfterValidator(validate_facility_weights)]


class InferenceMethod(StrEnum):
    PROMPT_BASED = "PROMPT_BASED"
    FINE_TUNED = "FINE_TUNED"


class ScopeStatus(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


class DataStatus(StrEnum):
    OK = "OK"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


class PointStatus(StrEnum):
    OK = "OK"
    INSUFFICIENT = "INSUFFICIENT"
    UNKNOWN = "UNKNOWN"

class CommuteConditionStatus(StrEnum):
    WITHIN = "WITHIN"
    EXCEEDS = "EXCEEDS"
    UNKNOWN = "UNKNOWN"


class SpatialExecutionMode(StrEnum):
    MARKET_COMPARISON = "MARKET_COMPARISON"
    RECOMMENDATION = "RECOMMENDATION"


class BudgetExecutionMode(StrEnum):
    BUDGET_PREVIEW = "BUDGET_PREVIEW"
    MARKET_COMPARISON = "MARKET_COMPARISON"
    FINAL_BUDGET_CHECK = "FINAL_BUDGET_CHECK"
    INDEPENDENCE_PLAN = "INDEPENDENCE_PLAN"


class StepStatus(StrEnum):
    COLLECTING = "COLLECTING"
    PROCESSING = "PROCESSING"
    WAITING_USER = "WAITING_USER"
    CONFIRMING = "CONFIRMING"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    ERROR = "ERROR"

class BudgetActionCode(StrEnum):
    SEARCH_LOW_COST = "SEARCH_LOW_COST"
    PRIORITIZE_HOUSING = "PRIORITIZE_HOUSING"
    RELAX_CONDITIONS = "RELAX_CONDITIONS"
    ADD_SUPPORT = "ADD_SUPPORT"
    PLAN_INDEPENDENCE = "PLAN_INDEPENDENCE"
    KEEP_CONDITIONS = "KEEP_CONDITIONS"


class Action(BaseSchema):
    # 내부 선택지 계약. 외부 API 포맷 변경은 하지 않는다.
    key: Text
    label: Text


class BudgetAction(Action):
    key: BudgetActionCode


class Evidence(BaseSchema):
    evidence_id: Text
    category: Text
    source_ref: Text
    data_version: Text
    metrics: JsonObject
    limitations: list[Text]


def check_evidence(messages: list[Message], evidence_ids: list[str]) -> None:
    ids = [m.id for m in messages]
    if len(ids) != len(set(ids)):
        raise ValueError("Message ids must be unique")
    if len(evidence_ids) != len(set(evidence_ids)):
        raise ValueError("Evidence ids must be unique")
    if not set(evidence_ids).issubset({m.id for m in messages if m.role == "user"}):
        raise ValueError("Lifestyle evidence must reference provided user messages")


def check_area(minimum: float | None, maximum: float | None) -> None:
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValueError("Minimum area must not exceed maximum area")


def check_commute(desired: float | None, maximum: float) -> None:
    if desired is not None and desired > maximum:
        raise ValueError("Desired commute must not exceed maximum commute")


class WorkflowState(BaseSchema):
    session_id: Text
    current_step: Step
    step_status: StepStatus
    context_version: Annotated[int, Field(strict=True, ge=0)]
    completed_steps: list[Step]
    pending_action: JsonObject | None
    missing_fields: list[Text]
    invalidated_results: list[Text]

    @model_validator(mode="after")
    def validate_steps(self) -> Self:
        if len(self.completed_steps) != len(set(self.completed_steps)):
            raise ValueError("Completed steps must be unique")
        return self


class FrontendState(BaseSchema):
    current_step: Step
    step_status: StepStatus
    requires_input: StrictBool
    context_version: Annotated[int, Field(strict=True, ge=0)]


class FrontendResponse(BaseSchema):
    """V2.0 내부 제안 DTO. 기존 외부 ChatResponse를 교체하지 않음."""
    message: StrictStr
    data: JsonObject
    actions: list[Action]
    state: FrontendState

# 기존 응답 envelope를 상속해 기존 API 및 #193 진단과 분리.
class RecommendationToolMeta(ToolMeta):
    execution_time_ms: Count | None = None


T = TypeVar("T")


class RecommendationToolResult(ToolResult[T]):
    meta: RecommendationToolMeta
