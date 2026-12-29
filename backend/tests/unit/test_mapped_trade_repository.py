
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.modules.recommendations.mapped_trade_repository import (
    build_mapped_trade,
    join_mapped_monthly_trades,
    normalize_assignment_quality,
)


@pytest.fixture
def ledger():
    """테스트 전용 실거래 원장."""

    return {
        "record_id": "test-trade-001",
        "sigungu_code": "11680",
        "housing_type": "OFFICETEL",
        "rent_type": "MONTHLY_RENT",
        "contract_type": "NEW",
        "contract_date": date(2026, 11, 15),
        "deposit_won": 10_000_000,
        "monthly_rent_won": 600_000,
        "exclusive_area": Decimal("25.5000"),
        "gross_floor_area": Decimal("40.0000"),
        "cancellation_status": "NOT_CANCELLED",
        "quality_status": "PASS",
    }


@pytest.fixture
def assignment():
    """테스트 전용 최종 행정동 매핑 결과."""

    return {
        "record_id": "test-trade-001",
        "sigungu_code": "11680",
        "admin_dong_id": "1168051000",
        "housing_type": "OFFICETEL",
        "rent_type": "MONTHLY_RENT",
        "period": "2026-11",
        "deposit_won": 10_000_000,
        "monthly_rent_won": 600_000,
        "cancellation_status": "NOT_CANCELLED",
        "admin_quality": None,
        "parcel_key": "test-parcel",
        "data_version": "test-mapped-v1",
    }


@pytest.mark.parametrize(
    ("dong", "source", "expected"),
    [
        (
            "1168051000",
            None,
            "CONFIRMED",
        ),
        (
            "1168051000",
            "Estimated",
            "ESTIMATED",
        ),
        (
            None,
            "Unverified",
            "UNVERIFIED",
        ),
    ],
)
def test_normalize_assignment_quality(
    dong,
    source,
    expected,
):
    assert normalize_assignment_quality(
        dong,
        source,
    ) == expected


@pytest.mark.parametrize(
    ("dong", "quality"),
    [
        (None, None),
        (None, "Estimated"),
        ("1168051000", "Unverified"),
        ("1168051000", "UNKNOWN"),
    ],
)
def test_invalid_assignment_quality(
    dong,
    quality,
):
    with pytest.raises(ValueError):
        normalize_assignment_quality(
            dong,
            quality,
        )


def test_build_mapped_trade(
    ledger,
    assignment,
):
    trade = build_mapped_trade(
        ledger,
        assignment,
    )

    assert trade.record_id == ledger["record_id"]
    assert trade.admin_dong_id == "1168051000"
    assert trade.assignment_quality == "CONFIRMED"

    assert trade.exclusive_area == Decimal("25.5000")

    assert trade.data_version == "test-mapped-v1"


def test_gross_floor_area_is_not_exclusive_area(
    ledger,
    assignment,
):
    ledger["housing_type"] = "DETACHED"
    assignment["housing_type"] = "DETACHED"

    ledger["exclusive_area"] = None
    ledger["gross_floor_area"] = Decimal("100.0000")

    trade = build_mapped_trade(
        ledger,
        assignment,
    )

    assert trade.exclusive_area is None


def test_unverified_assignment_is_preserved(
    ledger,
    assignment,
):
    assignment["admin_dong_id"] = None
    assignment["admin_quality"] = "Unverified"

    trade = build_mapped_trade(
        ledger,
        assignment,
    )

    assert trade.admin_dong_id is None
    assert trade.assignment_quality == "UNVERIFIED"


def test_unknown_cancellation_is_preserved(
    ledger,
    assignment,
):
    ledger["cancellation_status"] = None
    assignment["cancellation_status"] = None

    trade = build_mapped_trade(
        ledger,
        assignment,
    )

    assert trade.cancellation_status is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("record_id", "other-record"),
        ("housing_type", "APARTMENT"),
        ("deposit_won", 20_000_000),
        ("monthly_rent_won", 900_000),
        ("period", "2026-10"),
        ("cancellation_status", "CANCELLED"),
    ],
)
def test_source_pair_mismatch(
    ledger,
    assignment,
    field,
    value,
):
    assignment[field] = value

    with pytest.raises(ValueError):
        build_mapped_trade(
            ledger,
            assignment,
        )


def test_renewal_contract_is_rejected(
    ledger,
    assignment,
):
    ledger["contract_type"] = "RENEWAL"

    with pytest.raises(
        ValueError,
        match="Non-new contract",
    ):
        build_mapped_trade(
            ledger,
            assignment,
        )


def test_cancelled_transaction_is_rejected(
    ledger,
    assignment,
):
    ledger["cancellation_status"] = "CANCELLED"
    assignment["cancellation_status"] = "CANCELLED"

    with pytest.raises(
        ValueError,
        match="Cancelled transaction",
    ):
        build_mapped_trade(
            ledger,
            assignment,
        )


def test_failed_source_quality_is_rejected(
    ledger,
    assignment,
):
    ledger["quality_status"] = "FAIL"

    with pytest.raises(
        ValueError,
        match="Invalid transaction source quality",
    ):
        build_mapped_trade(
            ledger,
            assignment,
        )


def test_district_mismatch_is_rejected(
    ledger,
    assignment,
):
    assignment["admin_dong_id"] = "1162052500"

    with pytest.raises(ValidationError):
        build_mapped_trade(
            ledger,
            assignment,
        )


def test_join_mapped_monthly_trades(
    ledger,
    assignment,
):
    results = list(
        join_mapped_monthly_trades(
            [ledger],
            [assignment],
            data_version="test-mapped-v1",
        )
    )

    assert len(results) == 1

    assert results[0].record_id == "test-trade-001"


def test_jeonse_is_excluded(
    ledger,
    assignment,
):
    ledger["rent_type"] = "JEONSE"
    assignment["rent_type"] = "JEONSE"

    results = list(
        join_mapped_monthly_trades(
            [ledger],
            [assignment],
            data_version="test-mapped-v1",
        )
    )

    assert results == []


def test_duplicate_assignment_is_rejected(
    ledger,
    assignment,
):
    with pytest.raises(
        ValueError,
        match="Duplicate assignment record",
    ):
        list(
            join_mapped_monthly_trades(
                [ledger],
                [assignment, assignment],
                data_version="test-mapped-v1",
            )
        )


def test_duplicate_ledger_is_rejected(
    ledger,
    assignment,
):
    with pytest.raises(
        ValueError,
        match="Duplicate ledger record",
    ):
        list(
            join_mapped_monthly_trades(
                [ledger, ledger],
                [assignment],
                data_version="test-mapped-v1",
            )
        )


def test_missing_ledger_is_rejected(
    assignment,
):
    with pytest.raises(
        ValueError,
        match="Assignment records missing",
    ):
        list(
            join_mapped_monthly_trades(
                [],
                [assignment],
                data_version="test-mapped-v1",
            )
        )


def test_version_mismatch_is_rejected(
    ledger,
    assignment,
):
    with pytest.raises(
        ValueError,
        match="Assignment data version mismatch",
    ):
        list(
            join_mapped_monthly_trades(
                [ledger],
                [assignment],
                data_version="test-other-version",
            )
        )


def test_unselected_ledger_row_is_ignored(
    ledger,
    assignment,
):
    extra = {
        **ledger,
        "record_id": "test-excluded-trade",
        "contract_type": "RENEWAL",
    }

    results = list(
        join_mapped_monthly_trades(
            [ledger, extra],
            [assignment],
            data_version="test-mapped-v1",
        )
    )

    assert len(results) == 1
