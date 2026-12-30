"""도우미 Supervisor의 내부 REST 입출력 계약."""

from typing import Annotated, Literal

from pydantic import Field, JsonValue

from ..designs.schemas import DesignInput

from .model_contract import (
    ModelChatType,
    ModelKey,
    ModelMessage,
    ModelText,
)


LegalAnswerStatus = Literal[
    "ANSWERED",
    "CLARIFICATION_REQUIRED",
    "NO_EVIDENCE",
]


class AssistantStructuredContext(DesignInput):
    """도우미 모델에 전달할 구조화된 대화 상태."""

    values: dict[str, JsonValue] = Field(
        default_factory=dict,
    )

    field_states: dict[str, ModelKey] = Field(
        default_factory=dict,
    )


class AssistantRequest(DesignInput):
    """도우미 Supervisor 내부 호출 요청."""

    chat_type: Literal["ASSIST"] = "ASSIST"

    actor_type: Literal["MEMBER"] = "MEMBER"

    request_id: ModelKey

    trace_id: ModelKey

    context_version: Annotated[
        int,
        Field(strict=True, ge=1),
    ]

    message: ModelMessage

    structured_context: AssistantStructuredContext

    recent_messages: Annotated[
        list[ModelMessage],
        Field(max_length=10),
    ] = Field(default_factory=list)


class AssistantResponse(DesignInput):
    """도우미 Supervisor의 내부 응답."""

    assistant_message: ModelText

    intent: ModelKey

    answer_status: ModelKey

    needs_clarification: bool

    legal_answer_status: LegalAnswerStatus | None = None

    followup_question: ModelText | None = None

    handoff_target: ModelChatType | None = None

    next_question_key: ModelKey | None = None

    target_question_key: ModelKey | None = None

    extracted_values: dict[str, JsonValue] = Field(
        default_factory=dict,
    )

    extraction_states: dict[str, ModelKey] = Field(
        default_factory=dict,
    )

    citations: Annotated[
        list[ModelKey],
        Field(max_length=30),
    ] = Field(default_factory=list)

    proposed_actions: Annotated[
        list[dict[str, JsonValue]],
        Field(max_length=10),
    ] = Field(default_factory=list)