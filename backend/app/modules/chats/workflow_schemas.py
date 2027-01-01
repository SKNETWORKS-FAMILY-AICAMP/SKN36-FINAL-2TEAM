from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator

from ..designs.lifestyle_contract import LifestyleType
from ..designs.budget_limit_schemas import BudgetLimitResult
from ..designs.schemas import DesignInput, Won
from ..market_comparison.schemas import MarketCompareResponse
from .model_contract import ModelMessage

Priority = Literal["housing", "commute", "life"]
PriorityOrder = tuple[Priority, Priority, Priority]
BudgetChoice = Literal[
    "SEARCH_LOW_COST", "PRIORITIZE_HOUSING", "RELAX_CONDITIONS",
    "ADD_SUPPORT", "PLAN_INDEPENDENCE", "KEEP_CONDITIONS",
]
Action = Literal[
    "COMPARE_MARKET", "CHOOSE_BUDGET_RESPONSE", "CONFIRM_HOUSING",
    "SET_PRIORITY", "CONFIRM_SIGNALS", "CONFIRM_INPUTS", "CLASSIFY",
    "CONFIRM_LIFESTYLE",
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Keyword = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
Keywords = Annotated[list[Keyword], Field(min_length=1, max_length=20)]
EvidenceIds = Annotated[list[UUID], Field(min_length=1, max_length=50)]
Version = Annotated[int, Field(strict=True, ge=1, le=2147483647)]


class WorkflowAction(DesignInput):
    action: Action
    context_version: Version
    workflow_version: Annotated[int, Field(strict=True, ge=0, le=2147483647)]
    budget_choice: BudgetChoice | None = None
    priority_order: PriorityOrder | None = None
    lifestyle_keywords: Keywords | None = None
    evidence_message_ids: EvidenceIds | None = None
    final_lifestyle_type: LifestyleType | None = None
    override_description: ShortText | None = None
    monthly_preparation_savings_won: Won | None = None

    @field_validator("priority_order")
    @classmethod
    def unique_priorities(cls, order):
        if order is not None and len(set(order)) != 3:
            raise ValueError("각 항목을 한 번씩 선택해 주세요.")
        return order


class ClassificationInput(DesignInput):
    messages: list[ModelMessage]
    lifestyle_keywords: Keywords
    evidence_message_ids: EvidenceIds


class Classification(DesignInput):
    inferred_lifestyle_type: LifestyleType
    rationale: ShortText
    description: ShortText
    evidence_message_ids: EvidenceIds
    inference_method: Literal["PROMPT_BASED", "FINE_TUNED"]
    model_id: ShortText
    model_version: ShortText
    prompt_version: ShortText | None

    @field_validator("inferred_lifestyle_type", mode="before")
    @classmethod
    def adapt_type_code(cls, value):
        from ..designs.lifestyle_group_presets import LIFESTYLE_TYPES

        if isinstance(value, str):
            return {f"TYPE_{index:02}": code for index, code in enumerate(LIFESTYLE_TYPES, 1)}.get(value, value)
        return value


class ApprovedWeights(DesignInput):
    weight_id: UUID
    revision_id: UUID
    upper_weights: dict[Priority, float]
    infra_group_weights: dict[str, float]
    weight_rule_version: str
    preset_version: str
    facility_catalog_version: str


class PreparationPlan(DesignInput):
    required_initial_funding_won: Won
    total_funding_with_reserve_won: Won
    initial_funding_shortfall_won: Won
    preparation_months: int | None
    is_initial_funding_sufficient: bool
    is_monthly_budget_feasible: bool | None
    plan_status: Literal["AVAILABLE", "NEEDS_INPUT", "NOT_FEASIBLE"]


class WorkflowState(DesignInput):
    budget_calculation_id: UUID | None = None
    release_id: int | None = None
    market: MarketCompareResponse | None = None
    market_scope: dict | None = None
    budget_choice: BudgetChoice | None = None
    preparation_plan: PreparationPlan | None = None
    housing_confirmed: bool = False
    confirmed_rent_won: Won | None = None
    required_edit_context_version: int | None = None
    priority_order: PriorityOrder | None = None
    lifestyle_keywords: list[Keyword] = Field(default_factory=list)
    evidence_message_ids: list[UUID] = Field(default_factory=list)
    confirmed_context_version: int | None = None
    confirmed_evidence_seq: int | None = None
    classification_status: Literal["OK", "NEEDS_INPUT", "NO_DATA"] | None = None
    classification: Classification | None = None
    final_lifestyle_type: LifestyleType | None = None
    override_description: ShortText | None = None
    weights: ApprovedWeights | None = None


class WorkflowResponse(WorkflowState):
    current_step: Annotated[int, Field(ge=1, le=7)]
    context_version: int
    workflow_version: int
    available_actions: list[Action]
    budget_choices: list[BudgetChoice]
    missing_fields: list[str]
    invalidated_results: list[str]
    recommendation_ready: bool
    low_cost_search_requested: bool
    economy_first_requested: bool
    step_status: Literal["COLLECTING", "WAITING_USER", "CONFIRMING", "READY"]
    completed_steps: list[int]
    personal_budget: BudgetLimitResult | None
