
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.modules.designs.lifestyle_schemas import (
    Weights,
)
from backend.app.modules.recommendations.data_contract import (
    HousingCandidate,
    HousingCandidateBatch,
    HousingSample,
)
from backend.app.modules.recommendations.scoring import (
    ComponentScoreBatch,
    RankingPolicy,
    RegionComponentScores,
    calculate_housing_score,
    rank_regions,
)


DONG_A = "1168051000"
DONG_B = "1168052000"

VERSION = "test-data-v1"
FORMULA = "test-formula-v1"


@pytest.fixture
def weights():
    return Weights(
        housing_cost_weight=0.45,
        commute_weight=0.35,
        facility_weight=0.20,
        facility_weights={
            "hospital": 1.0,
        },
    )


@pytest.fixture
def policy():
    return RankingPolicy(
        formula_version=FORMULA,
        min_sample_count=30,
        min_dong_matches=10,
        limit=3,
    )


def candidate(
    code=DONG_A,
    *,
    count=40,
    matched=30,
    local_count=None,
    local_matched=None,
):
    if local_count is None:
        local_count = count

    if local_matched is None:
        local_matched = matched

    return HousingCandidate(
        admin_dong_id=code,
        dong_name=f"테스트 행정동 {code}",
        data_status=(
            "AVAILABLE"
            if count >= 30
            else "INSUFFICIENT_SAMPLE"
        ),
        housing_sample=HousingSample(
            sample_scope=(
                "DONG"
                if local_count == count
                else "R500"
            ),
            sample_count=count,
            matching_count=matched,
            dong_sample_count=local_count,
            dong_matching_count=local_matched,
            housing_type_counts={
                "OFFICETEL": count,
            },
        ),
    )


def component(
    code=DONG_A,
    **overrides,
):
    values = {
        "admin_dong_id": code,
        "commute_status": "WITHIN",
        "average_commute_minutes": 40.0,
        "commute_score": 50.0,
        "facility_score": 80.0,
    }

    values.update(overrides)

    return RegionComponentScores.model_validate(
        values
    )


def run(
    candidates,
    components,
    weights,
    policy,
    *,
    data_version=VERSION,
    formula_version=FORMULA,
):
    return rank_regions(
        HousingCandidateBatch(
            data_version=VERSION,
            period_start=date(2025, 12, 1),
            period_end=date(2026, 11, 30),
            candidates=candidates,
        ),
        ComponentScoreBatch(
            data_version=data_version,
            formula_version=formula_version,
            regions=components,
        ),
        weights,
        max_commute_minutes=40,
        policy=policy,
    )


@pytest.mark.parametrize(
    ("count", "matched", "expected"),
    [
        (40, 30, Decimal("75")),
        (30, 0, Decimal("0")),
        (30, 30, Decimal("100")),
        (29, 20, None),
        (0, 0, None),
    ],
)
def test_housing_score(
    count,
    matched,
    expected,
):
    result = calculate_housing_score(
        candidate(
            count=count,
            matched=matched,
        ),
        min_sample_count=30,
    )

    assert result == expected


def test_weighted_total(
    weights,
    policy,
):
    result = run(
        [candidate()],
        [component()],
        weights,
        policy,
    )

    row = result.default_list[0]

    assert row.housing_score == Decimal("75")
    assert row.total_score == Decimal("67.25")
    assert result.scored_count == 1
    assert result.within_limits_count == 1


def test_rank_is_descending(
    weights,
    policy,
):
    result = run(
        [
            candidate(DONG_A, matched=10),
            candidate(DONG_B, matched=30),
        ],
        [
            component(DONG_A),
            component(DONG_B),
        ],
        weights,
        policy,
    )

    assert [
        row.candidate.admin_dong_id
        for row in result.default_list
    ] == [DONG_B, DONG_A]


def test_tie_is_deterministic(
    weights,
    policy,
):
    result = run(
        [
            candidate(DONG_B),
            candidate(DONG_A),
        ],
        [
            component(DONG_B),
            component(DONG_A),
        ],
        weights,
        policy,
    )

    assert [
        row.candidate.admin_dong_id
        for row in result.default_list
    ] == [DONG_A, DONG_B]


def test_within_uses_local_matching_count(
    weights,
    policy,
):
    result = run(
        [
            candidate(
                count=40,
                matched=30,
                local_count=10,
                local_matched=9,
            )
        ],
        [component()],
        weights,
        policy,
    )

    assert len(result.default_list) == 1
    assert result.within_limits_list == ()


def test_within_limit_boundary(
    weights,
    policy,
):
    result = run(
        [
            candidate(
                count=40,
                matched=30,
                local_count=10,
                local_matched=10,
            )
        ],
        [component()],
        weights,
        policy,
    )

    assert len(result.within_limits_list) == 1


def test_lists_are_limited_independently(
    weights,
    policy,
):
    policy.limit = 1

    result = run(
        [
            candidate(DONG_A, matched=30,
                      local_count=10, local_matched=9),
            candidate(DONG_B, matched=20),
        ],
        [
            component(DONG_A),
            component(DONG_B),
        ],
        weights,
        policy,
    )

    assert result.default_list[0].candidate.admin_dong_id == DONG_A
    assert result.within_limits_list[0].candidate.admin_dong_id == DONG_B
    assert result.scored_count == 2


def test_commute_exceeds_is_excluded(
    weights,
    policy,
):
    result = run(
        [candidate()],
        [
            component(
                commute_status="EXCEEDS",
                average_commute_minutes=41.0,
                commute_score=None,
            )
        ],
        weights,
        policy,
    )

    assert result.default_list == ()
    assert result.unscored[0].exclusion_reason == "COMMUTE_EXCEEDS"


def test_unknown_commute_is_not_zero(
    weights,
    policy,
):
    result = run(
        [candidate()],
        [
            component(
                commute_status="UNKNOWN",
                average_commute_minutes=None,
                commute_score=None,
            )
        ],
        weights,
        policy,
    )

    assert result.default_list == ()
    assert result.unscored[0].total_score is None
    assert result.commute_unknown_count == 1


def test_zero_commute_weight_does_not_bypass_limit(
    policy,
):
    weights = Weights(
        housing_cost_weight=1.0,
        commute_weight=0.0,
        facility_weight=0.0,
    )

    result = run(
        [candidate()],
        [
            component(
                commute_status="EXCEEDS",
                average_commute_minutes=41.0,
                commute_score=None,
            )
        ],
        weights,
        policy,
    )

    assert result.default_list == ()
    assert result.unscored[0].exclusion_reason == "COMMUTE_EXCEEDS"


@pytest.mark.parametrize(
    "missing",
    ["housing", "facility"],
)
def test_positive_weight_missing_component(
    weights,
    policy,
    missing,
):
    housing = (
        candidate(count=29, matched=10)
        if missing == "housing"
        else candidate()
    )

    spatial = (
        component(facility_score=None)
        if missing == "facility"
        else component()
    )

    result = run(
        [housing],
        [spatial],
        weights,
        policy,
    )

    assert result.default_list == ()
    assert result.unscored[0].total_score is None
    assert result.unscored[0].exclusion_reason == "MISSING_COMPONENT"


def test_zero_weight_missing_facility_is_allowed(
    policy,
):
    weights = Weights(
        housing_cost_weight=0.5,
        commute_weight=0.5,
        facility_weight=0.0,
    )

    result = run(
        [candidate()],
        [component(facility_score=None)],
        weights,
        policy,
    )

    assert result.default_list[0].total_score == Decimal("62.5")


def test_commute_classification_mismatch(
    weights,
    policy,
):
    with pytest.raises(
        ValueError,
        match="Commute limit classification mismatch",
    ):
        run(
            [candidate()],
            [component(average_commute_minutes=41.0)],
            weights,
            policy,
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"commute_score": 101.0},
        {"commute_score": float("nan")},
        {
            "commute_status": "UNKNOWN",
            "average_commute_minutes": None,
            "commute_score": 0.0,
        },
        {
            "commute_status": "WITHIN",
            "commute_score": None,
        },
    ],
)
def test_invalid_component(overrides):
    with pytest.raises(ValidationError):
        component(**overrides)


@pytest.mark.parametrize(
    "overrides",
    [
        {"data_version": "other-data"},
        {"formula_version": "other-formula"},
    ],
)
def test_version_mismatch(
    weights,
    policy,
    overrides,
):
    with pytest.raises(
        ValueError,
        match="version mismatch",
    ):
        run(
            [candidate()],
            [component()],
            weights,
            policy,
            **overrides,
        )


@pytest.mark.parametrize(
    "codes",
    [
        [],
        [DONG_A, DONG_B],
    ],
)
def test_candidate_coverage_mismatch(
    weights,
    policy,
    codes,
):
    with pytest.raises(
        ValueError,
        match="candidate coverage mismatch",
    ):
        run(
            [candidate()],
            [
                component(code)
                for code in codes
            ],
            weights,
            policy,
        )


def test_duplicate_component_region(
    weights,
    policy,
):
    with pytest.raises(
        ValidationError,
        match="Duplicate component region",
    ):
        run(
            [candidate()],
            [component(), component()],
            weights,
            policy,
        )


def test_non_normalized_weights_are_rejected(
    weights,
    policy,
):
    weights.housing_cost_weight = 0.6

    with pytest.raises(
        ValueError,
        match="Confirmed weights must be normalized",
    ):
        run(
            [candidate()],
            [component()],
            weights,
            policy,
        )


def test_empty_candidates(
    weights,
    policy,
):
    result = run(
        [],
        [],
        weights,
        policy,
    )

    assert result.default_list == ()
    assert result.within_limits_list == ()
    assert result.unscored == ()
    assert result.scored_count == 0
