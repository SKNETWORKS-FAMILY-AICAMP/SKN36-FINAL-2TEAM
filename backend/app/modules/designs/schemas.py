from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from pydantic.json_schema import SkipJsonSchema

from ..account.schemas import ProfileFields


IncomeType = Literal["ACTUAL", "EXPECTED"]
HousingType = Literal["APARTMENT", "MULTI_FAMILY", "OFFICETEL", "DETACHED"]
ExpenseCategory = Literal["FOOD", "TRANSPORT", "TELECOM", "INSURANCE", "UTILITIES", "MANAGEMENT_FEE",
                          "HOUSEHOLD_GOODS", "LEISURE", "EDUCATION", "LOAN_REPAYMENT", "ETC"]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
MAX_WON = 9_223_372_036_854_775_807
Won = Annotated[int, Field(strict=True, ge=0, le=MAX_WON)]
DraftAmount = Annotated[int, Field(strict=True, le=MAX_WON,
                                   json_schema_extra={"minimum": 0})]
FiniteNumber = Annotated[float, Field(strict=True, allow_inf_nan=False)]


class DesignInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DesignCreate(DesignInput):
    title: Title
    assets: DraftAmount | None = None
    monthly_income: DraftAmount | None = None
    income_type: IncomeType | None = None
    profile: ProfileFields | None = None


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class DesignData(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    design_id: UUID
    title: str
    assets: Won | None
    monthly_income: Won | None
    income_type: IncomeType | None
    profile: ProfileFields | None
    emergency_reserve_won: Won | None
    savings_goal_won: Won | None
    version: int
    status: Literal["DRAFT", "CONFIRMED"]
    calculation_stale: bool
    updated_at: datetime

    @field_validator("updated_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        return as_utc(value)


class DesignResponse(BaseModel):
    design: DesignData


class DesignListItem(DesignData):
    active_revision_id: UUID | None


class DesignList(BaseModel):
    items: list[DesignListItem]
    next_cursor: str | None


class Expense(DesignInput):
    category: ExpenseCategory
    monthly_amount: Won


class VersionedInput(DesignInput):
    version: Annotated[int, Field(strict=True, ge=1, le=2_147_483_647)]


class DesignPatch(VersionedInput):
    title: Title | SkipJsonSchema[None] = None
    assets: DraftAmount | None = None
    monthly_income: DraftAmount | None = None
    income_type: IncomeType | None = None
    profile: ProfileFields | None = None
    emergency_reserve_won: DraftAmount | None = None
    savings_goal_won: DraftAmount | None = None

    @field_validator("title")
    @classmethod
    def reject_null_title(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("title cannot be null")
        return value


class ExpensesUpdate(VersionedInput):
    expenses: list[Expense] | None = None
    monthly_expenses_won: Won | None = None


class ExpensesResponse(BaseModel):
    expenses: list[Expense]
    total_won: Won
    version: int
    monthly_expenses_won: Won | None = None


class Coordinate(DesignInput):
    longitude: FiniteNumber
    latitude: FiniteNumber


RegionLevel = Literal["SIGUNGU", "ADMIN_DONG", "LEGAL_DONG"]


class RegionSelection(DesignInput):
    region_level: RegionLevel
    region_code: str


class Location(DesignInput):
    selected_dong_ids: list[str] | None = None
    region_selections: list[RegionSelection] | None = None
    destination: Coordinate | None = None
    destination_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)] | None = None
    max_commute_minutes: Annotated[int, Field(strict=True)] | None = None


class LocationUpdate(VersionedInput):
    location: Location


class LocationResponse(BaseModel):
    location: Location
    version: int


class Housing(DesignInput):
    min_deposit: DraftAmount = 0
    max_deposit: DraftAmount
    housing_types: Annotated[list[HousingType], Field(min_length=1)]
    min_area_m2: FiniteNumber | None = None
    max_area_m2: FiniteNumber | None = None
    rent_limit_won: Won | None = None


class HousingWithRent(Housing):
    rent_limit_won: Won


class HousingUpdate(VersionedInput):
    housing: Housing


class HousingResponse(BaseModel):
    housing: Housing
    version: int


class DesignRevisionData(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    revision_id: UUID
    design_id: UUID
    revision_no: int
    input: dict
    calculation: dict
    data_version: str
    formula_version: str
    created_at: datetime

    @field_validator("created_at")
    @classmethod
    def normalize_timestamp(cls, value: datetime) -> datetime:
        return as_utc(value)


class DesignDetail(DesignResponse):
    expenses: list[Expense] = Field(default_factory=list)
    monthly_expenses_won: Won | None = None
    location: Location | None = None
    housing: Housing | None = None
    active_revision: DesignRevisionData | None


class ExpenseGuide(BaseModel):
    category: ExpenseCategory
    data_status: Literal["AVAILABLE", "INSUFFICIENT_SAMPLE", "MISSING_DATA"]
    source: str | None
    as_of: str | None


class MissingExpensesResponse(BaseModel):
    missing_categories: list[ExpenseCategory]
    guides: list[ExpenseGuide] = Field(default_factory=list)
    is_complete: bool


class BudgetOptions(DesignInput):
    pre_move_monthly_savings_won: Won | None = None
    target_deposit_won: Won | None = None
    target_monthly_rent_won: Won | None = None
    other_initial_cost_won: Won | None = None


class CalculateDesign(VersionedInput, BudgetOptions):
    mode: Literal["LIMITS", "FINAL"] = "FINAL"

    breakdown_confirmed: bool = Field(
        default=False,
        strict=True,
    )


class BudgetDraft(DesignInput):
    assets: Won | None = None
    monthly_income: Won | None = None
    income_type: IncomeType | None = None
    emergency_reserve_won: Won | None = None
    savings_goal_won: Won | None = None
    housing: Housing | None = None



class Budget(BaseModel):
    available_monthly_rent: Won
    max_deposit: Won | None

    initial_cost: Won
    preparation_months: int | None

    brokerage_fee: Won
    shortfall_won: Won | None

    # 사용자 희망 조건과 계산된 가용 예산을 분리한다.
    target_deposit_won: Won | None = None
    target_monthly_rent_won: Won | None = None

    # 적자 상태를 표현하기 위해 음수도 허용한다.
    monthly_balance_before_rent_won: int | None = None
    monthly_balance_after_rent_won: int | None = None

    data_status: Literal["ESTIMATED"] = "ESTIMATED"
    warnings: list[str]



class CalculationResponse(BaseModel):
    calculation_id: UUID
    calculation: Budget
    data_version: str
    formula_version: str


class ConfirmDesignRevision(VersionedInput):
    calculation_id: UUID

    budget_overrun_confirmed: bool = Field(
        default=False,
        strict=True,
    )


class DesignRevisionResponse(BaseModel):
    revision: DesignRevisionData


class DesignRevisionList(BaseModel):
    items: list[DesignRevisionData]
    next_cursor: str | None
