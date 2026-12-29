
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.app.api.errors import ApiError
from backend.app.modules.designs.models import (
    Design,
    DesignCalculation,
)
from backend.app.modules.market_comparison import repository
from backend.app.modules.market_comparison.schemas import (
    MarketCompareRequest,
)
from backend.app.modules.market_comparison.scope import (
    build_market_scope,
)


@pytest.fixture
def draft():
    return Design(
        design_id=uuid4(),
        user_id=uuid4(),
        version=5,
        calculation_stale=True,
        housing={
            "housing_types": [
                "APARTMENT",
                "OFFICETEL",
                "APARTMENT",
            ],
            "min_deposit": 2_000_000,
            "max_deposit": 10_000_000,
            "rent_limit_won": 500_000,
            "min_area_m2": 15.0,
            "max_area_m2": 30.0,
        },
        location={
            "region_selections": [
                {
                    "region_level": "SIGUNGU",
                    "region_code": "11620",
                }
            ],
            "destination": {
                "latitude": 37.5,
                "longitude": 127.03,
            },
            "max_commute_minutes": 40,
        },
    )


@pytest.fixture
def comparison(draft, monkeypatch):
    db = Mock(spec=Session)

    request = MarketCompareRequest(
        version=draft.version,
        calculation_id=uuid4(),
    )

    snapshot = DesignCalculation(
        design_id=draft.design_id,
        draft_version=draft.version,
        calculation_id=request.calculation_id,
        input={"mode": "LIMITS"},
        calculation={
            "calculated_rent_limit_won": 600_000,
            "calculated_deposit_limit_won": None,
            "raw_monthly_surplus_won": 600_000,
            "effective_monthly_living_expenses_won": 1_400_000,
            "living_expense_source": "DIRECT",
            "monthly_shortfall_won": 0,
            "initial_funding_shortfall_won": None,
            "missing_fields": [
                "assets_won",
                "initial_cost_won",
                "emergency_reserve_won",
            ],
            "formula_version": "2.6",
        },
    )

    owned_design = Mock(return_value=draft)

    monkeypatch.setattr(
        repository,
        "find_owned_design",
        owned_design,
    )

    db.get.return_value = snapshot

    return db, request, snapshot, owned_design


def test_scope_excludes_price_floor_desired_rent_and_preferred_region(
    draft,
):
    scope = build_market_scope(draft).model_dump(mode="json")

    assert scope == {
        "housing_types": [
            "APARTMENT",
            "OFFICETEL",
        ],
        "max_deposit_won": 10_000_000,
        "min_area_m2": 15.0,
        "max_area_m2": 30.0,
        "destination": {
            "lat": 37.5,
            "lon": 127.03,
        },
        "max_commute_minutes": 40,
    }


def test_scope_does_not_require_desired_rent(draft):
    first = build_market_scope(draft)

    draft.housing = {
        **draft.housing,
        "rent_limit_won": None,
    }

    assert build_market_scope(draft) == first


@pytest.mark.parametrize(
    "location",
    [
        {},
        {"max_commute_minutes": 40},
    ],
)
def test_scope_requires_commute_destination(draft, location):
    draft.location = location

    with pytest.raises(ApiError) as error:
        build_market_scope(draft)

    assert error.value.code == "INCOMPLETE_DESIGN"


def test_scope_rejects_reversed_area_range(draft):
    draft.housing = {
        **draft.housing,
        "min_area_m2": 40.0,
    }

    with pytest.raises(ApiError) as error:
        build_market_scope(draft)

    assert error.value.code == "INVALID_MARKET_SCOPE"


def test_compare_request_rejects_client_supplied_budget():
    with pytest.raises(ValidationError):
        MarketCompareRequest(
            version=1,
            calculation_id=uuid4(),
            calculated_rent_limit_won=1,
        )


@pytest.mark.parametrize(
    "rent_limit",
    [600_000, 0, None],
)
def test_context_uses_saved_budget_without_mutation(
    draft,
    comparison,
    rent_limit,
):
    db, request, snapshot, owned_design = comparison

    snapshot.calculation = {
        **snapshot.calculation,
        "calculated_rent_limit_won": rent_limit,
    }

    result = repository.load_comparison_context(
        db,
        draft.user_id,
        draft.design_id,
        request,
    )

    assert result.calculated_rent_limit_won == rent_limit
    assert result.budget_formula_version == "2.6"
    assert result.calculation_id == request.calculation_id

    owned_design.assert_called_once_with(
        db,
        draft.user_id,
        draft.design_id,
    )

    db.get.assert_called_once_with(
        DesignCalculation,
        (draft.design_id, draft.version),
    )

    db.commit.assert_not_called()
    db.add.assert_not_called()

    assert draft.calculation_stale is True


@pytest.mark.parametrize(
    "condition, status, code",
    [
        ("foreign", 404, "DESIGN_NOT_FOUND"),
        ("stale_version", 409, "VERSION_CONFLICT"),
        ("stale_calculation", 409, "VERSION_CONFLICT"),
        ("missing_calculation", 422, "INCOMPLETE_DESIGN"),
        ("final_mode", 422, "INCOMPLETE_DESIGN"),
        ("invalid_snapshot", 500, "INVALID_BUDGET_SNAPSHOT"),
    ],
)
def test_context_rejects_invalid_snapshot_or_access(
    draft,
    comparison,
    condition,
    status,
    code,
):
    db, request, snapshot, owned_design = comparison

    if condition == "foreign":
        owned_design.return_value = None

    elif condition == "stale_version":
        request = request.model_copy(
            update={"version": draft.version - 1}
        )

    elif condition == "stale_calculation":
        request = request.model_copy(
            update={"calculation_id": uuid4()}
        )

    elif condition == "missing_calculation":
        db.get.return_value = None

    elif condition == "final_mode":
        snapshot.input = {"mode": "FINAL"}

    else:
        snapshot.calculation = {}

    with pytest.raises(ApiError) as error:
        repository.load_comparison_context(
            db,
            draft.user_id,
            draft.design_id,
            request,
        )

    assert (error.value.status, error.value.code) == (
        status,
        code,
    )

    if condition in {"foreign", "stale_version"}:
        db.get.assert_not_called()

    db.commit.assert_not_called()
