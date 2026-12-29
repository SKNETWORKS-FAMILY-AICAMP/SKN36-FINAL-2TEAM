
from typing import Annotated, Literal
from pydantic import Field
from .schemas import DesignInput, Won
from uuid import UUID

LivingExpenseSource = Literal[
    "DIRECT",
    "BREAKDOWN_CONFIRMED",
    "APPROVED_ESTIMATE",
]

SignedWon = Annotated[int, Field(strict=True)]


class BudgetLimitInput(DesignInput):
    """R1-T01 가용 예산 계산 입력."""

    monthly_income_won: Won
    monthly_expenses_won: Won | None
    monthly_savings_won: Won | None

    expense_breakdown: dict[str, Won] = Field(
        default_factory=dict
    )

    living_expense_source: LivingExpenseSource | None

    assets_won: Won | None
    initial_cost_won: Won | None
    emergency_reserve_won: Won | None


class BudgetLimitResult(DesignInput):
    """R1-T01 가용 예산 계산 결과."""

    calculated_rent_limit_won: Won | None
    calculated_deposit_limit_won: Won | None

    raw_monthly_surplus_won: SignedWon | None

    effective_monthly_living_expenses_won: Won | None
    living_expense_source: LivingExpenseSource | None

    monthly_shortfall_won: Won | None
    initial_funding_shortfall_won: Won | None

    missing_fields: list[str]
    formula_version: str

class BudgetLimitCalculationResponse(DesignInput):
    """API-017 상한 계산 응답."""

    calculation_id: UUID
    mode: Literal["LIMITS"] = "LIMITS"
    calculation: BudgetLimitResult
    data_version: str
    formula_version: str