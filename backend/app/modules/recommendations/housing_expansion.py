
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from .data_contract import (
    HousingCandidate,
    HousingSample,
    SampleScope,
)
from .housing_aggregation import (
    EligibleHousingTrade,
    LocalHousingAggregation,
)


@dataclass(frozen=True)
class BoundaryExpansionEvidence:
    """검증된 공간 조회에서 반환된 유효 거래 ID."""

    admin_dong_id: str
    data_version: str

    # None: 검증되지 않음
    # 빈 frozenset: 검증된 조회 결과 0건
    r500_ids: frozenset[str] | None
    r1000_ids: frozenset[str] | None


@dataclass(frozen=True)
class HousingExpansionResult:
    candidate: HousingCandidate

    blocked_scope: Literal[
        "R500",
        "R1000",
    ] | None = None


def build_sample(
    rows: dict[str, EligibleHousingTrade],
    local_ids: set[str],
    scope: SampleScope,
) -> HousingSample:
    counts = Counter(
        row.housing_type
        for row in rows.values()
    )

    return HousingSample(
        sample_scope=scope,
        sample_count=len(rows),
        matching_count=sum(
            row.budget_matched
            for row in rows.values()
        ),
        dong_sample_count=len(local_ids),
        dong_matching_count=sum(
            rows[record_id].budget_matched
            for record_id in local_ids
        ),
        housing_type_counts=dict(counts),
    )


def expand_housing_candidate(
    aggregation: LocalHousingAggregation,
    admin_dong_id: str,
    *,
    min_sample_count: int,
    evidence: BoundaryExpansionEvidence | None = None,
) -> HousingExpansionResult:
    """유효 표본을 단계별로 확장한다.

    공간 조회 근거가 없는 경우
    다음 확장 단계로 임의 진행하지 않는다.
    """

    if (
        type(min_sample_count) is not int
        or min_sample_count < 1
    ):
        raise ValueError(
            "Invalid minimum sample count"
        )

    candidate = next(
        (
            item
            for item in aggregation.batch.candidates
            if item.admin_dong_id == admin_dong_id
        ),
        None,
    )

    if candidate is None:
        raise ValueError(
            "Unknown administrative dong"
        )

    local_sample = candidate.housing_sample

    if local_sample is None:
        return HousingExpansionResult(
            candidate=candidate
        )

    if local_sample.sample_scope != "DONG":
        raise ValueError(
            "Expected local housing sample"
        )

    if local_sample.sample_count >= min_sample_count:
        return HousingExpansionResult(
            candidate=candidate
        )

    if evidence is not None:
        if evidence.admin_dong_id != admin_dong_id:
            raise ValueError(
                "Expansion region mismatch"
            )

        if (
            evidence.data_version
            != aggregation.batch.data_version
        ):
            raise ValueError(
                "Expansion data version mismatch"
            )

        if (
            evidence.r500_ids is not None
            and evidence.r1000_ids is not None
            and not evidence.r500_ids.issubset(
                evidence.r1000_ids
            )
        ):
            raise ValueError(
                "Expansion radius membership mismatch"
            )

    if aggregation.eligible_trades is None:
        raise ValueError(
            "Eligible trade index is required"
        )

    index = {}

    for trade in aggregation.eligible_trades:
        if trade.record_id in index:
            raise ValueError(
                "Duplicate eligible transaction"
            )

        index[trade.record_id] = trade

    local_ids = {
        record_id
        for record_id, row in index.items()
        if row.admin_dong_id == admin_dong_id
    }

    selected = {
        record_id: index[record_id]
        for record_id in local_ids
    }

    if build_sample(
        selected,
        local_ids,
        "DONG",
    ) != local_sample:
        raise ValueError(
            "Local sample index mismatch"
        )

    def current_candidate(
        scope: SampleScope,
    ) -> HousingCandidate:
        sample = build_sample(
            selected,
            local_ids,
            scope,
        )

        return HousingCandidate(
            admin_dong_id=admin_dong_id,
            dong_name=candidate.dong_name,
            data_status=(
                "AVAILABLE"
                if sample.sample_count >= min_sample_count
                else "INSUFFICIENT_SAMPLE"
            ),
            housing_sample=sample,
        )

    def add_records(
        record_ids: frozenset[str] | set[str],
    ) -> None:
        for record_id in record_ids:
            row = index.get(record_id)

            if row is None:
                raise ValueError(
                    "Unknown eligible expansion record"
                )

            # 거래 ID를 기준으로 중복 제거한다.
            selected[record_id] = row

    if evidence is None or evidence.r500_ids is None:
        return HousingExpansionResult(
            candidate=candidate,
            blocked_scope="R500",
        )

    add_records(evidence.r500_ids)

    expanded = current_candidate("R500")

    if expanded.data_status == "AVAILABLE":
        return HousingExpansionResult(
            candidate=expanded
        )

    if evidence.r1000_ids is None:
        return HousingExpansionResult(
            candidate=expanded,
            blocked_scope="R1000",
        )

    add_records(evidence.r1000_ids)

    expanded = current_candidate("R1000")

    if expanded.data_status == "AVAILABLE":
        return HousingExpansionResult(
            candidate=expanded
        )

    # 이전 공간 확장 표본을 유지하면서
    # 같은 자치구의 유효 거래를 추가한다.
    district = admin_dong_id[:5]

    district_ids = {
        record_id
        for record_id, row in index.items()
        if row.admin_dong_id[:5] == district
    }

    add_records(district_ids)

    return HousingExpansionResult(
        candidate=current_candidate("GU")
    )
