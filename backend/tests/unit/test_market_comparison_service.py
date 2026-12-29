
from datetime import date
from unittest.mock import Mock
from uuid import uuid4

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from backend.app.api.dependencies import (
    get_current_user,
    get_db_session,
)

from backend.app.api.errors import (
    ApiError,
    register_error_handlers,
)

from backend.app.api.router import router

from backend.app.modules.market_comparison import service

from backend.app.modules.market_comparison.repository import (
    MarketComparisonContext,
)

from backend.app.modules.market_comparison.schemas import (
    MarketCompareRequest,
    MarketCoordinate,
    MarketScope,
)

from backend.app.modules.market_comparison.trade_repository import (
    RentBin,
    TradeBatch,
    TradeGroup,
)


@pytest.fixture
def setup(monkeypatch):
    db = Mock(spec=Session)

    owner_id = uuid4()
    design_id = uuid4()

    body = MarketCompareRequest(
        version=5,
        calculation_id=uuid4(),
    )

    scope = MarketScope(
        housing_types=["OFFICETEL"],
        max_deposit_won=10_000_000,
        min_area_m2=None,
        max_area_m2=None,
        destination=MarketCoordinate(
            lat=37.5,
            lon=127.03,
        ),
        max_commute_minutes=40,
    )

    context = MarketComparisonContext(
        design_id=design_id,
        version=body.version,
        calculation_id=body.calculation_id,
        calculated_rent_limit_won=600_000,
        budget_formula_version="2.6",
        market_scope=scope,
    )

    batch = TradeBatch(
        release_id=1,
        period_start=date(2025, 12, 1),
        period_end=date(2026, 11, 30),
        groups=(
            TradeGroup(
                "1168051000",
                "CONFIRMED",
                50,
                0,
                0,
            ),
        ),
    )

    provider = Mock()

    provider.evaluate.return_value = {
        "minutes_by_dong": {
            "1168051000": 30,
        },
        "method_version": "test-v1",
        "data_version": "release:1",
    }

    monkeypatch.setattr(
        service,
        "load_comparison_context",
        Mock(return_value=context),
    )

    monkeypatch.setattr(
        service,
        "load_trade_groups",
        Mock(return_value=batch),
    )

    monkeypatch.setattr(
        service,
        "load_rent_histogram",
        Mock(
            return_value=(
                RentBin(750_000, 50),
            )
        ),
    )

    monkeypatch.setattr(
        service,
        "load_active_release_id",
        Mock(return_value=1),
    )

    return {
        "db": db,
        "owner_id": owner_id,
        "design_id": design_id,
        "body": body,
        "provider": provider,
        "min_sample_count": 30,
        "as_of_date": date(2026, 11, 30),
    }


def test_compare_member_budget_success(setup):
    result = service.compare_member_budget(**setup)

    assert result.status == "OK"
    assert result.comparison_status == "SHORT"
    assert result.monthly_rent_q2_won == 750_000
    assert result.comparison_rent_won == 600_000
    assert result.sample_count == 50
    assert result.scope_status == "COMPLETE"
    assert result.warnings == []

    setup["db"].commit.assert_not_called()
    setup["db"].expire_all.assert_called_once()


@pytest.mark.parametrize(
    "minimum",
    [None, 0, -1, True, "30"],
)
def test_unconfigured_market_policy(setup, minimum):
    setup["min_sample_count"] = minimum

    with pytest.raises(ApiError) as error:
        service.compare_member_budget(**setup)

    assert error.value.status == 503
    assert error.value.code == "MARKET_POLICY_UNAVAILABLE"

    service.load_trade_groups.assert_not_called()


def test_market_comparison_no_valid_samples(setup):
    service.load_rent_histogram.return_value = ()

    result = service.compare_member_budget(**setup)

    assert result.status == "NO_DATA"
    assert result.sample_count == 0
    assert result.monthly_rent_q2_won is None
    assert result.comparison_status is None

    assert "INSUFFICIENT_SAMPLE" in {
        warning.code
        for warning in result.warnings
    }


def test_market_comparison_insufficient_samples(setup):
    service.load_rent_histogram.return_value = (
        RentBin(750_000, 10),
    )

    result = service.compare_member_budget(**setup)

    assert result.status == "PARTIAL"
    assert result.sample_count == 10
    assert result.comparison_status is None


def test_market_comparison_excludes_unknown_commute(setup):
    setup["provider"].evaluate.return_value = {
        "minutes_by_dong": {},
        "method_version": "test-v1",
        "data_version": "release:1",
    }

    service.load_rent_histogram.return_value = ()

    result = service.compare_member_budget(**setup)

    assert result.status == "NO_DATA"
    assert result.coverage.unknown_regions == 1
    assert result.comparison_status is None

    args = service.load_rent_histogram.call_args.args
    assert args[3] == ()

    assert "COMMUTE_UNKNOWN" in {
        warning.code
        for warning in result.warnings
    }


def test_market_comparison_release_changed(setup):
    service.load_active_release_id.return_value = 2

    with pytest.raises(ApiError) as error:
        service.compare_member_budget(**setup)

    assert error.value.status == 409
    assert error.value.code == "MARKET_RELEASE_CHANGED"


def test_market_comparison_stale_context(setup):
    context = service.load_comparison_context.return_value

    service.load_comparison_context.side_effect = [
        context,
        MarketComparisonContext(
            design_id=context.design_id,
            version=context.version + 1,
            calculation_id=context.calculation_id,
            calculated_rent_limit_won=700_000,
            budget_formula_version="2.6",
            market_scope=context.market_scope,
        ),
    ]

    with pytest.raises(ApiError) as error:
        service.compare_member_budget(**setup)

    assert error.value.status == 409
    assert error.value.code == "VERSION_CONFLICT"


@pytest.fixture
def api_client(setup):
    app = FastAPI()

    register_error_handlers(app)
    app.include_router(router)

    app.state.market_commute_provider = (
        setup["provider"]
    )

    app.state.market_comparison_min_samples = 30

    user = Mock()
    user.user_id = setup["owner_id"]

    app.dependency_overrides[get_current_user] = (
        lambda: user
    )

    app.dependency_overrides[get_db_session] = (
        lambda: setup["db"]
    )

    with TestClient(app) as client:
        yield client


def test_market_comparison_endpoint(api_client, setup):
    path = (
        f"/api/v1/designs/{setup['design_id']}"
        "/budget/compare"
    )

    response = api_client.post(
        path,
        json=setup["body"].model_dump(mode="json"),
    )

    assert response.status_code == 200, response.text

    body = response.json()

    assert body["success"] is True
    assert body["data"]["status"] == "OK"
    assert body["data"]["comparison_status"] == "SHORT"
    assert body["data"]["sample_count"] == 50

    assert body["data"]["calculation_id"] == str(
        setup["body"].calculation_id
    )

    assert response.headers["Cache-Control"] == "no-store"
    assert body["meta"]["request_id"]


def test_market_endpoint_rejects_client_budget(
    api_client,
    setup,
):
    path = (
        f"/api/v1/designs/{setup['design_id']}"
        "/budget/compare"
    )

    response = api_client.post(
        path,
        json={
            **setup["body"].model_dump(mode="json"),
            "calculated_rent_limit_won": 9_999_999,
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == (
        "INVALID_INPUT"
    )

    service.load_comparison_context.assert_not_called()


def test_market_comparison_openapi(api_client):
    schema = api_client.get(
        "/openapi.json"
    ).json()

    endpoint = schema["paths"][
        "/api/v1/designs/{design_id}/budget/compare"
    ]["post"]

    assert endpoint["operationId"] == "compareMemberBudget"

    assert {
        "200",
        "401",
        "404",
        "409",
        "422",
        "500",
        "502",
        "503",
        "504",
    }.issubset(endpoint["responses"])
