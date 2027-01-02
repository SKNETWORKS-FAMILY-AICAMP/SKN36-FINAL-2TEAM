"""17개 서비스 Tool 내부 입출력 계약. Tool 실행/외부 API 노출 없음."""
from collections import Counter
from enum import StrEnum
from math import isclose
from typing import Annotated, Self
from pydantic import Field, StrictBool, model_validator
from app.core.enums import AmenityGroup, LifestyleType
from app.core.types import AdminDongId, AreaSquareMeters, Count, PositiveMinutes, Weight, Won
from app.schemas.catalog import AmenityGroupCatalog
from app.schemas.common import BaseSchema
from app.schemas.finance import FinanceSnapshot
from app.schemas.message import Message
from app.schemas.weights import FIXED_RANK_WEIGHTS, WEIGHT_SUM_TOLERANCE, Upper, WeightPresets
from .contexts import (CommuteContext, FinanceContext, FinanceProjection, HousingContext,
                       LifestyleContext, PriorityContext)
from .results import (
    BudgetResult, MarketResult, IndependencePlan, RegionScore, RankedRegion,
    HousingScoreResult, CommuteScoreResult, FacilityScoreResult, RecommendationResult,
)
from .shared import (
    BudgetAction, Evidence, FacilityWeights, GroupWeights, InferenceMethod, IsoDate,
    CommuteConditionStatus, DataStatus, JsonObject, NonnegativeNumber, PositiveInt, PriorityOrder, RegionId, ScopeStatus, Text, check_area,
    check_evidence,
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

    def check_result(self, result: BudgetResult) -> None:
        """Unknown source data must not be interpreted as zero or known feasibility."""
        monthly = (self.monthly_available_income_won, self.monthly_living_cost_won,
                   self.monthly_target_savings_won)
        initial = (self.total_available_assets_won, self.initial_cost_won,
                   self.emergency_reserve_won)
        if None in monthly and any(value is not None for value in (
            result.raw_monthly_surplus_won, result.calculated_rent_limit_won,
            result.has_available_rent_budget,
        )):
            raise ValueError("Unknown monthly inputs require null monthly budget")
        if (None in monthly or self.desired_rent_won is None) and any(
            value is not None for value in (result.rent_shortfall_won,
                result.remaining_cashflow_won, result.is_monthly_budget_feasible)
        ):
            raise ValueError("Unknown monthly inputs or desired rent require null monthly judgement")
        if None in initial and result.calculated_deposit_limit_won is not None:
            raise ValueError("Unknown initial inputs require null deposit limit")
        if (None in initial or self.max_deposit_won is None) and any(
            value is not None for value in (result.deposit_shortfall_won, result.is_initial_budget_feasible)
        ):
            raise ValueError("Unknown initial inputs or desired deposit require null initial judgement")


class CompareBudgetToMarketInput(BaseSchema):
    calculated_rent_limit_won: Won | None
    housing_types: Annotated[list[Text], Field(min_length=1)]
    max_deposit_won: Won | None = None
    min_area_sqm: AreaSquareMeters | None
    max_area_sqm: AreaSquareMeters | None
    eligible_region_ids: list[AdminDongId] | None = None
    commute_evaluation_status: ScopeStatus
    commute_result_ref: Text | None
    as_of_date: IsoDate
    data_version: Text

    @model_validator(mode="after")
    def validate_area(self) -> Self:
        check_area(self.min_area_sqm, self.max_area_sqm)
        if len(set(self.housing_types)) != len(self.housing_types):
            raise ValueError("Housing types must be unique")
        if self.eligible_region_ids is not None and len(set(self.eligible_region_ids)) != len(self.eligible_region_ids):
            raise ValueError("Eligible regions must be unique")
        if self.commute_evaluation_status == ScopeStatus.UNKNOWN:
            if self.eligible_region_ids is not None:
                raise ValueError("Unknown commute scope requires a null eligible region list")
        elif self.eligible_region_ids is None:
            raise ValueError("Evaluated commute scope requires an explicit eligible region list")
        return self

    @classmethod
    def from_contexts(
        cls, *, housing: HousingContext, budget: BudgetResult,
        eligible_region_ids: list[AdminDongId] | None,
        commute_evaluation_status: ScopeStatus, commute_result_ref: Text | None,
        as_of_date: IsoDate, data_version: Text,
    ) -> Self:
        """Only housing/deposit/area determine the trade cohort; rent limit compares to Q2."""
        return cls(
            calculated_rent_limit_won=budget.calculated_rent_limit_won,
            housing_types=housing.housing_types, max_deposit_won=housing.max_deposit_won,
            min_area_sqm=housing.min_area_sqm, max_area_sqm=housing.max_area_sqm,
            eligible_region_ids=eligible_region_ids, commute_evaluation_status=commute_evaluation_status,
            commute_result_ref=commute_result_ref, as_of_date=as_of_date, data_version=data_version,
        )

    def check_against_spatial(
        self, *, candidates: SelectCandidateRegionsOutput, metrics: list[CommuteMetrics],
        commute: CommuteContext, min_coverage: Weight,
    ) -> None:
        """Check supplied eligible region evidence, not select regions or run routing.

        Threshold is injected by the engine; no development-only threshold is fixed here.
        The user-supplied maximum commute time is the sole time limit.
        Use the shared region average; equality is eligible. The engine owns completeness/version/cache checks.
        """
        if not 0 <= min_coverage <= 1:
            raise ValueError("Minimum coverage must be between zero and one")
        by_region = {item.region_id: item for item in metrics}
        if len(by_region) != len(metrics):
            raise ValueError("Commute metrics must be unique by region")
        if not set(by_region).issubset(candidates.candidate_region_ids):
            raise ValueError("Commute metrics must belong to candidate regions")
        if self.commute_evaluation_status == ScopeStatus.COMPLETE and (
            candidates.scope_status != ScopeStatus.COMPLETE
            or set(by_region) != set(candidates.candidate_region_ids)
            or any(m.commute_data_status == DataStatus.UNKNOWN
                   or m.coverage_ratio < min_coverage for m in metrics)
        ):
            raise ValueError("Complete commute scope requires evaluable metrics for all candidates")
        if self.commute_evaluation_status == ScopeStatus.COMPLETE:
            within = {m.region_id for m in metrics
                      if m.average_minutes is not None and m.average_minutes <= commute.max_commute_minutes}
            if set(self.eligible_region_ids or []) != within:
                raise ValueError("Complete commute scope must retain all within-limit regions")
        for region_id in self.eligible_region_ids or []:
            metric = by_region.get(region_id)
            if (metric is None or metric.commute_data_status == DataStatus.UNKNOWN
                    or metric.average_minutes is None or metric.coverage_ratio < min_coverage
                    or metric.average_minutes > commute.max_commute_minutes):
                raise ValueError("Eligible region requires verified within-limit commute")

    def check_result(self, result: MarketResult) -> None:
        """Verify the result references the supplied scope and comparison limit."""
        if self.eligible_region_ids is None:
            if result.sample_count or result.eligible_region_count or result.budget_status is not None:
                raise ValueError("Unknown commute scope cannot yield eligible market samples")
        elif result.eligible_region_count != len(self.eligible_region_ids):
            raise ValueError("Market eligible region count must match the request")
        if self.commute_evaluation_status != ScopeStatus.COMPLETE and result.market_scope_status == ScopeStatus.COMPLETE:
            raise ValueError("Incomplete commute scope cannot yield complete market scope")
        if result.period_end > self.as_of_date:
            raise ValueError("Market period cannot end after its as-of date")
        if self.calculated_rent_limit_won is None and (
            result.market_budget_gap_won is not None or result.budget_status is not None
        ):
            raise ValueError("Unknown rent limit requires null gap and verdict")
        if result.market_budget_gap_won is not None:
            if self.calculated_rent_limit_won is None or result.monthly_rent_q2_won is None:
                raise ValueError("Market gap requires a known rent limit and median")
            if not isclose(result.market_budget_gap_won,
                           self.calculated_rent_limit_won - result.monthly_rent_q2_won,
                           rel_tol=0, abs_tol=1e-6):
                raise ValueError("Market gap must match the rent limit minus median")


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

    @model_validator(mode="after")
    def validate_actions(self) -> Self:
        if len({action.key for action in self.actions}) != len(self.actions):
            raise ValueError("Budget actions must be unique")
        if self.actions and not self.requires_confirmation:
            raise ValueError("Budget actions require user confirmation")
        return self


class PlanIndependenceInput(BaseSchema):
    desired_deposit_won: Won
    initial_cost_won: Won | None
    emergency_reserve_won: Won | None
    total_available_assets_won: Won | None
    monthly_preparation_savings_won: Won | None
    budget_result: BudgetResult

    @classmethod
    def from_contexts(
        cls, *, finance: FinanceProjection, housing: HousingContext,
        budget: BudgetResult, monthly_preparation_savings_won: Won | None,
    ) -> Self:
        """Preparation savings are separate from post-move target savings."""
        return cls(
            desired_deposit_won=housing.max_deposit_won,
            initial_cost_won=finance.initial_cost_won,
            emergency_reserve_won=finance.emergency_reserve_won,
            total_available_assets_won=finance.total_available_assets_won,
            monthly_preparation_savings_won=monthly_preparation_savings_won,
            budget_result=budget,
        )

    def check_result(self, result: IndependencePlan) -> None:
        if self.initial_cost_won is None and result.required_initial_funding_won is not None:
            raise ValueError("Unknown initial cost requires null initial funding")
        if (self.initial_cost_won is None or self.emergency_reserve_won is None
        ) and result.total_funding_with_reserve_won is not None:
            raise ValueError("Unknown costs or reserve require null total funding")
        if (self.initial_cost_won is None or self.emergency_reserve_won is None
                or self.total_available_assets_won is None) and result.initial_funding_shortfall_won is not None:
            raise ValueError("Unknown funding inputs require null shortfall")
        if result.initial_funding_shortfall_won:
            if (not self.monthly_preparation_savings_won
                    and result.preparation_months is not None):
                raise ValueError("No known positive preparation savings requires null preparation months")
            if self.monthly_preparation_savings_won and result.preparation_months is None:
                raise ValueError("Known positive shortfall and preparation savings require a duration")
        if result.is_monthly_budget_feasible != self.budget_result.is_monthly_budget_feasible:
            raise ValueError("Plan monthly feasibility must match the supplied budget result")


class ClassifyLifestyleTypeInput(BaseSchema):
    messages: list[Message]
    lifestyle_keywords: list[Text]
    evidence_message_ids: list[Text]

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        check_evidence(self.messages, self.evidence_message_ids)
        if any(not keyword.strip() for keyword in self.lifestyle_keywords):
            raise ValueError("Lifestyle keywords must not be blank")
        return self

    @classmethod
    def from_context(cls, lifestyle: LifestyleContext) -> Self:
        return cls(messages=lifestyle.messages, lifestyle_keywords=lifestyle.lifestyle_keywords,
                   evidence_message_ids=lifestyle.evidence_message_ids)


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
        if any(not value.strip() for value in (self.rationale, self.description,
                                               self.model_id, self.model_version)):
            raise ValueError("Inference text and model metadata must not be blank")
        if self.prompt_version is not None and not self.prompt_version.strip():
            raise ValueError("Prompt version must not be blank")
        if len(set(self.evidence_message_ids)) != len(self.evidence_message_ids):
            raise ValueError("Evidence ids must be unique")
        if self.inference_method == InferenceMethod.PROMPT_BASED and self.prompt_version is None:
            raise ValueError("Prompt-based inference requires prompt_version")
        return self

    def check_against(self, request: ClassifyLifestyleTypeInput) -> None:
        """추론 응답과 요청 간 참조 검사; 실제 이유의 의미 검증은 별도."""
        check_evidence(request.messages, self.evidence_message_ids)
        if any(not message.text.strip() for message in request.messages
               if message.id in self.evidence_message_ids):
            raise ValueError("Inference evidence must contain actual user text")


class SuggestWeightsInput(BaseSchema):
    priority_order: PriorityOrder
    final_lifestyle_type: LifestyleType
    priority_confirmed: StrictBool
    lifestyle_confirmed: StrictBool
    weight_rule_version: Text
    preset_version: Text
    facility_catalog_version: Text


    @classmethod
    def from_contexts(
        cls, *, priority: PriorityContext, lifestyle: LifestyleContext,
        presets: WeightPresets, catalog: AmenityGroupCatalog,
    ) -> Self:
        if lifestyle.final_lifestyle_type is None:
            raise ValueError("Weight application requires a selected lifestyle type")
        return cls(priority_order=priority.priority_order,
                   final_lifestyle_type=lifestyle.final_lifestyle_type,
                   priority_confirmed=priority.priority_confirmed,
                   lifestyle_confirmed=lifestyle.lifestyle_confirmed,
                   weight_rule_version=presets.weight_rule_version,
                   preset_version=presets.preset_version,
                   facility_catalog_version=catalog.catalog_version)


class ValidateWeightsInput(BaseSchema):
    """Legacy internal DTO retained for imports; not a service Tool."""
    upper_weights: Upper
    infra_group_weights: GroupWeights
    facility_weights: FacilityWeights | None
    active_facility_codes: list[Text]
    confirmation_status: JsonObject


class ValidateWeightsOutput(BaseSchema):
    """Internal validation outcome reused in R2-T02 data."""
    is_valid: StrictBool
    recommendation_ready: StrictBool
    validation_errors: list[Text]
    weight_version: Text | None = None

    @model_validator(mode="after")
    def validate_readiness(self) -> Self:
        if len(set(self.validation_errors)) != len(self.validation_errors):
            raise ValueError("Validation errors must be unique")
        if any(not error.strip() for error in self.validation_errors):
            raise ValueError("Validation errors must not be blank")
        if self.recommendation_ready:
            if not self.is_valid or self.validation_errors or not (
                self.weight_version and self.weight_version.strip()
            ):
                raise ValueError("Ready requires valid weights, no errors and version")
        elif not self.validation_errors or self.weight_version is not None:
            raise ValueError("Blocked weights require errors and no committed version")
        return self


class SuggestWeightsOutput(ValidateWeightsOutput):
    upper_weights: Upper | None = None
    infra_group_weights: GroupWeights | None = None
    facility_weights: FacilityWeights | None
    weight_rule_version: Text
    preset_version: Text
    facility_catalog_version: Text

    @model_validator(mode="after")
    def validate_weight_payload(self) -> Self:
        if self.recommendation_ready:
            if self.upper_weights is None or self.infra_group_weights is None:
                raise ValueError("Ready requires upper and infrastructure weights")
        elif any(value is not None for value in (
            self.upper_weights, self.infra_group_weights, self.facility_weights
        )):
            raise ValueError("Blocked output cannot expose committed weights")
        return self

    def check_against(
        self, request: SuggestWeightsInput, *, presets: WeightPresets,
        catalog: AmenityGroupCatalog, snapshot_confirmed: StrictBool,
        expected_weight_version: Text | None = None,
    ) -> None:
        """Verify a claimed successful result against server-approved inputs.

        No weight calculation, version generation or state update takes place here.
        The runtime must reject or return a blocked result when this check fails.
        """
        if not self.recommendation_ready:
            return
        if snapshot_confirmed is not True or not (request.priority_confirmed and request.lifestyle_confirmed):
            raise ValueError("Ready weights require confirmed snapshot, priority and lifestyle")
        approved_versions = (presets.weight_rule_version, presets.preset_version, catalog.catalog_version)
        if (request.weight_rule_version, request.preset_version, request.facility_catalog_version) != approved_versions:
            raise ValueError("Requested versions must match approved server versions")
        if (self.weight_rule_version, self.preset_version, self.facility_catalog_version) != approved_versions:
            raise ValueError("Returned versions must match approved server versions")
        if expected_weight_version is not None and self.weight_version != expected_weight_version:
            raise ValueError("Weight version must match the supplied snapshot version")
        expected_upper = dict(zip(request.priority_order, FIXED_RANK_WEIGHTS))
        if self.upper_weights is None or self.upper_weights.model_dump() != expected_upper:
            raise ValueError("Upper weights must follow the confirmed priority order")
        expected_groups = presets.group_presets[request.final_lifestyle_type]
        if self.infra_group_weights is None or any(
            not isclose(self.infra_group_weights[group], expected, rel_tol=0,
                        abs_tol=WEIGHT_SUM_TOLERANCE)
            for group, expected in expected_groups.items()
        ):
            raise ValueError("Group weights must match the confirmed lifestyle preset")
        if self.facility_weights is not None:
            active = set(catalog.active_facility_codes)
            if set(self.facility_weights) != active:
                raise ValueError("Facility weights must match the active facility catalog")
            counts = Counter(catalog.facility_to_group[code] for code in active)
            for code in active:
                group = catalog.facility_to_group[code]
                if not isclose(self.facility_weights[code], expected_groups[group] / counts[group],
                               rel_tol=0, abs_tol=WEIGHT_SUM_TOLERANCE):
                    raise ValueError("Facility weights must match approved equal group allocation")


class CalculateBudgetFitInput(BaseSchema):
    region_id: AdminDongId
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
        if len(set(self.housing_types)) != len(self.housing_types):
            raise ValueError("Housing types must be unique")
        return self

    @classmethod
    def from_context(cls, *, housing: HousingContext, region_id: AdminDongId,
                     as_of_date: IsoDate, housing_score_config: JsonObject, data_version: Text) -> Self:
        if not housing.housing_confirmed:
            raise ValueError("Housing score requires confirmed housing conditions")
        return cls(region_id=region_id, housing_types=housing.housing_types,
                   desired_rent_won=housing.desired_rent_won, max_deposit_won=housing.max_deposit_won,
                   min_area_sqm=housing.min_area_sqm, max_area_sqm=housing.max_area_sqm,
                   as_of_date=as_of_date, housing_score_config=housing_score_config, data_version=data_version)

    def check_result(self, result: HousingScoreResult) -> None:
        if result.region_id != self.region_id:
            raise ValueError("Housing score region must match request")


class CalculateCommuteScoreInput(BaseSchema):
    region_id: AdminDongId
    commute_metrics: CommuteMetrics
    max_commute_minutes: PositiveMinutes
    commute_score_config: JsonObject

    @model_validator(mode="after")
    def validate_metrics(self) -> Self:
        if self.region_id != self.commute_metrics.region_id:
            raise ValueError("Commute metrics belong to a different region")
        return self

    @classmethod
    def from_context(cls, *, commute: CommuteContext, metrics: CommuteMetrics,
                     commute_score_config: JsonObject) -> Self:
        if not commute.commute_confirmed:
            raise ValueError("Commute score requires confirmed commute conditions")
        return cls(region_id=metrics.region_id, commute_metrics=metrics,
                   max_commute_minutes=commute.max_commute_minutes,
                   commute_score_config=commute_score_config)

    def check_result(self, result: CommuteScoreResult, *, min_coverage: Weight) -> None:
        """Verify the sole user time limit against shared region-average route metrics.

        Equality is within the maximum; unreliable coverage remains UNKNOWN.
        """
        if not 0 <= min_coverage <= 1:
            raise ValueError("Minimum coverage must be between zero and one")
        metrics = self.commute_metrics
        if (result.average_commute_minutes != metrics.average_minutes
                or result.average_transport_cost_won != metrics.average_fare_won
                or not isclose(result.commute_coverage_ratio, metrics.coverage_ratio,
                               rel_tol=0, abs_tol=1e-6)):
            raise ValueError("Commute score must preserve shared route metrics")
        if (metrics.commute_data_status == DataStatus.UNKNOWN
                or metrics.average_minutes is None or metrics.coverage_ratio < min_coverage):
            if result.commute_condition_status != CommuteConditionStatus.UNKNOWN:
                raise ValueError("Unevaluable commute must remain UNKNOWN")
        elif metrics.average_minutes > self.max_commute_minutes:
            if result.commute_condition_status != CommuteConditionStatus.EXCEEDS:
                raise ValueError("Over-limit commute must be EXCEEDS")
        elif result.commute_condition_status == CommuteConditionStatus.EXCEEDS:
            raise ValueError("Within maximum commute cannot be EXCEEDS")
        # UNKNOWN may still occur if the scoring engine cannot compute C.


class CalculateFacilityScoreInput(BaseSchema):
    region_id: AdminDongId
    points: NonemptyPoints
    infra_group_weights: GroupWeights
    facility_weights: FacilityWeights | None
    active_facility_codes: list[Text]
    facility_score_config: JsonObject
    facility_data_version: Text
    facility_catalog_version: Text

    @model_validator(mode="after")
    def validate_facilities(self) -> Self:
        active = set(self.active_facility_codes)
        if not active or len(active) != len(self.active_facility_codes):
            raise ValueError("Active facilities must be nonempty and unique")
        if self.facility_weights is not None and active != set(self.facility_weights):
            raise ValueError("Facility weights must match active facility codes")
        return self

    def check_against_spatial(self, representative: GenerateRepresentativePointsOutput) -> None:
        if self.region_id != representative.region_id or self.points != representative.points:
            raise ValueError("Facility scoring must use the selected region's exact representative points")

    def check_catalog(self, catalog: AmenityGroupCatalog) -> None:
        if self.facility_catalog_version != catalog.catalog_version or set(
            self.active_facility_codes
        ) != set(catalog.active_facility_codes):
            raise ValueError("Facility catalog version and active codes must match")
        if self.facility_weights is not None:
            counts = Counter(catalog.facility_to_group[code] for code in self.active_facility_codes)
            for code, weight in self.facility_weights.items():
                group = catalog.facility_to_group[code]
                if not isclose(weight, self.infra_group_weights[group] / counts[group],
                               rel_tol=0, abs_tol=WEIGHT_SUM_TOLERANCE):
                    raise ValueError("Facility weights must equal approved group allocation")

    def check_result(self, result: FacilityScoreResult, *, catalog: AmenityGroupCatalog,
                     tolerance: NonnegativeNumber = 1e-6) -> None:
        """Validate provided scores without reweighting missing facility types."""
        self.check_catalog(catalog)
        if set(result.facility_scores) != set(self.active_facility_codes):
            raise ValueError("Facility result must account for every active type")
        for group in AmenityGroup:
            values = [result.facility_scores[code] for code in self.active_facility_codes
                      if catalog.facility_to_group[code] == group]
            group_score = result.infra_group_scores[group]
            if any(value is None for value in values):
                if group_score is not None:
                    raise ValueError("Missing facility type cannot be dropped from group average")
            elif group_score is None or not isclose(group_score, sum(values) / len(values),
                                                   rel_tol=0, abs_tol=tolerance):
                raise ValueError("Group score must match equal-weight active facility average")
        positive = [group for group, weight in self.infra_group_weights.items() if weight > 0]
        if any(result.infra_group_scores[group] is None for group in positive):
            if result.facility_score is not None:
                raise ValueError("Missing positive-weight group requires null facility score")
        elif result.facility_score is not None:
            expected = sum(self.infra_group_weights[group] * result.infra_group_scores[group] for group in positive)
            if not isclose(result.facility_score, expected, rel_tol=0, abs_tol=tolerance):
                raise ValueError("Facility score must match group weighted sum without double weighting")


class RankRegionsInput(BaseSchema):
    region_scores: list[RegionScore]
    upper_weights: Upper
    low_cost_search_requested: StrictBool
    ranking_config: JsonObject
    limit: PositiveInt
    weight_version: Text
    formula_version: Text

    @model_validator(mode="after")
    def validate_regions(self) -> Self:
        if len({item.region_id for item in self.region_scores}) != len(self.region_scores):
            raise ValueError("Region scores must be unique by region")
        for item in self.region_scores:
            if item.upper_weights is not None and item.upper_weights != self.upper_weights:
                raise ValueError("Region weights must match rank request")
        return self

    def check_result(self, result: RecommendationResult, *,
                     score_tolerance: NonnegativeNumber = 1e-6) -> None:
        """Verify partition, source scores and lists; no tie-breaking or score computation output."""
        source = {item.region_id: item for item in self.region_scores}
        ranked = {item.region_id: item for item in result.ranked_all}
        unscored = {item["region_id"] for item in result.unscored_regions}
        excluded = {item["region_id"] for item in result.excluded_regions}
        if set(source) != set(ranked) | unscored | excluded:
            raise ValueError("Ranking result must account for every supplied region exactly once")
        for region_id, item in source.items():
            item.check_weighted_total(self.upper_weights, tolerance=score_tolerance)
            if item.commute_condition_status == CommuteConditionStatus.EXCEEDS:
                if region_id not in excluded:
                    raise ValueError("Over-limit commute must be excluded")
            elif item.commute_condition_status == CommuteConditionStatus.UNKNOWN or any(
                value is None for value in (item.scores.housing, item.scores.commute, item.scores.life)
            ):
                if region_id not in unscored:
                    raise ValueError("Unevaluable region must be recorded as unscored")
            elif region_id not in ranked:
                raise ValueError("Evaluable region cannot be removed just for budget mismatch")
            if region_id in ranked:
                output = ranked[region_id]
                output.check_weighted_total(self.upper_weights, tolerance=score_tolerance)
                for key in RegionScore.model_fields:
                    if key in ("upper_weights", "total_score") and getattr(item, key) is None:
                        continue
                    if getattr(item, key) != getattr(output, key):
                        raise ValueError("Ranked records must preserve source score and price evidence")
        if result.default_list != result.ranked_all[:self.limit]:
            raise ValueError("Default list must be the top composite ranking")
        if result.within_budget_list != [item for item in result.ranked_all if item.within_budget is True][:self.limit]:
            raise ValueError("Budget list must be the top confirmed within-budget ranking")
        if self.low_cost_search_requested != (result.low_cost_list is not None):
            raise ValueError("Price list must reflect the user's explicit request")
        if result.low_cost_list is not None and len(result.low_cost_list) > self.limit:
            raise ValueError("Price list exceeds requested limit")
        # Price-list eligibility/sample thresholds, ties and over-budget inclusion remain engine policy.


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
# R2 검증 DTO는 R2-T02 내부 계약으로 보존하며 독립 Tool로 등록하지 않는다.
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
    "R3-T01": (CalculateBudgetFitInput, HousingScoreResult),
    "R3-T02": (CalculateCommuteScoreInput, CommuteScoreResult),
    "R3-T03": (CalculateFacilityScoreInput, FacilityScoreResult),
    "R3-T04": (RankRegionsInput, RecommendationResult),
    "R4-T01": (ExplainRecommendationInput, ExplainRecommendationOutput),
    "R4-T02": (GenerateReportInput, GenerateReportOutput),
}
