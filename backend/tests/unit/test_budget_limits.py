
import pytest

from backend.app.api.errors import ApiError
from backend.app.modules.designs.budget_limits import (
    build_budget_limit_input,
    resolve_monthly_expenses,
)
from backend.app.modules.designs.budget_limit_schemas import (
    BudgetLimitResult,
)


@pytest.mark.parametrize(
    "amount",
    [0, 1_400_000],
)
def test_resolve_direct_expenses(amount):
    total, source = resolve_monthly_expenses(
        {"TOTAL": amount}
    )

    assert total == amount
    assert source == "DIRECT"


def test_resolve_confirmed_expense_breakdown():
    total, source = resolve_monthly_expenses(
        {
            "FOOD": 400_000,
            "TRANSPORT": 100_000,
            "TELECOM": 50_000,
        },
        breakdown_confirmed=True,
    )

    assert total == 550_000
    assert source == "BREAKDOWN_CONFIRMED"


def test_unconfirmed_expenses_are_not_assumed_complete():
    total, source = resolve_monthly_expenses(
        {"FOOD": 400_000}
    )

    assert total is None
    assert source is None


def test_empty_expenses_are_not_zero():
    total, source = resolve_monthly_expenses(
        {},
        breakdown_confirmed=True,
    )

    assert total is None
    assert source is None


def test_duplicate_expense_modes_are_rejected():
    with pytest.raises(ApiError) as error:
        resolve_monthly_expenses(
            {
                "TOTAL": 1_000_000,
                "FOOD": 400_000,
            }
        )

    assert error.value.status == 422
    assert error.value.code == "INVALID_INPUT"


def test_build_budget_limit_input():
    result = build_budget_limit_input(
        monthly_income=3_000_000,
        savings_goal_won=600_000,
        assets=15_000_000,
        emergency_reserve_won=3_000_000,
        initial_cost_won=2_000_000,
        expenses={"TOTAL": 1_400_000},
    )

    assert result.monthly_income_won == 3_000_000
    assert result.monthly_expenses_won == 1_400_000
    assert result.monthly_savings_won == 600_000
    assert result.assets_won == 15_000_000
    assert result.living_expense_source == "DIRECT"
    assert result.expense_breakdown == {}


def test_optional_amounts_preserve_none():
    result = build_budget_limit_input(
        monthly_income=3_000_000,
        savings_goal_won=0,
        assets=None,
        emergency_reserve_won=None,
        initial_cost_won=None,
        expenses={"TOTAL": 0},
    )

    assert result.monthly_income_won == 3_000_000
    assert result.monthly_expenses_won == 0
    assert result.monthly_savings_won == 0

    assert result.assets_won is None
    assert result.emergency_reserve_won is None
    assert result.initial_cost_won is None


def test_missing_monthly_income_is_rejected():
    with pytest.raises(ApiError) as error:
        build_budget_limit_input(
            monthly_income=None,
            savings_goal_won=0,
            assets=None,
            emergency_reserve_won=None,
            initial_cost_won=None,
            expenses={"TOTAL": 1_000_000},
        )

    assert error.value.status == 422
    assert error.value.code == "INCOMPLETE_DESIGN"


def test_budget_result_preserves_negative_surplus():
    result = BudgetLimitResult(
        calculated_rent_limit_won=0,
        calculated_deposit_limit_won=None,
        raw_monthly_surplus_won=-200_000,
        effective_monthly_living_expenses_won=1_500_000,
        living_expense_source="DIRECT",
        monthly_shortfall_won=200_000,
        initial_funding_shortfall_won=None,
        missing_fields=["assets_won"],
        formula_version="2.6",
    )

    assert result.calculated_rent_limit_won == 0
    assert result.raw_monthly_surplus_won == -200_000
    assert result.calculated_deposit_limit_won is None
