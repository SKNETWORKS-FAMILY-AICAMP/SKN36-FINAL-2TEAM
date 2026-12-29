
import pytest

from backend.app.api.errors import ApiError
from backend.app.modules.designs.budget_limit_schemas import (
    BudgetLimitInput,
    BudgetLimitResult,
)
from backend.app.modules.designs.budget_limit_provider import (
    request_budget_limits,
)


@pytest.fixture
def budget_input():
    return BudgetLimitInput(
        monthly_income_won=3_000_000,
        monthly_expenses_won=1_400_000,
        monthly_savings_won=600_000,
        living_expense_source="DIRECT",
        assets_won=15_000_000,
        initial_cost_won=2_000_000,
        emergency_reserve_won=3_000_000,
    )


class MockBudgetProvider:
    """정상적인 모델 응답을 재현하는 테스트용 객체."""

    def calculate(self, payload):
        return BudgetLimitResult(
            calculated_rent_limit_won=1_000_000,
            calculated_deposit_limit_won=10_000_000,
            raw_monthly_surplus_won=1_000_000,
            effective_monthly_living_expenses_won=1_400_000,
            living_expense_source="DIRECT",
            monthly_shortfall_won=0,
            initial_funding_shortfall_won=0,
            missing_fields=[],
            formula_version="2.6",
        )


class InvalidResponseProvider:
    def calculate(self, payload):
        return {
            "calculated_rent_limit_won": -100,
        }


class TimeoutProvider:
    def calculate(self, payload):
        raise TimeoutError


class UnavailableProvider:
    def calculate(self, payload):
        raise ConnectionError


def test_request_budget_limits_success(budget_input):
    result = request_budget_limits(
        MockBudgetProvider(),
        budget_input,
    )

    assert isinstance(result, BudgetLimitResult)
    assert result.calculated_rent_limit_won == 1_000_000
    assert result.calculated_deposit_limit_won == 10_000_000
    assert result.formula_version == "2.6"


@pytest.mark.parametrize(
    "provider, status, code",
    [
        (
            InvalidResponseProvider(),
            502,
            "INVALID_BUDGET_RESPONSE",
        ),
        (
            TimeoutProvider(),
            504,
            "BUDGET_CALCULATION_TIMEOUT",
        ),
        (
            UnavailableProvider(),
            503,
            "BUDGET_PROVIDER_UNAVAILABLE",
        ),
    ],
)
def test_request_budget_limits_failure(
    budget_input,
    provider,
    status,
    code,
):
    with pytest.raises(ApiError) as error:
        request_budget_limits(
            provider,
            budget_input,
        )

    assert error.value.status == status
    assert error.value.code == code
