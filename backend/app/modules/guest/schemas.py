from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, Field

from ..account.schemas import AgeBand
from ..chats.model_contract import ModelKey, ModelText
from ..chats.schemas import DraftInput, ItemStatus
from ..designs.budget_limit_schemas import LivingExpenseSource, SignedWon
from ..designs.lifestyle_contract import LifestyleCode, LifestyleType
from ..designs.lifestyle_schemas import Weights
from ..designs.schemas import (
    BudgetDraft, BudgetOptions, DesignInput, Expense, FiniteNumber, HousingType, IncomeType, Location, Won,
)
from ..recommendations.schemas import Scope, Warning
from ..market_comparison.schemas import MarketCompareResult, MarketWarning


class GuestDraft(BudgetDraft, BudgetOptions):
    age_band: AgeBand | None = None

    expenses: Annotated[
        list[Expense],
        Field(max_length=20),
    ] = Field(default_factory=list)

    monthly_expenses_won: Won | None = None

    location: Location | None = None
    weights: Weights | None = None


class GuestHousingLimits(DesignInput):
    max_deposit: Won | None = None
    rent_limit_won: Won | None = None


class GuestBudgetHousing(GuestHousingLimits):
    min_deposit: Won | None = None
    housing_types: list[HousingType] | None = None
    min_area_m2: FiniteNumber | None = None
    max_area_m2: FiniteNumber | None = None


class GuestBudgetInput(BudgetOptions):
    monthly_income: Won
    assets: Won | None = None
    emergency_reserve_won: Won | None = None
    savings_goal_won: Won | None = None
    monthly_expenses_total_won: Won | None = Field(
        default=None,
        validation_alias=AliasChoices("monthly_expenses_total_won", "monthly_expenses_won"),
    )
    expenses: Annotated[list[Expense], Field(max_length=20)] | None = None
    breakdown_confirmed: Annotated[bool, Field(strict=True)] = False
    housing: GuestBudgetHousing | None = None

    # 기존 비회원 조건 묶음을 받아도 계산 Tool에는 경제 입력만 전달한다.
    income_type: IncomeType | None = None
    age_band: AgeBand | None = None
    location: Location | None = None
    weights: Weights | None = None


class GuestCalculate(DesignInput):
    input: GuestBudgetInput


class GuestRecommendation(DesignInput):
    input: GuestDraft
    weights: Weights


class GuestChatRequest(DesignInput):
    content: ModelText
    chatbot_type: Literal["RECOMMENDATION", "ASSISTANT"] = "RECOMMENDATION"
    current_question_key: ModelKey | None = None
    structured_context: DraftInput = Field(default_factory=DraftInput)
    field_states: Annotated[dict[str, Literal["CONFIRMED", "DELETED"]], Field(max_length=40)] = Field(default_factory=dict)


class GuestChatResponse(DesignInput):
    chatbot_type: Literal["RECOMMENDATION", "ASSISTANT"]
    assistant_message: ModelText
    intent: ModelKey
    answer_status: ModelKey
    extracted_values: DraftInput
    field_states: dict[str, ItemStatus]
    next_question_key: ModelKey | None
    target_question_key: ModelKey | None
    handoff_target: Literal["RECOMMENDATION", "ASSISTANT"] | None
    legal_answer_status: ModelKey | None


class GuestMarketHousing(DesignInput):
    max_deposit: Won
    housing_types: Annotated[list[HousingType], Field(min_length=1, max_length=4)]
    min_area_m2: Annotated[FiniteNumber, Field(gt=0)] | None = None
    max_area_m2: Annotated[FiniteNumber, Field(gt=0)] | None = None
    rent_limit_won: Won | None = None


class GuestMarketRequest(DesignInput):
    calculated_rent_limit_won: Won | None
    housing: GuestMarketHousing
    location: Location


class GuestMarketResponse(MarketCompareResult):
    evaluation_status: Literal["AVAILABLE", "UNKNOWN"]
    within_dong_ids: list[str]
    unknown_dong_ids: list[str]
    warnings: list[MarketWarning]


GuestPriority = Literal["housing", "commute", "life"]


class GuestLifestyleAnswer(DesignInput):
    question_id: LifestyleCode
    answer: Annotated[str, Field(min_length=1, max_length=1200)]


class GuestLifestyleRequest(DesignInput):
    conditions: DraftInput = Field(default_factory=DraftInput)
    answers: Annotated[list[GuestLifestyleAnswer], Field(min_length=1, max_length=5)]
    priority_order: tuple[GuestPriority, GuestPriority, GuestPriority] | None = None
    confirmed_lifestyle_type: LifestyleType | None = None


class GuestLifestyleCandidate(DesignInput):
    lifestyle_type: LifestyleType
    rationale: str
    evidence_quotes: list[str]


class GuestLifestyleResponse(DesignInput):
    candidates: list[GuestLifestyleCandidate]
    missing_categories: list[str]
    classification_status: str
    weight_status: Literal["SUGGESTED"] | None = None
    suggested_weights: Weights | None = None
    weight_rule_version: str | None = None


class GuestBudget(BaseModel):
    calculated_rent_limit_won: Won | None
    calculated_deposit_limit_won: Won | None
    raw_monthly_surplus_won: SignedWon | None
    effective_monthly_living_expenses_won: Won | None
    living_expense_source: LivingExpenseSource | None
    monthly_shortfall_won: Won | None
    initial_cost: Won | None
    brokerage_fee: Won | None
    shortfall_won: Won | None
    preparation_months: int | None
    monthly_remaining: SignedWon | None
    monthly_remaining_after_savings: SignedWon | None
    data_status: Literal["AVAILABLE", "MISSING_DATA"]
    warnings: list[str]


class GuestCalculationResult(BaseModel):
    calculation: GuestBudget
    housing: GuestHousingLimits | None
    formula_version: str
    data_version: str


class GuestRegion(BaseModel):
    admin_dong_id: str
    dong_name: str
    district_name: str
    total_rank: int
    score: float


class GuestRegionList(BaseModel):
    region_scope: Scope
    list_type: Literal["DEFAULT"] = "DEFAULT"
    items: list[GuestRegion]


class GuestRecommendationResult(BaseModel):
    lists: list[GuestRegionList]
    warnings: list[Warning]
    result_status: Literal["OK", "NO_RESULTS", "COMMUTE_UNKNOWN"]
