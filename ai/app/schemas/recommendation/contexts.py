"""사용자 수집/확인 Context. 저장 소유자는 Backend; 모델은 조회 projection만 사용."""
from typing import Self
from pydantic import StrictBool, model_validator
from app.core.enums import LifestyleType, MarketComparisonStatus
from app.core.types import AreaSquareMeters, Count, Latitude, Longitude, Minutes, PositiveMinutes, Won
from app.schemas.common import BaseSchema
from app.schemas.message import Message
from app.schemas.weights import FIXED_RANK_WEIGHTS, Upper
from .results import BudgetResult, MarketResult, IndependencePlan, RecommendationResult
from .shared import (
    FacilityWeights, GroupWeights, InferenceMethod, PriorityOrder, Text,
    check_area, check_commute, check_evidence,
)


class FinanceContext(BaseSchema):
    monthly_income_won: Won
    monthly_support_won: Won | None
    monthly_available_income_won: Won | None
    monthly_living_cost_won: Won | None
    monthly_target_savings_won: Won | None
    available_assets_won: Won | None
    one_time_support_won: Won | None
    total_available_assets_won: Won | None
    initial_cost_won: Won | None
    emergency_reserve_won: Won | None

    @model_validator(mode="after")
    def validate_backend_totals(self) -> Self:
        # Backend에서 확정한 합계만 검사하며 null 지원을 0으로 대체하거나 합산하지 않음.
        if self.monthly_support_won is not None and self.monthly_available_income_won is not None:
            if self.monthly_available_income_won != self.monthly_income_won + self.monthly_support_won:
                raise ValueError("Monthly available income does not match confirmed components")
        if (self.available_assets_won is not None and self.one_time_support_won is not None
                and self.total_available_assets_won is not None):
            if self.total_available_assets_won != self.available_assets_won + self.one_time_support_won:
                raise ValueError("Total available assets does not match confirmed components")
        return self


class FinanceProjection(BaseSchema):
    """Model-facing aggregates only; full FinanceContext is Backend-owned."""
    monthly_available_income_won: Won | None
    monthly_living_cost_won: Won | None
    monthly_target_savings_won: Won | None
    total_available_assets_won: Won | None
    initial_cost_won: Won | None
    emergency_reserve_won: Won | None

    @classmethod
    def from_context(cls, finance: FinanceContext) -> Self:
        return cls(**{name: getattr(finance, name) for name in cls.model_fields})


class HousingContext(BaseSchema):
    housing_types: list[Text]
    desired_rent_won: Won | None
    max_deposit_won: Won | None
    min_area_sqm: AreaSquareMeters | None
    max_area_sqm: AreaSquareMeters | None
    housing_confirmed: StrictBool

    @model_validator(mode="after")
    def validate_housing(self) -> Self:
        check_area(self.min_area_sqm, self.max_area_sqm)
        if len(self.housing_types) != len(set(self.housing_types)):
            raise ValueError("Housing types must be unique")
        if self.housing_confirmed and (
            not self.housing_types or self.desired_rent_won is None or self.max_deposit_won is None
        ):
            raise ValueError("Confirmed housing requires types and both rent/deposit limits")
        return self


class CommuteContext(BaseSchema):
    destination_name: Text
    destination_latitude: Latitude | None
    destination_longitude: Longitude | None
    desired_commute_minutes: Minutes | None
    max_commute_minutes: PositiveMinutes
    commute_confirmed: StrictBool

    @model_validator(mode="after")
    def validate_commute(self) -> Self:
        check_commute(self.desired_commute_minutes, self.max_commute_minutes)
        if (self.destination_latitude is None) != (self.destination_longitude is None):
            raise ValueError("Destination latitude and longitude must be supplied together")
        if self.commute_confirmed and self.destination_latitude is None:
            raise ValueError("Confirmed commute requires coordinates")
        return self


class PriorityContext(BaseSchema):
    priority_order: PriorityOrder
    priority_confirmed: StrictBool


class LifestyleContext(BaseSchema):
    messages: list[Message]
    lifestyle_keywords: list[Text]
    evidence_message_ids: list[Text]
    inferred_lifestyle_type: LifestyleType | None
    final_lifestyle_type: LifestyleType | None
    rationale: Text | None
    description: Text | None
    user_overridden: StrictBool
    lifestyle_confirmed: StrictBool
    inference_method: InferenceMethod | None
    model_id: Text | None
    model_version: Text | None
    prompt_version: Text | None

    @model_validator(mode="after")
    def validate_lifestyle(self) -> Self:
        check_evidence(self.messages, self.evidence_message_ids)
        if self.lifestyle_confirmed and self.final_lifestyle_type is None:
            raise ValueError("Confirmed lifestyle requires a final type")
        changed = (self.inferred_lifestyle_type is not None and self.final_lifestyle_type is not None
                   and self.inferred_lifestyle_type != self.final_lifestyle_type)
        if self.user_overridden != changed:
            raise ValueError("Override flag must match inferred and final types")
        if self.inferred_lifestyle_type is not None:
            if not all((self.inference_method, self.model_id, self.model_version)):
                raise ValueError("Inference result requires method and model metadata")
        if self.inference_method == InferenceMethod.PROMPT_BASED and self.prompt_version is None:
            raise ValueError("Prompt-based inference requires prompt version")
        return self


class AnalysisContext(BaseSchema):
    budget_result: BudgetResult | None
    market_result: MarketResult | None
    independence_plan: IndependencePlan | None
    budget_status: MarketComparisonStatus | None
    economy_first_requested: StrictBool
    low_cost_search_requested: StrictBool
    budget_risk_acknowledged: StrictBool
    upper_weights: Upper | None
    infra_group_weights: GroupWeights | None
    facility_weights: FacilityWeights | None
    recommendation_result: RecommendationResult | None

    @model_validator(mode="after")
    def validate_market_status(self) -> Self:
        if self.market_result is None:
            if self.budget_status is not None:
                raise ValueError("Market status requires a market result")
        elif self.budget_status != self.market_result.budget_status:
            raise ValueError("Market result and analysis status must match")
        return self


class UserContext(BaseSchema):
    finance: FinanceContext | None = None
    housing: HousingContext | None = None
    commute: CommuteContext | None = None
    priority: PriorityContext | None = None
    lifestyle: LifestyleContext | None = None
    analysis: AnalysisContext | None = None
    context_version: Count
    revision_id: Text | None = None

    @model_validator(mode="after")
    def validate_confirmed_priority_weights(self) -> Self:
        if (self.priority is not None and self.priority.priority_confirmed
                and self.analysis is not None and self.analysis.upper_weights is not None):
            expected = dict(zip(self.priority.priority_order, FIXED_RANK_WEIGHTS))
            if self.analysis.upper_weights.model_dump() != expected:
                raise ValueError("Upper weights must match confirmed priority order")
        return self



class UserContextProjection(UserContext):
    """Model-facing snapshot: never serializes raw financial components."""
    finance: FinanceProjection | None = None

    @classmethod
    def from_context(cls, context: UserContext) -> Self:
        data = context.model_dump(exclude={"finance"})
        data["finance"] = (FinanceProjection.from_context(context.finance)
                           if context.finance is not None else None)
        return cls.model_validate(data)
