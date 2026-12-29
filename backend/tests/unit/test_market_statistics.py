
from datetime import date
from unittest.mock import Mock

import pytest

from backend.app.api.errors import ApiError

from backend.app.modules.market_comparison.schemas import (
    MarketCoordinate,
    MarketScope,
)

from backend.app.modules.market_comparison.trade_repository import (
    RentBin,
    TradeBatch,
    TradeGroup,
)

from backend.app.modules.market_comparison.commute_provider import (
    select_commute_regions,
)

from backend.app.modules.market_comparison.statistics import (
    calculate_market_q2,
    compare_budget_to_market,
)


@pytest.fixture
def scope():
    return MarketScope(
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


@pytest.fixture
def batch():
    return TradeBatch(
        release_id=1,
        period_start=date(2025, 12, 1),
        period_end=date(2026, 11, 30),
        groups=(
            TradeGroup(
                "1168051000", "CONFIRMED", 10, 0, 0
            ),
            TradeGroup(
                "1168051000", "ESTIMATED", 5, 0, 0
            ),
            TradeGroup(
                "1168052100", "CONFIRMED", 20, 0, 0
            ),
            TradeGroup(
                "1168053100", "CONFIRMED", 30, 0, 0
            ),
            TradeGroup(
                None, None, 5, 0, 0
            ),
        ),
    )


def test_commute_region_selection(scope, batch):
    provider = Mock()

    provider.evaluate.return_value = {
        "minutes_by_dong": {
            "1168051000": 40,
            "1168052100": 41,
        },
        "method_version": "test-v1",
        "data_version": "release:1",
    }

    result = select_commute_regions(
        provider,
        scope,
        batch,
    )

    assert result.within_dongs == (
        "1168051000",
    )

    assert result.exceeds_dongs == (
        "1168052100",
    )

    assert result.unknown_dongs == (
        "1168053100",
    )

    assert result.coverage.evaluated_regions == 2
    assert result.coverage.within_regions == 1
    assert result.coverage.unknown_regions == 1
    assert result.scope_status == "PARTIAL"

    provider.evaluate.assert_called_once_with(
        scope.destination,
        (
            "1168051000",
            "1168052100",
            "1168053100",
        ),
        data_version="release:1",
    )


def test_unknown_commute_does_not_include_regions(
    scope,
    batch,
):
    provider = Mock()

    provider.evaluate.return_value = {
        "minutes_by_dong": {},
        "method_version": "test-v1",
        "data_version": "release:1",
    }

    result = select_commute_regions(
        provider,
        scope,
        batch,
    )

    assert result.within_dongs == ()
    assert result.coverage.unknown_regions == 3
    assert result.scope_status == "UNKNOWN"


def test_missing_commute_provider(scope, batch):
    with pytest.raises(ApiError) as error:
        select_commute_regions(
            None,
            scope,
            batch,
        )

    assert error.value.status == 503


@pytest.mark.parametrize(
    "response, expected_code",
    [
        (
            {
                "minutes_by_dong": {
                    "1168051000": -1,
                },
                "method_version": "test-v1",
                "data_version": "release:1",
            },
            "INVALID_COMMUTE_RESPONSE",
        ),
        (
            {
                "minutes_by_dong": {
                    "9999999999": 10,
                },
                "method_version": "test-v1",
                "data_version": "release:1",
            },
            "INVALID_COMMUTE_RESPONSE",
        ),
        (
            {
                "minutes_by_dong": {},
                "method_version": "test-v1",
                "data_version": "release:2",
            },
            "COMMUTE_VERSION_MISMATCH",
        ),
    ],
)
def test_invalid_commute_response(
    scope,
    batch,
    response,
    expected_code,
):
    provider = Mock()
    provider.evaluate.return_value = response

    with pytest.raises(ApiError) as error:
        select_commute_regions(
            provider,
            scope,
            batch,
        )

    assert error.value.status == 502
    assert error.value.code == expected_code


@pytest.mark.parametrize(
    "histogram, expected",
    [
        (
            (),
            None,
        ),
        (
            (
                RentBin(400_000, 1),
                RentBin(600_000, 5),
                RentBin(900_000, 1),
            ),
            600_000,
        ),
        (
            (
                RentBin(400_000, 2),
                RentBin(800_000, 2),
            ),
            600_000,
        ),
        (
            (
                RentBin(800_000, 1),
                RentBin(300_000, 5),
            ),
            300_000,
        ),
        (
            (
                RentBin(500_000, 1),
                RentBin(500_001, 1),
            ),
            500_001,
        ),
    ],
)
def test_calculate_market_q2(
    histogram,
    expected,
):
    assert calculate_market_q2(
        histogram
    ) == expected


@pytest.mark.parametrize(
    "budget, expected",
    [
        (600_000, "SHORT"),
        (750_000, "SUFFICIENT"),
        (900_000, "SUFFICIENT"),
        (0, "SHORT"),
        (None, None),
    ],
)
def test_market_comparison(
    budget,
    expected,
):
    histogram = (
        RentBin(750_000, 50),
    )

    result = compare_budget_to_market(
        histogram,
        budget,
        min_sample_count=30,
    )

    assert result.sample_count == 50
    assert result.monthly_rent_q2_won == 750_000
    assert result.comparison_status == expected


def test_insufficient_market_sample():
    result = compare_budget_to_market(
        (RentBin(750_000, 10),),
        600_000,
        min_sample_count=30,
    )

    assert result.sample_count == 10
    assert result.monthly_rent_q2_won is None
    assert result.comparison_status is None


def test_invalid_rent_histogram():
    with pytest.raises(ValueError):
        calculate_market_q2(
            (RentBin(600_000, -1),)
        )
