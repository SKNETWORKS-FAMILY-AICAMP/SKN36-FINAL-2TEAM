import pytest
from pydantic import ValidationError

from app.schemas.finance import FinanceSnapshot


@pytest.fixture
def finance_data():
    return {
        "monthly_available_income": 2500000,
        "monthly_living_cost": 1400000,
        "monthly_target_savings": 500000,
        "available_assets": 15000000,
        "desired_monthly_rent": 700000,
        "desired_deposit": 10000000,
    }


def test_valid_finance_snapshot(finance_data):
    result = FinanceSnapshot(**finance_data)

    assert result.monthly_available_income == 2500000
    assert result.monthly_living_cost == 1400000


def test_nullable_finance_values(finance_data):
    finance_data["monthly_target_savings"] = None
    finance_data["available_assets"] = None

    result = FinanceSnapshot(**finance_data)

    assert result.monthly_target_savings is None
    assert result.available_assets is None


@pytest.mark.parametrize(
    "field",
    ["monthly_available_income", "monthly_living_cost"],
)
def test_missing_required_field(finance_data, field):
    finance_data.pop(field)

    with pytest.raises(ValidationError):
        FinanceSnapshot(**finance_data)


@pytest.mark.parametrize(
    "value",
    [-100000, "2500000", None],
)
def test_invalid_income(finance_data, value):
    finance_data["monthly_available_income"] = value

    with pytest.raises(ValidationError):
        FinanceSnapshot(**finance_data)