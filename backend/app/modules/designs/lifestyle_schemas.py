from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from .schemas import DesignInput, HousingType, VersionedInput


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
