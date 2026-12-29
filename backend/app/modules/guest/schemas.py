from typing import Annotated, Literal

from pydantic import BaseModel, Field

from ..account.schemas import AgeBand
from ..designs.lifestyle_schemas import Weights
from ..designs.schemas import Budget, BudgetDraft, BudgetOptions, DesignInput, Expense, Location, Won
from ..recommendations.schemas import Scope, Warning


class GuestDraft(BudgetDraft, BudgetOptions):
    age_band: AgeBand | None = None

    expenses: Annotated[
        list[Expense],
        Field(max_length=20),
    ] = Field(default_factory=list)

    monthly_expenses_won: Won | None = None

    location: Location | None = None
    weights: Weights | None = None


class GuestCalculate(DesignInput):
    input: GuestDraft


class GuestRecommendation(DesignInput):
    input: GuestDraft
    weights: Weights


class GuestCalculationResult(BaseModel):
    calculation: Budget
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
