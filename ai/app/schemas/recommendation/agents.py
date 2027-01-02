"""R0~R4 Agent 경계 DTO. 라우팅/승인/실행 자체는 이후 구현."""
from typing import Self
from pydantic import Field, StrictBool, StrictStr, model_validator
from app.core.enums import LifestyleType
from app.core.types import Count
from app.schemas.catalog import AmenityGroupCatalog
from app.schemas.common import BaseSchema, ToolResult
from app.schemas.message import Message
from app.schemas.weights import FIXED_RANK_WEIGHTS, Upper, WeightPresets
from .contexts import (FinanceProjection, HousingContext, CommuteContext, UserContextProjection,
                       LifestyleContext, PriorityContext)
from .results import BudgetResult, MarketResult, IndependencePlan, RecommendationResult
from .shared import (
    Action, BudgetAction, BudgetExecutionMode, FacilityWeights, GroupWeights, InferenceMethod,
    JsonObject, PriorityOrder, Step, Text,
)
from .spatial import SelectCandidateRegionsOutput
from .tools import (ClassifyLifestyleTypeInput, ClassifyLifestyleTypeOutput, SuggestWeightsInput,
                    SuggestWeightsOutput, RankRegionsInput, ExplainRecommendationInput, ExplainRecommendationOutput,
                    ReportContent, ReportAnalysis, ReportEvidence, ReportLifestyle, ReportVersions,
                    ReportSnapshot, GenerateReportInput, GenerateReportOutput,
                    _unique_evidence, _displayed_regions, _check_explanations)


class SupervisorInput(BaseSchema):
    user_message: StrictStr
    messages: list[Message]
    current_step: Step
    user_context: UserContextProjection
    required_fields: list[Text]
    latest_tool_result: ToolResult[JsonObject] | None
    context_version: Count

    @model_validator(mode="after")
    def validate_version(self) -> Self:
        if self.context_version != self.user_context.context_version:
            raise ValueError("Supervisor and user context versions must match")
        return self


class SupervisorOutput(BaseSchema):
    message: StrictStr
    extracted_values: JsonObject
    missing_fields: list[Text]
    updated_fields: list[Text]
    actions: list[Action]
    requested_tool_calls: list[JsonObject]
    next_step_proposal: Step | None
    requires_confirmation: StrictBool


class BudgetAgentInput(BaseSchema):
    finance_context: FinanceProjection
    housing_context: HousingContext | None = None
    commute_context: CommuteContext | None = None
    execution_mode: BudgetExecutionMode

    @model_validator(mode="after")
    def validate_context(self) -> Self:
        if self.execution_mode in (BudgetExecutionMode.MARKET_COMPARISON,
                                  BudgetExecutionMode.FINAL_BUDGET_CHECK,
                                  BudgetExecutionMode.INDEPENDENCE_PLAN):
            if self.housing_context is None:
                raise ValueError("This budget mode requires housing context")
        if self.execution_mode == BudgetExecutionMode.MARKET_COMPARISON and self.commute_context is None:
            raise ValueError("Market comparison requires commute context")
        return self


class BudgetAgentOutput(BaseSchema):
    budget_result: BudgetResult | None
    market_result: MarketResult | None
    independence_plan: IndependencePlan | None
    suggested_actions: list[BudgetAction]
    missing_fields: list[Text]

    @model_validator(mode="after")
    def validate_output(self) -> Self:
        if len({action.key for action in self.suggested_actions}) != len(self.suggested_actions):
            raise ValueError("Budget action codes must be unique")
        if len(set(self.missing_fields)) != len(self.missing_fields):
            raise ValueError("Missing fields must be unique")
        return self

    def check_against(self, request: BudgetAgentInput) -> None:
        """Validate result for this invocation; no Supervisor routing or updates."""
        expected = {
            BudgetExecutionMode.BUDGET_PREVIEW: self.budget_result,
            BudgetExecutionMode.FINAL_BUDGET_CHECK: self.budget_result,
            BudgetExecutionMode.MARKET_COMPARISON: self.market_result,
            BudgetExecutionMode.INDEPENDENCE_PLAN: self.independence_plan,
        }[request.execution_mode]
        if expected is None and not self.missing_fields:
            raise ValueError("Expected result or explicit missing fields required")


class LifestyleAgentInput(ClassifyLifestyleTypeInput):
    priority_order: PriorityOrder | None = None
    final_lifestyle_type: LifestyleType | None = None

    @classmethod
    def from_contexts(
        cls, *, lifestyle: LifestyleContext, priority: PriorityContext | None = None,
    ) -> Self:
        return cls(messages=lifestyle.messages, lifestyle_keywords=lifestyle.lifestyle_keywords,
                   evidence_message_ids=lifestyle.evidence_message_ids,
                   priority_order=(priority.priority_order if priority and priority.priority_confirmed else None),
                   final_lifestyle_type=(lifestyle.final_lifestyle_type if lifestyle.lifestyle_confirmed else None))


class LifestyleAgentOutput(BaseSchema):
    inferred_lifestyle_type: LifestyleType | None
    rationale: Text | None
    description: Text | None
    upper_weights: Upper | None
    infra_group_weights: GroupWeights | None
    facility_weights: FacilityWeights | None
    recommendation_ready: StrictBool
    inference_method: InferenceMethod | None
    model_id: Text | None
    model_version: Text | None
    prompt_version: Text | None

    @model_validator(mode="after")
    def validate_readiness(self) -> Self:
        if self.recommendation_ready and (self.upper_weights is None or self.infra_group_weights is None):
            raise ValueError("Recommendation requires both upper and infrastructure weights")
        if self.recommendation_ready and not (self.description and self.description.strip()):
            raise ValueError("Ready output requires a final lifestyle description")
        if not self.recommendation_ready and any(value is not None for value in (
            self.upper_weights, self.infra_group_weights, self.facility_weights
        )):
            raise ValueError("Unready agent output cannot contain committed weights")
        if self.inferred_lifestyle_type is not None:
            if not all(value and value.strip() for value in (
                self.rationale, self.description, self.model_id, self.model_version
            )) or self.inference_method is None:
                raise ValueError("Inferred lifestyle requires explanation and model provenance")
        elif any(value is not None for value in (
            self.rationale, self.inference_method, self.model_id, self.model_version, self.prompt_version
        )):
            raise ValueError("Inference provenance requires an inferred lifestyle")
        if self.inference_method == InferenceMethod.PROMPT_BASED and not (
            self.prompt_version and self.prompt_version.strip()
        ):
            raise ValueError("Prompt-based inference requires prompt version")
        return self

    def check_against(
        self, request: LifestyleAgentInput, *,
        classification: ClassifyLifestyleTypeOutput | None = None,
        weight_request: SuggestWeightsInput | None = None,
        weight_result: SuggestWeightsOutput | None = None,
    ) -> None:
        """Check Agent references to already validated Tool results."""
        if classification is not None:
            classification.check_against(request)
            for field in ("inferred_lifestyle_type", "rationale", "inference_method",
                          "model_id", "model_version", "prompt_version"):
                if getattr(self, field) != getattr(classification, field):
                    raise ValueError("Agent must preserve initial inference and model metadata")
            if request.final_lifestyle_type in (None, classification.inferred_lifestyle_type):
                if self.description != classification.description:
                    raise ValueError("Agent description must preserve the unchanged inference")
        if self.inferred_lifestyle_type is not None and classification is None:
            raise ValueError("Initial inference requires its source classification result")
        if self.recommendation_ready:
            if request.priority_order is None or request.final_lifestyle_type is None:
                raise ValueError("Ready requires confirmed priority and final lifestyle")
            if weight_request is None or weight_result is None or not weight_result.recommendation_ready:
                raise ValueError("Ready requires a validated weight result")
            if (not weight_request.priority_confirmed or not weight_request.lifestyle_confirmed
                    or weight_request.priority_order != request.priority_order
                    or weight_request.final_lifestyle_type != request.final_lifestyle_type):
                raise ValueError("Weight request must match confirmed agent input")
            if self.upper_weights.model_dump() != dict(zip(request.priority_order, FIXED_RANK_WEIGHTS)):
                raise ValueError("Agent upper weights must match priority order")
            for field in ("upper_weights", "infra_group_weights", "facility_weights"):
                if getattr(self, field) != getattr(weight_result, field):
                    raise ValueError("Agent weights must match the validated Tool result")


class RecommendationAgentInput(BaseSchema):
    confirmed_input_snapshot_id: Text
    housing_context: HousingContext
    commute_context: CommuteContext
    upper_weights: Upper
    infra_group_weights: GroupWeights
    facility_weights: FacilityWeights | None = None
    final_lifestyle_type: LifestyleType
    low_cost_search_requested: StrictBool
    cached_analysis_refs: JsonObject = Field(default_factory=dict)
    data_version: Text

    @model_validator(mode="after")
    def validate_confirmation(self) -> Self:
        if not self.housing_context.housing_confirmed or not self.commute_context.commute_confirmed:
            raise ValueError("Recommendation requires confirmed housing and commute conditions")
        return self

    @classmethod
    def from_confirmed_weights(
        cls, *, confirmed_input_snapshot_id: Text, current_snapshot_id: Text,
        snapshot_confirmed: StrictBool, housing: HousingContext, commute: CommuteContext,
        weight_request: SuggestWeightsInput, weight_result: SuggestWeightsOutput,
        expected_weight_version: Text, presets: WeightPresets, catalog: AmenityGroupCatalog,
        low_cost_search_requested: StrictBool, data_version: Text,
        cached_analysis_refs: JsonObject | None = None,
    ) -> Self:
        if not weight_result.recommendation_ready:
            raise ValueError("R3 requires a successful R2 weight result")
        result = cls(confirmed_input_snapshot_id=confirmed_input_snapshot_id,
                     housing_context=housing, commute_context=commute,
                     upper_weights=weight_result.upper_weights,
                     infra_group_weights=weight_result.infra_group_weights,
                     facility_weights=weight_result.facility_weights,
                     final_lifestyle_type=weight_request.final_lifestyle_type,
                     low_cost_search_requested=low_cost_search_requested,
                     cached_analysis_refs=cached_analysis_refs or {}, data_version=data_version)
        result.check_ready(current_snapshot_id=current_snapshot_id, snapshot_confirmed=snapshot_confirmed,
                           weight_request=weight_request, weight_result=weight_result,
                           expected_weight_version=expected_weight_version, presets=presets, catalog=catalog)
        return result

    def check_ready(
        self, *, current_snapshot_id: Text, snapshot_confirmed: StrictBool,
        weight_request: SuggestWeightsInput, weight_result: SuggestWeightsOutput,
        expected_weight_version: Text, presets: WeightPresets, catalog: AmenityGroupCatalog,
    ) -> None:
        """Runtime must supply the current authorized snapshot and its expected weight version."""
        if (snapshot_confirmed is not True or self.confirmed_input_snapshot_id != current_snapshot_id
                or not current_snapshot_id.strip() or not expected_weight_version.strip()):
            raise ValueError("R3 requires the current confirmed input snapshot and weight version")
        if not weight_result.recommendation_ready:
            raise ValueError("R3 requires a successful R2 weight result")
        weight_result.check_against(weight_request, presets=presets, catalog=catalog,
                                    snapshot_confirmed=snapshot_confirmed, expected_weight_version=expected_weight_version)
        if self.final_lifestyle_type != weight_request.final_lifestyle_type or any(
            getattr(self, field) != getattr(weight_result, field)
            for field in ("upper_weights", "infra_group_weights", "facility_weights")
        ):
            raise ValueError("R3 inputs must match the confirmed lifestyle and verified R2 weights")

    def check_candidate_coverage(self, result: RecommendationResult,
                                 candidates: SelectCandidateRegionsOutput) -> None:
        """Check final Agent result after merging S-T01 exclusions and ranking results."""
        ranked = {item.region_id for item in result.ranked_all}
        unscored = {item["region_id"] for item in result.unscored_regions}
        excluded = {item["region_id"] for item in result.excluded_regions}
        initially_excluded = {item.region_id for item in candidates.excluded_regions}
        if not initially_excluded.issubset(excluded):
            raise ValueError("Initial candidate exclusions must be preserved")
        if ranked | unscored | excluded != set(candidates.candidate_region_ids) | initially_excluded:
            raise ValueError("Agent result must account for every candidate and initial exclusion")

    def check_rank_request(self, request: RankRegionsInput, *, expected_weight_version: Text) -> None:
        if (request.upper_weights != self.upper_weights
                or request.low_cost_search_requested != self.low_cost_search_requested
                or request.weight_version != expected_weight_version):
            raise ValueError("Ranking request must preserve R3 weights, price request and weight version")


class ReportAgentInput(ReportAnalysis):
    evidence: list[ReportEvidence]

    @model_validator(mode="after")
    def validate_evidence(self) -> Self:
        _unique_evidence(self.evidence)
        return self
    # R4-T01
    def explanation_request(self, region_id: Text) -> ExplainRecommendationInput:
        selected = {item.region_id: item for item in _displayed_regions(self.recommendation_result)}
        if region_id not in selected:
            raise ValueError("Only displayed recommendation regions can be explained")
        confirmed = self.confirmed_input_snapshot
        return ExplainRecommendationInput(
            ranked_item=selected[region_id], priority_order=confirmed.priority.priority_order,
            final_lifestyle_type=self.lifestyle_result.final_lifestyle_type,
            evidence_ids=[e.evidence_id for e in self.evidence if e.region_id in (None, region_id)],
            conditions=confirmed.conditions,
        )

    def check_sources(self, *, r1: BudgetAgentOutput, lifestyle: LifestyleContext,
                      r3_request: RecommendationAgentInput, r3_result: RecommendationResult) -> None:
        """Verify previous agent results against the Backend-confirmed projection."""
        for key in ("budget_result", "market_result", "independence_plan"):
            if getattr(self, key) != getattr(r1, key):
                raise ValueError("Report must preserve R1 results")
        if self.lifestyle_result != ReportLifestyle.from_context(lifestyle):
            raise ValueError("Report lifestyle differs from confirmed R2 context")
        confirmed = self.confirmed_input_snapshot
        if (self.recommendation_result != r3_result
                or confirmed.confirmed_input_snapshot_id != r3_request.confirmed_input_snapshot_id
                or confirmed.conditions.housing_context != r3_request.housing_context
                or confirmed.conditions.commute_context != r3_request.commute_context
                or self.lifestyle_result.final_lifestyle_type != r3_request.final_lifestyle_type
                or (r3_result.low_cost_list is not None) != r3_request.low_cost_search_requested
                or any(getattr(confirmed.priority, name) != getattr(r3_request, name)
                       for name in ("upper_weights", "infra_group_weights", "facility_weights"))):
            raise ValueError("Report must preserve confirmed R3 input and results")
    # R4-T02
    def report_request(self, *, revision_id: Text, job_id: Text, versions: ReportVersions,
                       region_explanations: list[ExplainRecommendationOutput]) -> GenerateReportInput:
        snapshot = ReportSnapshot(**self.model_dump(exclude={"evidence"}), revision_id=revision_id,
                                  job_id=job_id, data_versions=versions)
        return GenerateReportInput(revision_id=revision_id, job_id=job_id, report_snapshot=snapshot,
                                   region_explanations=region_explanations, evidence=self.evidence)


class ReportAgentOutput(BaseSchema):
    recommendation_summary: Text
    region_explanations: list[ExplainRecommendationOutput]
    report_content: ReportContent
    limitations: list[Text]

    @model_validator(mode="after")
    def validate_output(self) -> Self:
        if self.recommendation_summary != self.report_content.overall_recommendation:
            raise ValueError("Agent summary must match report summary")
        if self.limitations != self.report_content.limitations:
            raise ValueError("Agent limitations must match report limitations")
        if len({item.region_id for item in self.region_explanations}) != len(self.region_explanations):
            raise ValueError("Agent explanations must be unique by region")
        return self

    def check_against(self, request: ReportAgentInput, *, report_request: GenerateReportInput,
                      report_result: GenerateReportOutput) -> None:
        if (report_request.report_snapshot.model_dump(exclude={"revision_id", "job_id", "data_versions"})
                != request.model_dump(exclude={"evidence"})
                or report_request.evidence != request.evidence):
            raise ValueError("Report generation must use the original R4 analysis and evidence")
        _check_explanations(self.region_explanations, request, request.evidence)
        if self.region_explanations != report_request.region_explanations:
            raise ValueError("Agent must preserve the original region explanations")
        report_result.check_against(report_request)
        if not report_result.renderable:
            raise ValueError("Non-renderable report cannot be returned as a successful R4 output")
        if self.report_content != report_result.report_content:
            raise ValueError("Agent must preserve the generated report")


AGENT_CONTRACTS = {
    "R0": (SupervisorInput, SupervisorOutput),
    "R1": (BudgetAgentInput, BudgetAgentOutput),
    "R2": (LifestyleAgentInput, LifestyleAgentOutput),
    "R3": (RecommendationAgentInput, RecommendationResult),
    "R4": (ReportAgentInput, ReportAgentOutput),
}
