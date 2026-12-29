
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated

from pydantic import Field

from ..designs.schemas import DesignInput

from .data_contract import (
    HousingCandidate,
    HousingCandidateBatch,
    HousingSample,
    RecommendationDataRequest,
)
from .data_provider import validate_housing_batch
from .mapped_trade_repository import MappedRentTrade
from ..designs.schemas import HousingType

class HousingSamplePolicy(DesignInput):
    """명시적인 추천 거래 표본 선택 정책."""

    include_estimated: Annotated[
        bool,
        Field(strict=True),
    ]

    include_unknown_cancellation: Annotated[
        bool,
        Field(strict=True),
    ]

    min_sample_count: Annotated[
        int,
        Field(strict=True, ge=1),
    ]


@dataclass(frozen=True)
class EligibleHousingTrade:
    """집계를 통과한 거래의 최소 정보."""

    record_id: str
    admin_dong_id: str
    housing_type: HousingType
    budget_matched: bool


@dataclass(frozen=True)
class LocalHousingAggregation:
    """행정동 내부 집계 결과 및 제외 사유."""

    batch: HousingCandidateBatch

    audit_by_dong: dict[str, dict[str, int]]

    unassigned_count: int

    eligible_trades: tuple[EligibleHousingTrade, ...] | None = None


def aggregate_local_housing(
    trades: Iterable[MappedRentTrade],
    regions: Mapping[str, str],
    request: RecommendationDataRequest,
    *,
    policy: HousingSamplePolicy,
    collect_eligible: bool = False,
) -> LocalHousingAggregation:
    """행정동 내부의 유효 표본과 예산 충족 거래를 집계한다."""

    if not regions:
        raise ValueError(
            "Administrative regions are required"
        )

    housing = request.housing

    housing_types = set(
        housing.housing_types
    )

    min_area = (
        Decimal(str(housing.min_area_m2))
        if housing.min_area_m2 is not None
        else None
    )

    max_area = (
        Decimal(str(housing.max_area_m2))
        if housing.max_area_m2 is not None
        else None
    )

    area_required = (
        min_area is not None
        or max_area is not None
    )

    audits = {
        code: Counter()
        for code in regions
    }

    type_counts = {
        code: Counter()
        for code in regions
    }

    seen_ids = set()
    eligible_trades: list[EligibleHousingTrade] = []
    unassigned_count = 0

    for trade in trades:
        if trade.data_version != request.data_version:
            raise ValueError(
                "Transaction data version mismatch"
            )

        if trade.record_id in seen_ids:
            raise ValueError(
                "Duplicate transaction record"
            )

        seen_ids.add(trade.record_id)

        dong = trade.admin_dong_id

        if dong is not None and dong not in regions:
            raise ValueError(
                "Transaction dong missing from master"
            )

        if not (
            request.period_start
            <= trade.contract_date
            <= request.period_end
        ):
            continue

        if trade.housing_type not in housing_types:
            continue

        if dong is None:
            unassigned_count += 1
            continue

        audit = audits[dong]

        audit["input_count"] += 1

        if (
            trade.assignment_quality == "ESTIMATED"
            and not policy.include_estimated
        ):
            audit["estimated_excluded"] += 1
            continue

        if area_required:
            area = trade.exclusive_area

            if area is None:
                audit["area_missing"] += 1
                continue

            if (
                (min_area is not None and area < min_area)
                or
                (max_area is not None and area > max_area)
            ):
                audit["area_outside"] += 1
                continue

        cancellation = trade.cancellation_status

        if cancellation == "CANCELLED":
            audit["cancelled_excluded"] += 1
            continue

        if cancellation not in (
            None,
            "NOT_CANCELLED",
        ):
            raise ValueError(
                "Invalid cancellation status"
            )

        if (
            cancellation is None
            and not policy.include_unknown_cancellation
        ):
            audit["unknown_cancellation_excluded"] += 1
            continue

        # 유효 거래는 예산 초과 여부와 관계없이
        # 주거비 점수의 분모에 포함한다.
        audit["sample_count"] += 1

        type_counts[dong][trade.housing_type] += 1

        if trade.assignment_quality == "ESTIMATED":
            audit["estimated_included"] += 1

        if cancellation is None:
            audit["unknown_cancellation_included"] += 1

        # 기존 추천 산식과 동일한 상한 기준.
        budget_matched = (
            trade.deposit_won <= housing.max_deposit
            and trade.monthly_rent_won
            <= housing.rent_limit_won
        )

        if budget_matched:
            audit["matching_count"] += 1

        if collect_eligible:
            eligible_trades.append(
                EligibleHousingTrade(
                    record_id=trade.record_id,
                    admin_dong_id=dong,
                    housing_type=trade.housing_type,
                    budget_matched=budget_matched,
                )
            )

    candidates = []

    for code, name in sorted(regions.items()):
        audit = audits[code]

        sample_count = audit["sample_count"]
        matching_count = audit["matching_count"]

        quality_blocked = (
            audit["unknown_cancellation_excluded"] > 0
            or audit["estimated_excluded"] > 0
        )

        if sample_count == 0 and quality_blocked:
            candidate = HousingCandidate(
                admin_dong_id=code,
                dong_name=name,
                data_status="NOT_VERIFIED",
                housing_sample=None,
            )

        else:
            sample = HousingSample(
                sample_scope="DONG",
                sample_count=sample_count,
                matching_count=matching_count,
                dong_sample_count=sample_count,
                dong_matching_count=matching_count,
                housing_type_counts=dict(
                    type_counts[code]
                ),
            )

            status = (
                "AVAILABLE"
                if sample_count >= policy.min_sample_count
                else "INSUFFICIENT_SAMPLE"
            )

            candidate = HousingCandidate(
                admin_dong_id=code,
                dong_name=name,
                data_status=status,
                housing_sample=sample,
            )

        candidates.append(candidate)

    batch = HousingCandidateBatch(
        data_version=request.data_version,
        period_start=request.period_start,
        period_end=request.period_end,
        candidates=candidates,
    )

    return LocalHousingAggregation(
        batch=validate_housing_batch(
            request,
            batch,
        ),
        audit_by_dong={
            code: dict(audit)
            for code, audit in audits.items()
        },
        unassigned_count=unassigned_count,
        eligible_trades=(
            tuple(eligible_trades)
            if collect_eligible
            else None
        ),
    )
