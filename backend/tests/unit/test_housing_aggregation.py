
from datetime import date
from decimal import Decimal

import pytest

from backend.app.modules.recommendations.data_contract import (
    RecommendationDataRequest,
)
from backend.app.modules.recommendations.housing_aggregation import (
    HousingSamplePolicy,
    aggregate_local_housing,
)
from backend.app.modules.recommendations.mapped_trade_repository import (
    MappedRentTrade,
)


DONG = "1168051000"
OTHER_DONG = "1168052000"

REGIONS = {
    DONG: "테스트 행정동 A",
    OTHER_DONG: "테스트 행정동 B",
}


@pytest.fixture
def request_data():
    return RecommendationDataRequest(
        housing={
            "min_deposit": 0,
            "max_deposit": 10_000_000,
            "housing_types": ["OFFICETEL"],
            "min_area_m2": 15.0,
            "max_area_m2": 30.0,
            "rent_limit_won": 700_000,
        },
        data_version="test-data-v1",
        period_start=date(2025, 12, 1),
        period_end=date(2026, 11, 30),
    )


@pytest.fixture
def policy():
    return HousingSamplePolicy(
        include_estimated=False,
        include_unknown_cancellation=False,
        min_sample_count=30,
    )


def trade(record_id, **overrides):
    payload = {
        "record_id": record_id,
        "sigungu_code": "11680",
        "admin_dong_id": DONG,
        "assignment_quality": "CONFIRMED",
        "housing_type": "OFFICETEL",
        "contract_date": date(2026, 11, 15),
        "deposit_won": 5_000_000,
        "monthly_rent_won": 600_000,
        "exclusive_area": Decimal("25.0"),
        "cancellation_status": "NOT_CANCELLED",
        "parcel_key": "test-parcel",
        "data_version": "test-data-v1",
    }

    payload.update(overrides)

    return MappedRentTrade.model_validate(
        payload
    )


def aggregate(
    rows,
    request_data,
    policy,
):
    return aggregate_local_housing(
        rows,
        REGIONS,
        request_data,
        policy=policy,
    )


def test_over_budget_trades_remain_in_denominator(
    request_data,
    policy,
):
    rows = [
        trade("within"),
        trade(
            "deposit-over",
            deposit_won=20_000_000,
        ),
        trade(
            "rent-over",
            monthly_rent_won=900_000,
        ),
    ]

    result = aggregate(
        rows,
        request_data,
        policy,
    )

    sample = result.batch.candidates[0].housing_sample

    assert sample.sample_count == 3
    assert sample.matching_count == 1


def test_budget_boundary_is_inclusive(
    request_data,
    policy,
):
    result = aggregate(
        [
            trade(
                "boundary",
                deposit_won=10_000_000,
                monthly_rent_won=700_000,
            ),
        ],
        request_data,
        policy,
    )

    assert (
        result.batch.candidates[0]
        .housing_sample.matching_count
        == 1
    )


def test_housing_type_and_period_filter(
    request_data,
    policy,
):
    rows = [
        trade("valid"),
        trade(
            "wrong-type",
            housing_type="APARTMENT",
        ),
        trade(
            "old",
            contract_date=date(2025, 11, 30),
        ),
        trade(
            "future",
            contract_date=date(2026, 12, 1),
        ),
    ]

    result = aggregate(
        rows,
        request_data,
        policy,
    )

    assert (
        result.batch.candidates[0]
        .housing_sample.sample_count
        == 1
    )


def test_area_missing_and_outside_are_separated(
    request_data,
    policy,
):
    rows = [
        trade("valid"),
        trade(
            "missing",
            exclusive_area=None,
        ),
        trade(
            "too-small",
            exclusive_area=Decimal("10"),
        ),
        trade(
            "too-large",
            exclusive_area=Decimal("40"),
        ),
    ]

    result = aggregate(
        rows,
        request_data,
        policy,
    )

    audit = result.audit_by_dong[DONG]

    assert audit["sample_count"] == 1
    assert audit["area_missing"] == 1
    assert audit["area_outside"] == 2


def test_missing_area_allowed_without_area_condition(
    request_data,
    policy,
):
    request_data.housing.min_area_m2 = None
    request_data.housing.max_area_m2 = None

    result = aggregate(
        [
            trade(
                "missing",
                exclusive_area=None,
            ),
        ],
        request_data,
        policy,
    )

    assert (
        result.batch.candidates[0]
        .housing_sample.sample_count
        == 1
    )


def test_area_boundary_is_inclusive(
    request_data,
    policy,
):
    result = aggregate(
        [
            trade(
                "min",
                exclusive_area=Decimal("15"),
            ),
            trade(
                "max",
                exclusive_area=Decimal("30"),
            ),
        ],
        request_data,
        policy,
    )

    assert (
        result.batch.candidates[0]
        .housing_sample.sample_count
        == 2
    )


def test_unassigned_trade_is_counted_separately(
    request_data,
    policy,
):
    result = aggregate(
        [
            trade(
                "unassigned",
                admin_dong_id=None,
                assignment_quality="UNVERIFIED",
            ),
        ],
        request_data,
        policy,
    )

    assert result.unassigned_count == 1

    assert (
        result.batch.candidates[0]
        .housing_sample.sample_count
        == 0
    )


@pytest.mark.parametrize(
    "include_estimated",
    [False, True],
)
def test_estimated_assignment_policy(
    request_data,
    policy,
    include_estimated,
):
    policy.include_estimated = include_estimated

    result = aggregate(
        [
            trade(
                "estimated",
                assignment_quality="ESTIMATED",
            ),
        ],
        request_data,
        policy,
    )

    candidate = result.batch.candidates[0]

    if include_estimated:
        assert candidate.housing_sample.sample_count == 1

        assert (
            result.audit_by_dong[DONG]
            ["estimated_included"]
            == 1
        )

    else:
        assert candidate.data_status == "NOT_VERIFIED"
        assert candidate.housing_sample is None


@pytest.mark.parametrize(
    "include_unknown",
    [False, True],
)
def test_unknown_cancellation_policy(
    request_data,
    policy,
    include_unknown,
):
    policy.include_unknown_cancellation = include_unknown

    result = aggregate(
        [
            trade(
                "unknown",
                cancellation_status=None,
            ),
        ],
        request_data,
        policy,
    )

    candidate = result.batch.candidates[0]

    if include_unknown:
        assert candidate.housing_sample.sample_count == 1

        assert (
            result.audit_by_dong[DONG]
            ["unknown_cancellation_included"]
            == 1
        )

    else:
        assert candidate.data_status == "NOT_VERIFIED"
        assert candidate.housing_sample is None


def test_cancelled_trade_is_excluded(
    request_data,
    policy,
):
    result = aggregate(
        [
            trade(
                "cancelled",
                cancellation_status="CANCELLED",
            ),
        ],
        request_data,
        policy,
    )

    assert (
        result.audit_by_dong[DONG]
        ["cancelled_excluded"]
        == 1
    )

    assert (
        result.batch.candidates[0]
        .housing_sample.sample_count
        == 0
    )


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (0, "INSUFFICIENT_SAMPLE"),
        (29, "INSUFFICIENT_SAMPLE"),
        (30, "AVAILABLE"),
        (31, "AVAILABLE"),
    ],
)
def test_minimum_sample_boundary(
    request_data,
    policy,
    count,
    expected,
):
    rows = [
        trade(f"record-{i}")
        for i in range(count)
    ]

    result = aggregate(
        rows,
        request_data,
        policy,
    )

    assert (
        result.batch.candidates[0].data_status
        == expected
    )


def test_empty_region_is_preserved(
    request_data,
    policy,
):
    result = aggregate(
        [trade("valid")],
        request_data,
        policy,
    )

    assert len(result.batch.candidates) == 2

    candidate = result.batch.candidates[1]

    assert candidate.admin_dong_id == OTHER_DONG
    assert candidate.housing_sample.sample_count == 0


def test_duplicate_transaction_rejected(
    request_data,
    policy,
):
    with pytest.raises(
        ValueError,
        match="Duplicate transaction record",
    ):
        aggregate(
            [
                trade("duplicate"),
                trade("duplicate"),
            ],
            request_data,
            policy,
        )


def test_data_version_mismatch(
    request_data,
    policy,
):
    with pytest.raises(
        ValueError,
        match="Transaction data version mismatch",
    ):
        aggregate(
            [
                trade(
                    "wrong-version",
                    data_version="test-data-v2",
                ),
            ],
            request_data,
            policy,
        )


def test_unknown_dong_is_rejected(
    request_data,
    policy,
):
    with pytest.raises(
        ValueError,
        match="Transaction dong missing from master",
    ):
        aggregate(
            [
                trade(
                    "unknown-dong",
                    admin_dong_id="1168099999",
                ),
            ],
            request_data,
            policy,
        )


def test_invalid_cancellation_status(
    request_data,
    policy,
):
    with pytest.raises(
        ValueError,
        match="Invalid cancellation status",
    ):
        aggregate(
            [
                trade(
                    "invalid-status",
                    cancellation_status="INVALID",
                ),
            ],
            request_data,
            policy,
        )
