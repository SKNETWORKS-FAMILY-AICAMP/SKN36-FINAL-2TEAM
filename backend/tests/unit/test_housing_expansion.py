
from dataclasses import replace
from datetime import date

import pytest

from backend.app.modules.recommendations.data_contract import (
    HousingCandidate,
    HousingCandidateBatch,
    HousingSample,
)
from backend.app.modules.recommendations.housing_aggregation import (
    EligibleHousingTrade,
    LocalHousingAggregation,
)
from backend.app.modules.recommendations.housing_expansion import (
    BoundaryExpansionEvidence,
    expand_housing_candidate,
)


DONG = "1168051000"
SAME_GU = "1168052000"
OTHER_GU = "1162052500"

VERSION = "test-data-v1"


@pytest.fixture
def aggregation():
    """공간 확장 검증용 합성 거래 표본."""

    trades = (
        EligibleHousingTrade(
            "local-1", DONG, "OFFICETEL", True,
        ),
        EligibleHousingTrade(
            "local-2", DONG, "OFFICETEL", False,
        ),
        EligibleHousingTrade(
            "near-1", SAME_GU, "OFFICETEL", True,
        ),
        EligibleHousingTrade(
            "near-2", OTHER_GU, "OFFICETEL", False,
        ),
        EligibleHousingTrade(
            "district-1", SAME_GU, "OFFICETEL", True,
        ),
    )

    candidate = HousingCandidate(
        admin_dong_id=DONG,
        dong_name="테스트 행정동",
        data_status="INSUFFICIENT_SAMPLE",
        housing_sample=HousingSample(
            sample_scope="DONG",
            sample_count=2,
            matching_count=1,
            dong_sample_count=2,
            dong_matching_count=1,
            housing_type_counts={
                "OFFICETEL": 2,
            },
        ),
    )

    return LocalHousingAggregation(
        batch=HousingCandidateBatch(
            data_version=VERSION,
            period_start=date(2025, 12, 1),
            period_end=date(2026, 11, 30),
            candidates=[candidate],
        ),
        audit_by_dong={},
        unassigned_count=0,
        eligible_trades=trades,
    )


def evidence(
    r500=None,
    r1000=None,
):
    return BoundaryExpansionEvidence(
        admin_dong_id=DONG,
        data_version=VERSION,
        r500_ids=(
            frozenset(r500)
            if r500 is not None
            else None
        ),
        r1000_ids=(
            frozenset(r1000)
            if r1000 is not None
            else None
        ),
    )


def expand(
    aggregation,
    *,
    minimum=4,
    spatial=None,
):
    return expand_housing_candidate(
        aggregation,
        DONG,
        min_sample_count=minimum,
        evidence=spatial,
    )


def test_sufficient_local_sample_does_not_expand(
    aggregation,
):
    result = expand(
        aggregation,
        minimum=2,
    )

    assert result.candidate.housing_sample.sample_scope == "DONG"
    assert result.blocked_scope is None


def test_missing_spatial_evidence_blocks_expansion(
    aggregation,
):
    result = expand(
        aggregation,
    )

    assert result.blocked_scope == "R500"
    assert result.candidate.housing_sample.sample_count == 2


def test_500m_expansion(
    aggregation,
):
    result = expand(
        aggregation,
        minimum=3,
        spatial=evidence(
            r500=["near-1"],
        ),
    )

    sample = result.candidate.housing_sample

    assert sample.sample_scope == "R500"
    assert sample.sample_count == 3
    assert sample.matching_count == 2
    assert sample.dong_sample_count == 2
    assert sample.dong_matching_count == 1
    assert result.candidate.data_status == "AVAILABLE"


def test_1000m_expansion_removes_duplicates(
    aggregation,
):
    result = expand(
        aggregation,
        spatial=evidence(
            r500=["local-1", "near-1"],
            r1000=["local-1", "near-1", "near-2"],
        ),
    )

    sample = result.candidate.housing_sample

    assert sample.sample_scope == "R1000"
    assert sample.sample_count == 4
    assert sample.matching_count == 2


def test_missing_1000m_evidence_blocks_expansion(
    aggregation,
):
    result = expand(
        aggregation,
        minimum=5,
        spatial=evidence(
            r500=["near-1"],
        ),
    )

    assert result.blocked_scope == "R1000"
    assert result.candidate.housing_sample.sample_count == 3


def test_district_expansion(
    aggregation,
):
    result = expand(
        aggregation,
        minimum=5,
        spatial=evidence(
            r500=["near-1"],
            r1000=["near-1", "near-2"],
        ),
    )

    sample = result.candidate.housing_sample

    assert sample.sample_scope == "GU"
    assert sample.sample_count == 5
    assert sample.matching_count == 3
    assert sample.dong_sample_count == 2


def test_verified_empty_radius_can_continue(
    aggregation,
):
    result = expand(
        aggregation,
        spatial=evidence(
            r500=[],
            r1000=[],
        ),
    )

    sample = result.candidate.housing_sample

    assert sample.sample_scope == "GU"
    assert sample.sample_count == 4
    assert result.blocked_scope is None


def test_insufficient_after_all_expansions(
    aggregation,
):
    result = expand(
        aggregation,
        minimum=30,
        spatial=evidence(
            r500=["near-1"],
            r1000=["near-1", "near-2"],
        ),
    )

    assert result.candidate.data_status == "INSUFFICIENT_SAMPLE"
    assert result.candidate.housing_sample.sample_count == 5


def test_wrong_data_version(
    aggregation,
):
    spatial = replace(
        evidence(r500=[]),
        data_version="wrong-version",
    )

    with pytest.raises(
        ValueError,
        match="data version mismatch",
    ):
        expand(
            aggregation,
            spatial=spatial,
        )


def test_wrong_region(
    aggregation,
):
    spatial = replace(
        evidence(r500=[]),
        admin_dong_id=OTHER_GU,
    )

    with pytest.raises(
        ValueError,
        match="region mismatch",
    ):
        expand(
            aggregation,
            spatial=spatial,
        )


def test_unknown_expansion_record(
    aggregation,
):
    with pytest.raises(
        ValueError,
        match="Unknown eligible expansion record",
    ):
        expand(
            aggregation,
            spatial=evidence(
                r500=["excluded-record"],
            ),
        )


def test_invalid_radius_membership(
    aggregation,
):
    with pytest.raises(
        ValueError,
        match="radius membership mismatch",
    ):
        expand(
            aggregation,
            spatial=evidence(
                r500=["near-1"],
                r1000=["near-2"],
            ),
        )


def test_missing_eligible_index(
    aggregation,
):
    aggregation = replace(
        aggregation,
        eligible_trades=None,
    )

    with pytest.raises(
        ValueError,
        match="Eligible trade index is required",
    ):
        expand(aggregation)


def test_duplicate_eligible_transaction(
    aggregation,
):
    trades = aggregation.eligible_trades

    aggregation = replace(
        aggregation,
        eligible_trades=(
            *trades,
            trades[0],
        ),
    )

    with pytest.raises(
        ValueError,
        match="Duplicate eligible transaction",
    ):
        expand(aggregation)


def test_inconsistent_local_index(
    aggregation,
):
    aggregation = replace(
        aggregation,
        eligible_trades=(
            aggregation.eligible_trades[1:]
        ),
    )

    with pytest.raises(
        ValueError,
        match="Local sample index mismatch",
    ):
        expand(aggregation)
