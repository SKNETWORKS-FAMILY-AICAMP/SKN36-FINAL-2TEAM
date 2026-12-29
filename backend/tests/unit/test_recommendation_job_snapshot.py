from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from backend.app.api.errors import ApiError
from backend.app.modules.recommendations.fixtures import DATA_VERSION, FORMULA_VERSION
from backend.app.modules.recommendations.housing_aggregation import HousingSamplePolicy
from backend.app.modules.recommendations.job_snapshot import (
    DevelopmentJobProfile, JOB_CONTRACT_VERSION, mapping_fingerprint,
)
from backend.app.modules.recommendations.local_housing_provider import LocalParquetHousingProvider
from backend.app.modules.recommendations.parquet_provider import MappedParquetBinding, PinnedParquet
from backend.app.modules.recommendations.scoring import RankingPolicy
from backend.app.modules.recommendations.service import _recommendation_snapshot


@pytest.fixture
def profile():
    def source(name):
        return PinnedParquet(Path(name), "0" * 64)

    provider = LocalParquetHousingProvider(
        binding=MappedParquetBinding(
            ledger=source("ledger.parquet"),
            assignments=source("assignments.parquet"),
            price_samples=source("samples.parquet"),
            data_version="test-data",
        ),
        master=source("master.parquet"),
        policy=HousingSamplePolicy(
            include_estimated=False,
            include_unknown_cancellation=True,
            min_sample_count=30,
        ),
        period_start=date(2025, 12, 1),
        period_end=date(2026, 11, 30),
        geography_reference_date=date(2026, 10, 30),
        expected_region_count=427,
    )
    return DevelopmentJobProfile(
        housing_provider=provider,
        ranking_policy=RankingPolicy(
            formula_version="test-formula", min_sample_count=30,
            min_dong_matches=10, limit=3,
        ),
        legal_to_admin={"1168010100": frozenset({"1168051000"})},
    )


@pytest.fixture
def revision():
    return {
        "housing": {
            "max_deposit": 10_000_000,
            "rent_limit_won": 700_000,
            "housing_types": ["OFFICETEL"],
        },
        "location": {
            "destination": {"longitude": 127.0, "latitude": 37.5},
            "max_commute_minutes": 40,
        },
    }


@pytest.fixture
def weights():
    return {"housing_cost_weight": 0.5, "commute_weight": 0.5, "facility_weight": 0.0}


def test_legacy_snapshot_unchanged(revision, weights):
    result = _recommendation_snapshot(revision, weights, None)
    assert result["data_version"] == DATA_VERSION
    assert result["formula_version"] == FORMULA_VERSION
    assert "execution_mode" not in result
    assert "source_binding" not in result


def test_development_snapshot(profile, revision, weights):
    result = _recommendation_snapshot(revision, weights, None, development_profile=profile)
    assert result["execution_mode"] == "MOCK"
    assert result["job_contract_version"] == JOB_CONTRACT_VERSION
    assert result["data_version"] == "test-data"
    assert result["formula_version"] == "test-formula"
    assert result["source_binding"]["expected_region_count"] == 427
    profile.validate_snapshot(result)


def test_missing_commute_condition(profile, revision, weights):
    revision["location"]["destination"] = None
    with pytest.raises(ApiError) as exc:
        _recommendation_snapshot(revision, weights, None, development_profile=profile)
    assert exc.value.code == "INVALID_REVISION"


def test_snapshot_has_no_local_paths(profile):
    binding = profile.snapshot_fields()["source_binding"]
    assert "ledger.parquet" not in str(binding)
    assert "master.parquet" not in str(binding)


def test_mapping_fingerprint_order_independent():
    first = {"a": frozenset({"1", "2"}), "b": frozenset({"3"})}
    second = {"b": frozenset({"3"}), "a": frozenset({"2", "1"})}
    assert mapping_fingerprint(first) == mapping_fingerprint(second)


def test_mapping_fingerprint_changes():
    first = {"a": frozenset({"1"})}
    second = {"a": frozenset({"1", "2"})}
    assert mapping_fingerprint(first) != mapping_fingerprint(second)


@pytest.mark.parametrize("field", [
    "execution_mode", "job_contract_version", "data_version", "formula_version",
    "period_start", "period_end", "housing_sample_policy", "ranking_policy", "source_binding",
])
def test_snapshot_binding_mismatch(profile, field):
    snapshot = profile.snapshot_fields()
    snapshot[field] = None
    with pytest.raises(ValueError, match=f"Snapshot binding mismatch: {field}"):
        profile.validate_snapshot(snapshot)


def test_profile_policy_mismatch(profile):
    policy = profile.ranking_policy.model_copy(update={"min_sample_count": 50})
    with pytest.raises(ValueError, match="Housing sample policy mismatch"):
        replace(profile, ranking_policy=policy)


def test_profile_limit_exceeds_api(profile):
    policy = profile.ranking_policy.model_copy(update={"limit": 10})
    with pytest.raises(ValueError, match="Current API supports"):
        replace(profile, ranking_policy=policy)


def test_fixture_profile_rejected(profile):
    provider = replace(
        profile.housing_provider,
        binding=replace(profile.housing_provider.binding, data_version=DATA_VERSION),
    )
    policy = profile.ranking_policy.model_copy(update={"formula_version": FORMULA_VERSION})
    with pytest.raises(ValueError, match="Fixture version cannot be used"):
        replace(profile, housing_provider=provider, ranking_policy=policy)
