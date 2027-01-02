"""18개 Tool 내부 입출력 계약. Tool 실행/외부 API 노출 없음."""
from enum import StrEnum
from typing import Annotated, Self
from pydantic import Field, StrictBool, model_validator
from app.core.enums import LifestyleType
from app.core.types import AreaSquareMeters, Count, Minutes, PositiveMinutes, Won
from app.schemas.common import BaseSchema
from app.schemas.finance import FinanceSnapshot
from app.schemas.message import Message
from app.schemas.weights import Upper
from .contexts import CommuteContext, FinanceContext, FinanceProjection, HousingContext
from .results import (
    BudgetResult, MarketResult, IndependencePlan, RegionScore, RankedRegion,
    HousingScoreResult, CommuteScoreResult, FacilityScoreResult, RecommendationResult,
)
from .shared import (
    BudgetAction, Evidence, FacilityWeights, GroupWeights, InferenceMethod, IsoDate,
    JsonObject, PositiveInt, PriorityOrder, RegionId, Text, check_area,
    check_commute, check_evidence,
)
from .spatial import (
    CommuteMetrics, NonemptyPoints, SelectCandidateRegionsInput,
    SelectCandidateRegionsOutput, GenerateRepresentativePointsInput,
    GenerateRepresentativePointsOutput, CalculateCommuteMetricsInput,
)


class TargetSchema(StrEnum):
    FINANCE = "FINANCE"
    HOUSING = "HOUSING"
    COMMUTE = "COMMUTE"
    PRIORITY = "PRIORITY"
    LIFESTYLE = "LIFESTYLE"


class ExtractionState(StrEnum):
    EXTRACTED = "EXTRACTED"
    AMBIGUOUS = "AMBIGUOUS"
    CONFLICT = "CONFLICT"
    NOT_MENTIONED = "NOT_MENTIONED"


class ExtractParametersInput(BaseSchema):
    messages: list[Message]
    target_schema: TargetSchema
    known_values: JsonObject
    field_states: JsonObject
    required_fields: list[Text]
    current_question_key: Text | None


class ExtractParametersOutput(BaseSchema):
    extracted_values: JsonObject
    extraction_states: dict[Text, ExtractionState]
    evidence_message_ids: list[Text]
    missing_fields: list[Text]
    updated_fields: list[Text]
    needs_clarification: StrictBool
    clarification_question: Text | None

    @model_validator(mode="after")
    def validate_clarification(self) -> Self:
        if self.needs_clarification and self.clarification_question is None:
            raise ValueError("Clarification requires a question")
        return self


class GetUserProfileInput(BaseSchema):
    requested_fields: list[Text]
    purpose: Text
    profile_snapshot: JsonObject


class GetUserProfileOutput(BaseSchema):
    profile: JsonObject
    missing_fields: list[Text]
    snapshot_version: Count


class CalculateHousingBudgetInput(BaseSchema):
    monthly_available_income_won: Won | None
    monthly_living_cost_won: Won | None
    monthly_target_savings_won: Won | None
    total_available_assets_won: Won | None
    initial_cost_won: Won | None
    emergency_reserve_won: Won | None
    desired_rent_won: Won | None
    max_deposit_won: Won | None

    @classmethod
    def from_contexts(cls, finance: FinanceContext | FinanceProjection, housing: HousingContext | None = None) -> Self:
        """합산값만 투영한다. 합산/상한 산출은 하지 않는다."""
        return cls(
            monthly_available_income_won=finance.monthly_available_income_won,
            monthly_living_cost_won=finance.monthly_living_cost_won,
            monthly_target_savings_won=finance.monthly_target_savings_won,
            total_available_assets_won=finance.total_available_assets_won,
            initial_cost_won=finance.initial_cost_won,
            emergency_reserve_won=finance.emergency_reserve_won,
            desired_rent_won=housing.desired_rent_won if housing is not None else None,
            max_deposit_won=housing.max_deposit_won if housing is not None else None,
        )

    @classmethod
    def from_legacy(cls, finance: FinanceSnapshot, *, initial_cost_won: Won | None = None,
                    emergency_reserve_won: Won | None = None) -> Self:
        """명시적 adapter. 기존 합산값 유지, 없는 항목은 null."""
        return cls(
            monthly_available_income_won=finance.monthly_available_income,
            monthly_living_cost_won=finance.monthly_living_cost,
            monthly_target_savings_won=finance.monthly_target_savings,
            total_available_assets_won=finance.available_assets,
            initial_cost_won=initial_cost_won,
            emergency_reserve_won=emergency_reserve_won,
            desired_rent_won=finance.desired_monthly_rent,
            max_deposit_won=finance.desired_deposit,
        )


class CompareBudgetToMarketInput(BaseSchema):
    calculated_rent_limit_won: Won | None
    housing_types: Annotated[list[Text], Field(min_length=1)]
    max_deposit_won: Won | None = None
    min_area_sqm: AreaSquareMeters | None
    max_area_sqm: AreaSquareMeters | None
    eligible_region_ids: list[RegionId] | None = None
    commute_evaluation_status: Text
    commute_result_ref: Text | None
    as_of_date: IsoDate
    data_version: Text

    @model_validator(mode="after")
    def validate_area(self) -> Self:
        check_area(self.min_area_sqm, self.max_area_sqm)
        return self


class SuggestBudgetConditionsInput(BaseSchema):
    budget_result: BudgetResult
    market_result: MarketResult | None
    housing_context: HousingContext
    commute_context: CommuteContext
    previous_actions: list[Text] = Field(default_factory=list)


class SuggestBudgetConditionsOutput(BaseSchema):
    message: Text
    actions: list[BudgetAction]
    requires_confirmation: StrictBool


class PlanIndependenceInput(BaseSchema):
    desired_deposit_won: Won
    initial_cost_won: Won | None
    emergency_reserve_won: Won | None
    total_available_assets_won: Won | None
    monthly_preparation_savings_won: Won | None
    budget_result: BudgetResult


class ClassifyLifestyleTypeInput(BaseSchema):
    messages: list[Message]
    lifestyle_keywords: list[Text]
    evidence_message_ids: list[Text]

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        check_evidence(self.messages, self.evidence_message_ids)
        return self


class ClassifyLifestyleTypeOutput(BaseSchema):
    # 저장 및 preset의 기존 승인 코드(growth, health 등) 유지.
    inferred_lifestyle_type: LifestyleType
    rationale: Text
    description: Text
    evidence_message_ids: Annotated[list[Text], Field(min_length=1)]
    inference_method: InferenceMethod
    model_id: Text
    model_version: Text
    prompt_version: Text | None

    @model_validator(mode="after")
    def validate_metadata(self) -> Self:
        if len(set(self.evidence_message_ids)) != len(self.evidence_message_ids):
            raise ValueError("Evidence ids must be unique")
        if self.inference_method == InferenceMethod.PROMPT_BASED and self.prompt_version is None:
            raise ValueError("Prompt-based inference requires prompt_version")
        return self

    def check_against(self, request: ClassifyLifestyleTypeInput) -> None:
        """추론 응답과 요청 간 참조 검사; 실제 이유의 의미 검증은 별도."""
        check_evidence(request.messages, self.evidence_message_ids)


class SuggestWeightsInput(BaseSchema):
    priority_order: PriorityOrder
    final_lifestyle_type: LifestyleType
    priority_confirmed: StrictBool
    lifestyle_confirmed: StrictBool
    weight_rule_version: Text
    preset_version: Text
    facility_catalog_version: Text


class SuggestWeightsOutput(BaseSchema):
    upper_weights: Upper
    infra_group_weights: GroupWeights
    facility_weights: FacilityWeights | None
    weight_rule_version: Text
    preset_version: Text
    facility_catalog_version: Text


class ValidateWeightsInput(BaseSchema):
    upper_weights: Upper
    infra_group_weights: GroupWeights
    facility_weights: FacilityWeights | None
    active_facility_codes: list[Text]
    confirmation_status: JsonObject


class ValidateWeightsOutput(BaseSchema):
    is_valid: StrictBool
    recommendation_ready: StrictBool
    validation_errors: list[Text]
    weight_version: Text | None = None

    @model_validator(mode="after")
    def validate_readiness(self) -> Self:
        if self.recommendation_ready and (
            not self.is_valid or self.validation_errors or self.weight_version is None
        ):
            raise ValueError("Ready requires valid weights, no errors and version")
        return self


class CalculateBudgetFitInput(BaseSchema):
    region_id: RegionId
    housing_types: Annotated[list[Text], Field(min_length=1)]
    desired_rent_won: Won
    max_deposit_won: Won
    min_area_sqm: AreaSquareMeters | None
    max_area_sqm: AreaSquareMeters | None
    as_of_date: IsoDate
    housing_score_config: JsonObject
    data_version: Text

    @model_validator(mode="after")
    def validate_area(self) -> Self:
        check_area(self.min_area_sqm, self.max_area_sqm)
        return self


class CalculateCommuteScoreInput(BaseSchema):
    region_id: RegionId
    commute_metrics: CommuteMetrics
    desired_commute_minutes: Minutes | None
    max_commute_minutes: PositiveMinutes
    commute_score_config: JsonObject

    @model_validator(mode="after")
    def validate_metrics(self) -> Self:
        check_commute(self.desired_commute_minutes, self.max_commute_minutes)
        if self.region_id != self.commute_metrics.region_id:
            raise ValueError("Commute metrics belong to a different region")
        return self


class CalculateFacilityScoreInput(BaseSchema):
    region_id: RegionId
    points: NonemptyPoints
    infra_group_weights: GroupWeights
    facility_weights: FacilityWeights | None
    active_facility_codes: list[Text]
    facility_score_config: JsonObject
    facility_data_version: Text
    facility_catalog_version: Text


class RankRegionsInput(BaseSchema):
    region_scores: list[RegionScore]
    upper_weights: Upper
    low_cost_search_requested: StrictBool
    ranking_config: JsonObject
    limit: PositiveInt
    weight_version: Text
    formula_version: Text


class ExplainRecommendationInput(BaseSchema):
    ranked_item: RankedRegion
    priority_order: PriorityOrder
    final_lifestyle_type: LifestyleType
    evidence_ids: list[Text]
    conditions: JsonObject


class RecommendationReason(BaseSchema):
    category: Text
    description: Text
    evidence_ids: list[Text]


class ExplainRecommendationOutput(BaseSchema):
    region_id: RegionId
    summary: Text
    reasons: list[RecommendationReason]
    advantages: list[Text]
    trade_offs: list[Text]
    limitations: list[Text]

    def check_against(self, request: ExplainRecommendationInput) -> None:
        if self.region_id != request.ranked_item.region_id:
            raise ValueError("Explanation is for a different region")
        if any(not set(reason.evidence_ids).issubset(request.evidence_ids) for reason in self.reasons):
            raise ValueError("Explanation includes unprovided evidence")


class ReportContent(BaseSchema):
    user_summary: JsonObject
    financial_analysis: JsonObject
    market_comparison: JsonObject | None
    independence_plan: JsonObject | None
    lifestyle_analysis: JsonObject
    priority_analysis: JsonObject
    recommended_regions: list[JsonObject]
    region_comparison: JsonObject
    overall_recommendation: Text
    limitations: list[Text]
    data_sources: list[JsonObject]


class GenerateReportInput(BaseSchema):
    revision_id: Text
    job_id: Text
    report_snapshot: JsonObject
    region_explanations: list[ExplainRecommendationOutput]
    evidence: list[Evidence]


class GenerateReportOutput(BaseSchema):
    report_content: ReportContent
    data_versions: JsonObject
    renderable: StrictBool


# 계약 참조: 기존 REST 경로 또는 런타임 tool registry가 아니다.
# R2-T03은 내부 검증 DTO로 보존하며 독립 Tool 등록은 별도 승인.
TOOL_CONTRACTS: dict[str, tuple[type[BaseSchema], type[BaseSchema]]] = {
    "C01": (GetUserProfileInput, GetUserProfileOutput),
    "C02": (ExtractParametersInput, ExtractParametersOutput),
    "R1-T01": (CalculateHousingBudgetInput, BudgetResult),
    "R1-T02": (CompareBudgetToMarketInput, MarketResult),
    "R1-T03": (SuggestBudgetConditionsInput, SuggestBudgetConditionsOutput),
    "R1-T04": (PlanIndependenceInput, IndependencePlan),
    "S-T01": (SelectCandidateRegionsInput, SelectCandidateRegionsOutput),
    "S-T02": (GenerateRepresentativePointsInput, GenerateRepresentativePointsOutput),
    "S-T03": (CalculateCommuteMetricsInput, CommuteMetrics),
    "R2-T01": (ClassifyLifestyleTypeInput, ClassifyLifestyleTypeOutput),
    "R2-T02": (SuggestWeightsInput, SuggestWeightsOutput),
    "R2-T03": (ValidateWeightsInput, ValidateWeightsOutput),
    "R3-T01": (CalculateBudgetFitInput, HousingScoreResult),
    "R3-T02": (CalculateCommuteScoreInput, CommuteScoreResult),
    "R3-T03": (CalculateFacilityScoreInput, FacilityScoreResult),
    "R3-T04": (RankRegionsInput, RecommendationResult),
    "R4-T01": (ExplainRecommendationInput, ExplainRecommendationOutput),
    "R4-T02": (GenerateReportInput, GenerateReportOutput),
}
