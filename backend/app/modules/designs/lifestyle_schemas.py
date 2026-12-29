from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from .schemas import DesignInput, HousingType, VersionedInput
from .lifestyle_contract import (
    LifestyleType,
    LifestylePriority,
    LifestyleClassificationResult,
    LifestyleWeightResult,
)

from datetime import datetime
from pydantic import field_validator
from .schemas import as_utc

Weight = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class Weights(DesignInput):
    housing_cost_weight: Weight
    commute_weight: Weight
    facility_weight: Weight
    facility_weights: Annotated[dict[str, Weight], Field(max_length=14)] | None = None


class Answer(DesignInput):
    question_id: UUID
    answer: Annotated[str, Field(min_length=1, max_length=60)]


class QuestionsRequest(DesignInput):
    mode: Literal["preferences", "conditions"] = "preferences"
    revision_id: UUID | None = None
    answers: Annotated[list[Answer], Field(max_length=5)] = Field(default_factory=list)
    max_questions: Annotated[int, Field(strict=True, ge=1, le=5)] = 5


class Question(BaseModel):
    question_id: UUID
    category: str
    prompt: str
    options: list[str]


class QuestionsResponse(BaseModel):
    question_set_id: UUID
    questions: list[Question]


class AnalyzeRequest(DesignInput):
    question_set_id: UUID
    answers: Annotated[list[Answer], Field(min_length=1, max_length=5)]


class LifestyleSuggestion(DesignInput):
    lifestyle_type: Annotated[str, Field(min_length=1, max_length=100)]
    weights: Weights
    rationale: Annotated[str, Field(min_length=1, max_length=1000)]


class AnalyzeResponse(LifestyleSuggestion):
    profile_id: UUID
    missing_categories: list[str]


class AnalyzeConditions(VersionedInput):
    mode: Literal["conditions"]
    question_set_id: UUID
    message: Annotated[str, Field(min_length=1, max_length=1000)]


class ExtractedConditions(BaseModel):
    region_names: list[str]
    deposit_won: int | None
    monthly_rent_won: int | None
    commute_limit_min: int | None
    housing_types: list[HousingType]
    missing_fields: list[str]


class ConditionsResponse(BaseModel):
    version: int
    extracted_conditions: ExtractedConditions


class UpdateWeights(VersionedInput):
    revision_id: UUID
    weights: Weights
    lifestyle_profile_id: UUID | None = None


class WeightsResponse(BaseModel):
    weights: Weights
    version: int
    weight_id: UUID

class DraftQuestionsRequest(VersionedInput):
    """설계 확정 전 생활 유형 질문 요청."""

    mode: Literal["draft_preferences"]

    answers: Annotated[
        list[Answer],
        Field(max_length=5),
    ] = Field(default_factory=list)

    max_questions: Annotated[
        int,
        Field(strict=True, ge=1, le=5),
    ] = 5


class DraftQuestionsResponse(QuestionsResponse):
    """현재 설계 버전에 연결된 질문 세트."""

    version: int


class DraftAnalyzeRequest(VersionedInput):
    """설계 확정 전 생활 유형 분석 요청."""

    mode: Literal["draft_preferences"]

    question_set_id: UUID

    answers: Annotated[
        list[Answer],
        Field(min_length=1, max_length=5),
    ]


class DraftAnalyzeResponse(LifestyleSuggestion):
    """확정되지 않은 생활 유형 및 가중치 제안."""

    version: int

    missing_categories: list[str]

    requires_confirmation: Literal[True] = True

class ChatLifestyleAnalyzeRequest(VersionedInput):
    """추천 챗봇 대화 기반 생활 유형 분석."""

    mode: Literal["chat_preferences"]
    chat_id: UUID
    priority: LifestylePriority
    confirmed_lifestyle_type: LifestyleType | None = None


LifestyleAnalysisStatus = Literal[
    "OK",
    "PARTIAL",
    "NO_DATA",
    "NEEDS_INPUT",
]


class ChatLifestyleAnalyzeResponse(BaseModel):
    """사용자 확인 전 생활 유형 및 가중치 제안."""

    version: int
    classification_status: LifestyleAnalysisStatus
    classification: LifestyleClassificationResult | None
    weight_status: LifestyleAnalysisStatus | None
    weight_suggestion: LifestyleWeightResult | None
    suggested_weights: Weights | None
    requires_confirmation: Literal[True] = True


class LatestWeightsData(WeightsResponse):
    """회원이 이전에 확정한 추천 가중치."""

    design_id: UUID
    revision_id: UUID
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def normalize_timestamp(
        cls,
        value: datetime,
    ) -> datetime:

        return as_utc(value)


class LatestWeightsResponse(BaseModel):

    status: Literal[
        "AVAILABLE",
        "NO_HISTORY",
        "LEGACY_UNKNOWN",
    ]

    latest: LatestWeightsData | None