from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backend.app.integrations.recommendation_evaluation import (
    RecommendationEvaluationResponse,
)
from backend.app.modules.designs.schemas import Location
from backend.app.modules.recommendations.data_contract import (
    HousingCandidate, HousingCandidateBatch, HousingSample,
)
from backend.app.modules.recommendations.data_executor import (
    DevelopmentRecommendationExecutor, resolve_selected_dongs,
)
from backend.app.modules.recommendations.housing_aggregation import (
    HousingSamplePolicy, LocalHousingAggregation,
)
from backend.app.modules.recommendations.local_housing_provider import (
    LocalHousingAnalysis,
)
from backend.app.modules.recommendations.scoring import RankingPolicy
from backend.app.modules.recommendations.schemas import (
    RecommendationDetail, RecommendationListResponse,
)
from backend.app.modules.recommendations.parquet_provider import (
    MappedParquetBinding, PinnedParquet,
)

VERSION = "test-data-v1"
FORMULA = "test-formula-v1"
START = date(2025, 12, 1)
END = date(2026, 11, 30)

DONG_A = "1168051000"
DONG_B = "1168052000"
DONG_C = "1162052500"


def make_candidate(code, matching_count):
    return HousingCandidate(
        admin_dong_id=code,
        dong_name=f"테스트 {code}",
        data_status="AVAILABLE",
        housing_sample=HousingSample(
            sample_scope="DONG",
            sample_count=40,
            matching_count=matching_count,
            dong_sample_count=40,
            dong_matching_count=matching_count,
            housing_type_counts={"OFFICETEL": 40},
        ),
    )


def mock_evaluation(payload):
    """실제 공간 평가와 무관한 합성 테스트 응답."""

    source = {"data_version": "test-source", "method_version": "test-method"}
    regions = []
    components = []

    for code in payload.spatial.candidate_dong_ids:
        regions.append({
            "admin_dong_id": code,
            "data_status": "AVAILABLE",
            "representative_points": [{
                "point_no": 1,
                "coordinate": {"longitude": 127.0, "latitude": 37.5},
                "trade_count": 30,
                "data_status": "AVAILABLE",
                "commute": {
                    "data_status": "AVAILABLE",
                    "minutes": 40.0,
                    "access_mode": "WALK",
                },
                "facilities": {},
            }],
        })

        components.append({
            "admin_dong_id": code,
            "commute_status": "WITHIN",
            "average_commute_minutes": 40.0,
            "commute_score": 50.0,
            "facility_score": None,
        })

    return RecommendationEvaluationResponse.model_validate({
        "status": "OK",
        "data": {
            "evaluation_id": payload.evaluation_id,
            "mode": "MOCK",
            "spatial": {
                "data_version": VERSION,
                "representative_source": source,
                "commute_source": source,
                "facility_source": None,
                "regions": regions,
            },
            "components": {
                "data_version": VERSION,
                "formula_version": FORMULA,
                "regions": components,
            },
        },
        "warnings": [],
        "error": None,
    })


@pytest.fixture
def context():
    sample_policy = HousingSamplePolicy(
        include_estimated=True,
        include_unknown_cancellation=True,
        min_sample_count=30,
    )
    ranking_policy = RankingPolicy(
        formula_version=FORMULA,
        min_sample_count=30,
        min_dong_matches=10,
        limit=3,
    )

    batch = HousingCandidateBatch(
        data_version=VERSION,
        period_start=START,
        period_end=END,
        candidates=[
            make_candidate(DONG_A, 30),
            make_candidate(DONG_B, 5),
            make_candidate(DONG_C, 20),
        ],
    )

    housing_provider = Mock()

    def source(name):
        return PinnedParquet(Path(name), "0" * 64)

    housing_provider.binding = MappedParquetBinding(
        ledger=source("ledger.parquet"),
        assignments=source("assignments.parquet"),
        price_samples=source("samples.parquet"),
        data_version=VERSION,
    )
    housing_provider.master = source("master.parquet")
    housing_provider.policy = sample_policy
    housing_provider.period_start = START
    housing_provider.period_end = END
    housing_provider.geography_reference_date = date(2026, 10, 30)
    housing_provider.expected_region_count = 3
    housing_provider.load_housing_analysis.return_value = LocalHousingAnalysis(
        aggregation=LocalHousingAggregation(
            batch=batch,
            audit_by_dong={
                DONG_A: {
                    "unknown_cancellation_included": 40,
                    "estimated_included": 2,
                    "area_missing": 1,
                    "area_outside": 3,
                },
            },
            unassigned_count=4,
        ),
        expansion_required=(),
        geography_reference_date=date(2026, 10, 30),
    )

    model_provider = Mock()
    model_provider.evaluate.side_effect = mock_evaluation

    executor = DevelopmentRecommendationExecutor(
        housing_provider=housing_provider,
        model_provider=model_provider,
        ranking_policy=ranking_policy,
        legal_to_admin={"1168010100": frozenset({DONG_A, DONG_B})},
    )

    snapshot = {
        "execution_mode": "MOCK",
        "data_version": VERSION,
        "formula_version": FORMULA,
        "period_start": START.isoformat(),
        "period_end": END.isoformat(),
        "housing_sample_policy": sample_policy.model_dump(),
        "ranking_policy": ranking_policy.model_dump(),
        "housing": {
            "max_deposit": 10_000_000,
            "rent_limit_won": 700_000,
            "housing_types": ["OFFICETEL"],
        },
        "location": {
            "selected_dong_ids": [DONG_B],
            "destination": {"longitude": 127.0, "latitude": 37.5},
            "max_commute_minutes": 40,
        },
        "weights": {
            "housing_cost_weight": 0.5,
            "commute_weight": 0.5,
            "facility_weight": 0.0,
        },
    }

    snapshot.update(executor.job_profile.snapshot_fields())
    return executor, snapshot, housing_provider, model_provider


def test_executor_supports_version(context):
    executor, _, _, _ = context
    assert executor.supports(VERSION, FORMULA)
    assert not executor.supports("other", FORMULA)


def test_executor_result(context):
    executor, snapshot, housing, model = context
    result = executor.execute(uuid4(), snapshot)

    listing = RecommendationListResponse.model_validate(result["listing"])

    assert len(listing.lists) == 4
    assert listing.within_limits_count == 2
    assert listing.commute_unknown_count == 0

    assert result["metadata"]["execution_mode"] == "MOCK"
    assert result["metadata"]["service_approval_verified"] is False

    housing.load_housing_analysis.assert_called_once()
    model.evaluate.assert_called_once()


def test_selected_and_seoul_rankings(context):
    executor, snapshot, _, _ = context
    result = executor.execute(uuid4(), snapshot)
    listing = RecommendationListResponse.model_validate(result["listing"])

    lists = {
        (row.region_scope, row.list_type): row.items
        for row in listing.lists
    }

    assert lists["SELECTED", "DEFAULT"][0].admin_dong_id == DONG_B
    assert lists["SELECTED", "DEFAULT"][0].total_rank == 3
    assert lists["SELECTED", "WITHIN_LIMITS"] == []

    assert [
        item.admin_dong_id for item in lists["SEOUL", "DEFAULT"]
    ] == [DONG_A, DONG_C, DONG_B]


def test_details_match_listing(context):
    executor, snapshot, _, _ = context
    result = executor.execute(uuid4(), snapshot)
    listing = RecommendationListResponse.model_validate(result["listing"])

    for group in listing.lists:
        for item in group.items:
            detail = RecommendationDetail.model_validate(
                result["details"][str(item.item_id)]
            )
            assert detail.item == item
            assert detail.data_version == VERSION
            assert detail.score_breakdown.total_score == item.score
            assert detail.score_breakdown.formula_version == FORMULA


def test_quality_warnings(context):
    executor, snapshot, _, _ = context
    result = executor.execute(uuid4(), snapshot)

    detail = next(
        value for value in result["details"].values()
        if value["item"]["admin_dong_id"] == DONG_A
    )

    codes = {warning["code"] for warning in detail["warnings"]}

    assert {
        "DEVELOPMENT_DATA", "CANCELLATION_NOT_VERIFIED",
        "ESTIMATED_ASSIGNMENTS", "AREA_MISSING",
    } <= codes
    assert detail["item"]["area_excluded_count"] == 3


def test_deterministic_item_ids(context):
    executor, snapshot, _, _ = context
    job_id = uuid4()

    first = executor.execute(job_id, snapshot)
    second = executor.execute(job_id, snapshot)

    assert first == second


def test_live_mode_is_blocked(context):
    executor, snapshot, housing, model = context
    snapshot["execution_mode"] = "LIVE"

    with pytest.raises(ValueError, match="requires MOCK mode"):
        executor.execute(uuid4(), snapshot)

    housing.load_housing_analysis.assert_not_called()
    model.evaluate.assert_not_called()


@pytest.mark.parametrize("field", ["data_version", "formula_version"])
def test_version_mismatch(context, field):
    executor, snapshot, _, _ = context
    snapshot[field] = "invalid-version"

    with pytest.raises(ValueError, match="Unsupported recommendation version"):
        executor.execute(uuid4(), snapshot)


def test_sample_policy_mismatch(context):
    executor, snapshot, _, _ = context
    snapshot["housing_sample_policy"]["include_estimated"] = False

    with pytest.raises(ValueError, match="Snapshot housing policy mismatch"):
        executor.execute(uuid4(), snapshot)


def test_ranking_policy_mismatch(context):
    executor, snapshot, _, _ = context
    snapshot["ranking_policy"]["limit"] = 2

    with pytest.raises(ValueError, match="Snapshot ranking policy mismatch"):
        executor.execute(uuid4(), snapshot)


def test_missing_destination(context):
    executor, snapshot, _, model = context
    snapshot["location"]["destination"] = None

    with pytest.raises(ValueError, match="Confirmed commute conditions"):
        executor.execute(uuid4(), snapshot)

    model.evaluate.assert_not_called()


def test_model_failure_does_not_fallback(context):
    executor, snapshot, _, model = context
    model.evaluate.side_effect = TimeoutError("Test timeout")

    with pytest.raises(TimeoutError):
        executor.execute(uuid4(), snapshot)


def test_snapshot_not_modified(context):
    executor, snapshot, _, _ = context
    before = deepcopy(snapshot)

    executor.execute(uuid4(), snapshot)
    assert snapshot == before


def test_no_selected_region(context):
    executor, snapshot, _, _ = context
    snapshot["location"]["selected_dong_ids"] = []

    result = executor.execute(uuid4(), snapshot)
    assert len(result["listing"]["lists"]) == 2


@pytest.mark.parametrize(
    "level,code,expected",
    [
        ("ADMIN_DONG", DONG_A, {DONG_A}),
        ("SIGUNGU", "11680", {DONG_A, DONG_B}),
        ("LEGAL_DONG", "1168010100", {DONG_A, DONG_B}),
    ],
)
def test_region_selection(level, code, expected):
    location = Location(
        region_selections=[{
            "region_level": level,
            "region_code": code,
        }]
    )

    result = resolve_selected_dongs(
        location,
        {DONG_A, DONG_B, DONG_C},
        {"1168010100": frozenset({DONG_A, DONG_B})},
    )

    assert result == expected


def test_missing_legal_mapping():
    location = Location(
        region_selections=[{
            "region_level": "LEGAL_DONG",
            "region_code": "1168010100",
        }]
    )

    with pytest.raises(ValueError, match="Verified legal dong mapping required"):
        resolve_selected_dongs(location, {DONG_A}, {})


def test_unknown_selected_dong():
    location = Location(selected_dong_ids=[DONG_B])

    with pytest.raises(ValueError, match="Selected dong not found"):
        resolve_selected_dongs(location, {DONG_A}, {})


@pytest.mark.parametrize(
    "field",
    [
        "ledger_sha256", "assignments_sha256", "price_samples_sha256",
        "admin_master_sha256", "geography_reference_date",
        "expected_region_count", "legal_mapping_sha256",
    ],
)
def test_source_binding_mismatch(context, field):
    executor, snapshot, housing, model = context
    snapshot["source_binding"][field] = "changed"

    with pytest.raises(ValueError, match="Snapshot binding mismatch"):
        executor.execute(uuid4(), snapshot)

    housing.load_housing_analysis.assert_not_called()
    model.evaluate.assert_not_called()


def test_missing_job_contract_version(context):
    executor, snapshot, housing, model = context
    snapshot.pop("job_contract_version")

    with pytest.raises(ValueError, match="Snapshot binding mismatch"):
        executor.execute(uuid4(), snapshot)

    housing.load_housing_analysis.assert_not_called()
    model.evaluate.assert_not_called()
