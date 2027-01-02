"""R0~R4 Agent 경계 DTO. 라우팅/승인/실행 자체는 이후 구현."""
from typing import Self
from pydantic import Field, StrictBool, StrictStr, model_validator
from app.core.enums import LifestyleType
from app.core.types import Count
from app.schemas.common import BaseSchema, ToolResult
from app.schemas.message import Message
from app.schemas.weights import Upper
from .contexts import FinanceProjection, HousingContext, CommuteContext, UserContextProjection
from .results import BudgetResult, MarketResult, IndependencePlan, RecommendationResult
from .shared import (
    Action, BudgetAction, BudgetExecutionMode, Evidence, FacilityWeights, GroupWeights, InferenceMethod,
    JsonObject, PriorityOrder, Step, Text,
)
from .tools import ClassifyLifestyleTypeInput, ExplainRecommendationOutput, ReportContent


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
    suggested_actions: list[BudgetAction] # 시스템 프롬프트에만 의존하지 않고 코드 수준에서도 허용된 선택지인지 검증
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
        return self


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


class ReportAgentInput(BaseSchema):
    confirmed_input_snapshot: JsonObject
    budget_result: BudgetResult
    market_result: MarketResult | None
    independence_plan: IndependencePlan | None
    lifestyle_result: JsonObject
    recommendation_result: RecommendationResult
    evidence: list[Evidence]


class ReportAgentOutput(BaseSchema):
    recommendation_summary: Text
    region_explanations: list[ExplainRecommendationOutput]
    report_content: ReportContent
    limitations: list[Text]


AGENT_CONTRACTS = {
    "R0": (SupervisorInput, SupervisorOutput),
    "R1": (BudgetAgentInput, BudgetAgentOutput),
    "R2": (LifestyleAgentInput, LifestyleAgentOutput),
    "R3": (RecommendationAgentInput, RecommendationResult),
    "R4": (ReportAgentInput, ReportAgentOutput),
}
