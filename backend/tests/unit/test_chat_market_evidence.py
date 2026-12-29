
from datetime import date
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backend.app.api.errors import ApiError

from backend.app.modules.chats import market_evidence

from backend.app.modules.chats.budget_evidence import (
    VerifiedBudget,
)

from backend.app.modules.chats.market_evidence import (
    confirmed_market_scope,
    load_verified_market,
    scopes_match,
    verify_market_is_current,
)

from backend.app.modules.designs.budget_limit_schemas import (
    BudgetLimitResult,
)

from backend.app.modules.market_comparison.repository import (
    MarketComparisonContext,
)

from backend.app.modules.market_comparison.schemas import (
    MarketCompareResponse,
)


AS_OF_DATE = date(2026, 12, 29)


def entry(value, status="CONFIRMED"):
    return {
        "status": status,
        "value": value,
    }


@pytest.fixture
def entries():
    return {
        "housing.max_deposit": entry(10_000_000),

        "housing.housing_types": entry(
            ["OFFICETEL", "APARTMENT"]
        ),

        "location.destination": entry({
            "latitude": 37.5,
            "longitude": 127.03,
        }),

        "location.max_commute_minutes": entry(40),

        "housing.rent_limit_won": entry(800_000),
    }


@pytest.fixture
def scope(entries):
    return confirmed_market_scope(entries)


@pytest.fixture
def budget():
    return VerifiedBudget(
        design_id=uuid4(),
        design_version=3,
        calculation_id=uuid4(),
        calculation_version=3,

        result=BudgetLimitResult(
            calculated_rent_limit_won=1_000_000,
            calculated_deposit_limit_won=None,
            raw_monthly_surplus_won=1_000_000,

            effective_monthly_living_expenses_won=(
                1_400_000
            ),

            living_expense_source="DIRECT",
            monthly_shortfall_won=0,
            initial_funding_shortfall_won=None,
            missing_fields=["assets_won"],
            formula_version="2.6",
        ),
    )


@pytest.fixture
def comparison_context(budget, scope):
    return MarketComparisonContext(
        design_id=budget.design_id,
        version=budget.design_version,
        calculation_id=budget.calculation_id,
        calculated_rent_limit_won=1_000_000,
        budget_formula_version="2.6",
        market_scope=scope,
    )


@pytest.fixture
def comparison_result(budget):
    return MarketCompareResponse(
        design_id=budget.design_id,
        version=budget.design_version,
        calculation_id=budget.calculation_id,

        status="OK",
        comparison_status="SHORT",

        monthly_rent_q2_won=1_200_000,
        comparison_rent_won=1_000_000,
        sample_count=50,

        period_start=date(2025, 12, 30),
        period_end=AS_OF_DATE,

        coverage={
            "evaluated_regions": 10,
            "within_regions": 5,
            "unknown_regions": 0,
            "method_version": "test-v1",
        },

        scope_status="COMPLETE",
        data_version="release:1",
        warnings=[],
    )


def test_market_scope_excludes_desired_rent(entries):
    result = confirmed_market_scope(entries)

    assert result is not None

    assert result.max_deposit_won == 10_000_000

    assert result.housing_types == [
        "APARTMENT",
        "OFFICETEL",
    ]

    assert "rent_limit_won" not in result.model_dump()
    assert "desired_rent_won" not in result.model_dump()


@pytest.mark.parametrize(
    "key",
    [
        "housing.max_deposit",
        "housing.housing_types",
        "location.destination",
        "location.max_commute_minutes",
    ],
)
def test_market_scope_requires_confirmed_conditions(
    entries,
    key,
):
    entries[key]["status"] = "SUGGESTED"

    assert confirmed_market_scope(entries) is None


def test_optional_area_requires_confirmation(entries):
    entries["housing.min_area_m2"] = entry(
        20.0,
        "SUGGESTED",
    )

    result = confirmed_market_scope(entries)

    assert result.min_area_m2 is None


def test_desired_rent_change_keeps_market_scope(entries):
    before = confirmed_market_scope(entries)

    entries["housing.rent_limit_won"] = entry(
        1_200_000
    )

    after = confirmed_market_scope(entries)

    assert before == after


def test_housing_type_order_does_not_change_scope(scope):
    reversed_scope = scope.model_copy(
        update={
            "housing_types": list(
                reversed(scope.housing_types)
            )
        }
    )

    assert scopes_match(scope, reversed_scope)


def test_missing_provider_does_not_query_market(
    budget,
    scope,
):
    db = Mock()

    result = load_verified_market(
        db,
        uuid4(),
        budget,
        scope,
        provider=None,
        min_sample_count=30,
        as_of_date=AS_OF_DATE,
    )

    assert result is None
    db.scalar.assert_not_called()


@pytest.mark.parametrize(
    "sample_count",
    [None, 0, -1, True],
)
def test_unconfigured_sample_policy_is_not_used(
    budget,
    scope,
    sample_count,
):
    db = Mock()

    result = load_verified_market(
        db,
        uuid4(),
        budget,
        scope,
        provider=Mock(),
        min_sample_count=sample_count,
        as_of_date=AS_OF_DATE,
    )

    assert result is None
    db.scalar.assert_not_called()


def test_old_budget_version_cannot_compare_market(
    budget,
    scope,
):
    from dataclasses import replace

    outdated = replace(
        budget,
        design_version=4,
    )

    db = Mock()

    result = load_verified_market(
        db,
        uuid4(),
        outdated,
        scope,
        provider=Mock(),
        min_sample_count=30,
        as_of_date=AS_OF_DATE,
    )

    assert result is None
    db.scalar.assert_not_called()


def test_verified_market_result(
    monkeypatch,
    budget,
    scope,
    comparison_context,
    comparison_result,
):
    monkeypatch.setattr(
        market_evidence,
        "load_comparison_context",
        Mock(return_value=comparison_context),
    )

    compare = Mock(
        return_value=comparison_result
    )

    monkeypatch.setattr(
        market_evidence,
        "compare_member_budget",
        compare,
    )

    result = load_verified_market(
        Mock(),
        uuid4(),
        budget,
        scope,
        provider=Mock(),
        min_sample_count=30,
        as_of_date=AS_OF_DATE,
    )

    assert result is not None
    assert result.is_ready

    assert result.result.comparison_status == "SHORT"
    assert result.result.monthly_rent_q2_won == 1_200_000

    compare.assert_called_once()


def test_mismatched_scope_is_not_compared(
    monkeypatch,
    budget,
    scope,
    comparison_context,
):
    monkeypatch.setattr(
        market_evidence,
        "load_comparison_context",
        Mock(return_value=comparison_context),
    )

    compare = Mock()

    monkeypatch.setattr(
        market_evidence,
        "compare_member_budget",
        compare,
    )

    changed_scope = scope.model_copy(
        update={
            "max_deposit_won": 20_000_000,
        }
    )

    result = load_verified_market(
        Mock(),
        uuid4(),
        budget,
        changed_scope,
        provider=Mock(),
        min_sample_count=30,
        as_of_date=AS_OF_DATE,
    )

    assert result is None
    compare.assert_not_called()


@pytest.mark.parametrize(
    "status",
    ["PARTIAL", "NO_DATA"],
)
def test_incomplete_market_is_not_ready(
    comparison_context,
    comparison_result,
    status,
):
    result = comparison_result.model_copy(
        update={
            "status": status,
            "comparison_status": None,
            "monthly_rent_q2_won": None,
        }
    )

    evidence = market_evidence.VerifiedMarket(
        context=comparison_context,
        result=result,
    )

    assert not evidence.is_ready


def test_market_release_change_is_rejected(
    monkeypatch,
    comparison_context,
    comparison_result,
):
    monkeypatch.setattr(
        market_evidence,
        "load_comparison_context",
        Mock(return_value=comparison_context),
    )

    monkeypatch.setattr(
        market_evidence,
        "load_active_release_id",
        Mock(return_value=2),
    )

    evidence = market_evidence.VerifiedMarket(
        context=comparison_context,
        result=comparison_result,
    )

    with pytest.raises(ApiError) as error:
        verify_market_is_current(
            Mock(),
            uuid4(),
            evidence,
            as_of_date=AS_OF_DATE,
        )

    assert error.value.status == 409

    assert error.value.code == (
        "MARKET_RELEASE_CHANGED"
    )

