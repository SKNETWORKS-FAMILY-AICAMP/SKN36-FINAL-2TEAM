from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from ..account.schemas import AgeBand
from ..legal.guest import LegalCitation
from .assistant_public import AnswerStatus
from ..designs.lifestyle_schemas import Weights
from ..designs.schemas import DesignInput, Expense, FiniteNumber, HousingType, IncomeType, Location, VersionedInput, Won


ChatType = Literal["RECOMMENDATION", "CONTRACT", "ASSISTANT",]
ItemStatus = Literal["SUGGESTED", "CONFIRMED", "DELETED"]


class ChatCreate(DesignInput):
    chat_type: ChatType
    design_id: UUID | None = None
    contract_id: UUID | None = None


class Chat(BaseModel):
    chat_id: UUID
    chat_type: ChatType
    title: str
    design_id: UUID | None = None
    contract_id: UUID | None = None
    updated_at: datetime


class ChatResponse(BaseModel):
    chat: Chat


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


class DraftHousing(DesignInput):
    min_deposit: Won | None = None
    max_deposit: Won | None = None
    rent_limit_won: Won | None = None
    housing_types: Annotated[list[HousingType], Field(min_length=1, max_length=4)] | None = None
    min_area_m2: Annotated[FiniteNumber, Field(gt=0)] | None = None
    max_area_m2: Annotated[FiniteNumber, Field(gt=0)] | None = None


class DraftInput(DesignInput):
    # 경제 및 사용자 정보
    assets: Won | None = None
    monthly_income: Won | None = None
    monthly_support_won: Won | None = Field(default=None, exclude_if=lambda value: value is None)
    one_time_support_won: Won | None = Field(default=None, exclude_if=lambda value: value is None)
    income_type: IncomeType | None = None
    age_band: AgeBand | None = None

    # 생활비 및 저축 계획
    expenses: Annotated[
        list[Expense],
        Field(max_length=20),
    ] | None = None

    monthly_expenses_won: Won | None = None
    savings_goal_won: Won | None = None
    emergency_reserve_won: Won | None = None

    # 주거 및 통근 조건
    location: Location | None = None
    housing: DraftHousing | None = None

    # 추천 가중치
    weights: Weights | None = None


class ChatContext(BaseModel):
    values: DraftInput
    version: int
    item_statuses: dict[str, ItemStatus]


class ContextResponse(BaseModel):
    context: ChatContext


class ContextPatch(VersionedInput):
    values: DraftInput
    item_statuses: Annotated[dict[str, Literal["CONFIRMED", "DELETED"]], Field(max_length=24)] = Field(default_factory=dict)


class MessageRequest(DesignInput):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20_000)]
    client_message_id: UUID
    context_version: Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)] | None = None


class Message(BaseModel):
    message_id: UUID
    role: Literal["USER", "ASSISTANT"]
    content: str
    created_at: datetime

    answer_status: AnswerStatus | None = None
    legal_answer_status: AnswerStatus | None = None
    followup_question: str | None = None
    citations: list[LegalCitation] | None = None
    warnings: list[str] | None = None


class MessageResponse(BaseModel):
    user_message: Message
    assistant_message: Message
    context: ChatContext
    needs_clarification: bool

    chatbot_type: Literal["ASSISTANT"] | None = None
    answer_status: AnswerStatus | None = None
    legal_answer_status: AnswerStatus | None = None
    followup_question: str | None = None
