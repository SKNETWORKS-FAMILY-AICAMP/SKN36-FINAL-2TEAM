
from typing import Annotated, Literal

from pydantic import Field, JsonValue, StringConstraints

from ..designs.schemas import DesignInput

from .schemas import DraftInput, ItemStatus
from ..designs.budget_limit_schemas import (
    BudgetLimitResult,
)
from ..market_comparison.schemas import (
    MarketCompareResult,
)


ModelText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=20_000,
    ),
]

ModelKey = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
    ),
]

ModelChatType = Literal[
    "RECOMMEND",
    "ASSIST",
]


class ModelMessage(DesignInput):
    """모델 서버에 전달하는 단일 대화 메시지."""

    id: ModelKey
    role: Literal["user", "assistant"]
    text: ModelText

class ModelMarketContext(DesignInput):
    """백엔드가 검증한 시장 비교 정보."""

    status: Literal[
        "OK",
        "PARTIAL",
        "NO_DATA",
        "UNAVAILABLE",
    ]

    data: MarketCompareResult | None

    warning_codes: list[ModelKey] = Field(
        default_factory=list
    )

class ModelStructuredContext(DesignInput):
    """저장된 대화 조건 및 검증된 계산 근거."""

    values: DraftInput

    field_states: dict[str, ItemStatus] = Field(
        default_factory=dict
    )

    verified_budget: BudgetLimitResult | None = None

    verified_market: ModelMarketContext | None = None


class SupervisorRequest(DesignInput):
    """추천 Supervisor 내부 호출 요청."""

    message: ModelMessage

    chat_type: Literal["RECOMMEND"]

    current_question_key: ModelKey | None

    structured_context: ModelStructuredContext

    available_actions: Annotated[
        list[ModelKey],
        Field(max_length=50),
    ]

    recent_messages: Annotated[
        list[ModelMessage],
        Field(max_length=10),
    ] = Field(default_factory=list)

    workflow_context: dict[str, JsonValue] | None = Field(default=None, exclude=True)


class SupervisorResponse(DesignInput):
    """추천 Supervisor 응답 계약."""

    # 세부 enum은 모델 담당자와 협의 후 확정한다.
    intent: ModelKey
    answer_status: ModelKey

    assistant_message: ModelText

    # 모델이 추출한 값은 사용자 확정값이 아니다.
    extracted_values: DraftInput

    field_states: Annotated[
        dict[str, ModelKey],
        Field(max_length=50),
    ]

    next_question_key: ModelKey | None
    target_question_key: ModelKey | None

    handoff_target: ModelChatType | None

    legal_answer_status: ModelKey | None

    # 내부 실행 결과이며 공개 API에 직접 반환하지 않는다.
    tool_results: Annotated[
        list[dict[str, JsonValue]],
        Field(max_length=28),
    ]
