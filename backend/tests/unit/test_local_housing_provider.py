from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from backend.app.modules.recommendations import local_housing_provider as module
from backend.app.modules.recommendations.data_contract import RecommendationDataRequest
from backend.app.modules.recommendations.housing_aggregation import HousingSamplePolicy
from backend.app.modules.recommendations.local_housing_provider import LocalParquetHousingProvider
from backend.app.modules.recommendations.mapped_trade_repository import MappedRentTrade
from backend.app.modules.recommendations.parquet_provider import MappedParquetBinding, PinnedParquet

VERSION = "test-data-v1"
EDITION = date(2026, 10, 30)
START = date(2025, 12, 1)
END = date(2026, 11, 30)
DONG_A = "1168051000"
DONG_B = "1168052000"


@pytest.fixture
def request_data():
    return RecommendationDataRequest(
        housing={
            "max_deposit": 10_000_000,
            "housing_types": ["OFFICETEL"],
            "rent_limit_won": 700_000,
        },
        data_version=VERSION,
        period_start=START,
        period_end=END,
    )


@pytest.fixture
def provider_context(monkeypatch):
    """실제 파일 대신 합성 데이터와 Mock 조회를 사용한다."""

    def source(name):
        return PinnedParquet(Path(name), "0" * 64)

    binding = MappedParquetBinding(
        ledger=source("ledger.parquet"),
        assignments=source("assignments.parquet"),
        price_samples=source("samples.parquet"),
        data_version=VERSION,
    )

    provider = LocalParquetHousingProvider(
        binding=binding,
        master=source("master.parquet"),
        policy=HousingSamplePolicy(
            include_estimated=False,
            include_unknown_cancellation=False,
            min_sample_count=30,
        ),
        period_start=START,
        period_end=END,
        geography_reference_date=EDITION,
        expected_region_count=2,
    )

    master_rows = [
        {
            "admin_dong_id": DONG_A,
            "eup_myeon_dong_name": "테스트 행정동 A",
            "reference_date": EDITION,
        },
        {
            "admin_dong_id": DONG_B,
            "eup_myeon_dong_name": "테스트 행정동 B",
            "reference_date": EDITION,
        },
    ]
    assignment_rows = [{"geography_reference_date": EDITION}]

    trades = [
        MappedRentTrade(
            record_id=f"test-{i}",
            sigungu_code="11680",
            admin_dong_id=DONG_A,
            assignment_quality="CONFIRMED",
            housing_type="OFFICETEL",
            contract_date=date(2026, 11, 15),
            deposit_won=5_000_000,
            monthly_rent_won=600_000,
            exclusive_area=Decimal("25"),
            cancellation_status="NOT_CANCELLED",
            parcel_key=None,
            data_version=VERSION,
        )
        for i in range(30)
    ]

    def read_rows(source, columns):
        if source == provider.master:
            return iter(master_rows)
        if source == provider.binding.assignments:
            return iter(assignment_rows)
        raise AssertionError("Unexpected source")

    monkeypatch.setattr(PinnedParquet, "verify", lambda self: None)
    monkeypatch.setattr(module, "read_parquet_rows", read_rows)
    monkeypatch.setattr(
        module, "iter_mapped_parquet_trades",
        lambda binding: iter(trades),
    )

    return provider, master_rows, assignment_rows, trades


def test_load_housing_analysis(provider_context, request_data):
    provider, _, _, _ = provider_context
    result = provider.load_housing_analysis(request_data)

    assert len(result.aggregation.batch.candidates) == 2
    assert result.expansion_required == (DONG_B,)
    assert result.geography_reference_date == EDITION

    candidate = result.aggregation.batch.candidates[0]
    assert candidate.data_status == "AVAILABLE"
    assert candidate.housing_sample.sample_count == 30
    assert candidate.housing_sample.matching_count == 30


def test_provider_interface(provider_context, request_data):
    provider, _, _, _ = provider_context
    batch = provider.load_housing_candidates(request_data)

    assert batch.data_version == VERSION
    assert len(batch.candidates) == 2


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("data_version", "other-version", "data version mismatch"),
        ("period_start", date(2026, 1, 1), "period mismatch"),
        ("period_end", date(2026, 11, 29), "period mismatch"),
    ],
)
def test_request_mismatch(provider_context, request_data, field, value, error):
    provider, _, _, _ = provider_context
    setattr(request_data, field, value)

    with pytest.raises(ValueError, match=error):
        provider.load_housing_candidates(request_data)


def test_duplicate_master_dong(provider_context, request_data):
    provider, master, _, _ = provider_context
    master.append(master[0].copy())

    with pytest.raises(ValueError, match="Duplicate administrative dong"):
        provider.load_housing_candidates(request_data)


def test_master_edition_mismatch(provider_context, request_data):
    provider, master, _, _ = provider_context
    master[0]["reference_date"] = date(2026, 9, 30)

    with pytest.raises(ValueError, match="Master geography edition mismatch"):
        provider.load_housing_candidates(request_data)


def test_master_coverage_mismatch(provider_context, request_data):
    provider, master, _, _ = provider_context
    master.pop()

    with pytest.raises(ValueError, match="master coverage mismatch"):
        provider.load_housing_candidates(request_data)


@pytest.mark.parametrize("edition", [None, date(2026, 9, 30)])
def test_assignment_edition_mismatch(provider_context, request_data, edition):
    provider, _, assignments, _ = provider_context
    assignments[0]["geography_reference_date"] = edition

    with pytest.raises(ValueError, match="Assignment geography edition mismatch"):
        provider.load_housing_candidates(request_data)


def test_empty_assignment_edition(provider_context, request_data):
    provider, _, assignments, _ = provider_context
    assignments.clear()

    with pytest.raises(ValueError, match="Assignment geography edition mismatch"):
        provider.load_housing_candidates(request_data)


def test_invalid_provider_period(provider_context):
    provider, _, _, _ = provider_context

    with pytest.raises(ValueError, match="Invalid provider period"):
        replace(provider, period_start=date(2027, 1, 1))


def test_unverified_samples_are_not_used_for_expansion(provider_context, request_data):
    provider, _, _, trades = provider_context
    for trade in trades:
        trade.cancellation_status = None

    result = provider.load_housing_analysis(request_data)
    candidate = result.aggregation.batch.candidates[0]

    assert candidate.data_status == "NOT_VERIFIED"
    assert candidate.housing_sample is None
    assert DONG_A not in result.expansion_required


def test_late_iteration_failure_blocks_result(
    provider_context, request_data, monkeypatch
):
    provider, _, _, trades = provider_context

    def broken_iterator(binding):
        yield from trades
        raise ValueError("Final hash verification failed")

    monkeypatch.setattr(module, "iter_mapped_parquet_trades", broken_iterator)

    with pytest.raises(ValueError, match="Final hash verification failed"):
        provider.load_housing_candidates(request_data)


def test_invalid_master_name(provider_context, request_data):
    provider, master, _, _ = provider_context
    master[0]["eup_myeon_dong_name"] = ""

    with pytest.raises(ValueError, match="Invalid administrative dong name"):
        provider.load_housing_candidates(request_data)