
from datetime import date
from uuid import UUID

from sqlalchemy.orm import Session

from ...api.errors import ApiError

from .commute_provider import (
    CommuteProvider,
    CommuteSelection,
    select_commute_regions,
)

from .repository import load_comparison_context

from .schemas import (
    MarketCompareRequest,
    MarketCompareResponse,
    MarketScope,
    MarketWarning,
)

from .statistics import (
    MarketStatistics,
    compare_budget_to_market,
)

from .trade_repository import (
    TradeBatch,
    load_active_release_id,
    load_trade_groups,
    load_rent_histogram,
)


def validate_market_configuration(
    min_sample_count: int | None,
) -> int:
    """확정되지 않은 표본 기준을 임의로 적용하지 않는다."""

    if (
        type(min_sample_count) is not int
        or min_sample_count < 1
    ):
        raise ApiError(
            503,
            "MARKET_POLICY_UNAVAILABLE",
            "시장 비교 표본 기준이 설정되지 않았습니다.",
        )

    return min_sample_count


def build_market_warnings(
    batch: TradeBatch,
    selection: CommuteSelection,
    statistics: MarketStatistics,
    min_sample_count: int,
    calculated_rent_limit_won: int | None,
) -> list[MarketWarning]:
    """거래 품질과 통근 범위에 따른 경고를 생성한다."""

    warnings: list[MarketWarning] = []

    if selection.unknown_dongs:
        warnings.append(
            MarketWarning(
                code="COMMUTE_UNKNOWN",
                message=(
                    f"통근시간이 확인되지 않은 "
                    f"{len(selection.unknown_dongs)}개 "
                    "행정동을 제외했습니다."
                ),
            )
        )

    unassigned_count = sum(
        group.candidate_count
        for group in batch.groups
        if group.dong is None
        or group.assignment_quality not in {
            "CONFIRMED",
            "ESTIMATED",
        }
    )

    if unassigned_count:
        warnings.append(
            MarketWarning(
                code="UNASSIGNED_TRADES",
                message=(
                    f"행정동 미확인 거래 "
                    f"{unassigned_count:,}건을 제외했습니다."
                ),
            )
        )

    estimated_count = sum(
        group.candidate_count
        for group in batch.groups
        if group.assignment_quality == "ESTIMATED"
    )

    if estimated_count:
        warnings.append(
            MarketWarning(
                code="ESTIMATED_ASSIGNMENTS",
                message=(
                    f"추정 배정 거래 "
                    f"{estimated_count:,}건은 "
                    "비교 표본에 사용하지 않습니다."
                ),
            )
        )

    unknown_area_count = sum(
        group.unknown_area_count
        for group in batch.groups
    )

    if unknown_area_count:
        warnings.append(
            MarketWarning(
                code="UNKNOWN_TRADE_AREA",
                message=(
                    f"면적 미확인 거래 "
                    f"{unknown_area_count:,}건을 제외했습니다."
                ),
            )
        )

    unknown_cancellation_count = sum(
        group.unknown_cancellation_count
        for group in batch.groups
    )

    if unknown_cancellation_count:
        warnings.append(
            MarketWarning(
                code="UNKNOWN_CANCELLATION",
                message=(
                    f"취소 여부 미확인 거래 "
                    f"{unknown_cancellation_count:,}건은 "
                    "비교 표본에 사용하지 않습니다."
                ),
            )
        )

    if statistics.sample_count < min_sample_count:
        warnings.append(
            MarketWarning(
                code="INSUFFICIENT_SAMPLE",
                message=(
                    "유효 거래 표본이 부족합니다. "
                    f"현재 {statistics.sample_count:,}건, "
                    f"필요 {min_sample_count:,}건."
                ),
            )
        )

    if calculated_rent_limit_won is None:
        warnings.append(
            MarketWarning(
                code="BUDGET_LIMIT_UNKNOWN",
                message="가용 월세 상한이 확정되지 않았습니다.",
            )
        )

    return warnings


def collect_market_comparison(
    db: Session, scope: MarketScope, as_of_date: date, *,
    provider: CommuteProvider | None, rent_limit_won: int | None, min_sample_count: int,
    include_quartiles: bool = False,
) -> tuple[TradeBatch, CommuteSelection, MarketStatistics]:
    batch = load_trade_groups(db, scope, as_of_date)
    selection = select_commute_regions(provider, scope, batch)
    histogram = load_rent_histogram(
        db, scope, batch, selection.within_dongs, include_estimated=False, include_unknown_cancellation=False,
    )
    statistics = compare_budget_to_market(histogram, rent_limit_won, min_sample_count=min_sample_count,
                                          include_quartiles=include_quartiles)
    return batch, selection, statistics


def verify_market_release(db: Session, batch: TradeBatch) -> None:
    latest_release_id = load_active_release_id(db, required_period=(batch.period_start, batch.period_end))
    if latest_release_id != batch.release_id:
        raise ApiError(409, "MARKET_RELEASE_CHANGED", "시장 데이터가 갱신되었습니다. 다시 조회해 주세요.")


def compare_member_budget(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: MarketCompareRequest,
    *,
    provider: CommuteProvider | None,
    min_sample_count: int | None,
    as_of_date: date,
    include_quartiles: bool = False,
) -> MarketCompareResponse:
    """회원의 가용 예산과 시장 월세를 비교한다."""

    # 1. 회원 소유권 및 최신 계산 결과 확인
    context = load_comparison_context(
        db,
        owner_id,
        design_id,
        body,
    )

    sample_limit = validate_market_configuration(
        min_sample_count
    )

    batch, selection, statistics = collect_market_comparison(
        db, context.market_scope, as_of_date, provider=provider,
        rent_limit_won=context.calculated_rent_limit_won, min_sample_count=sample_limit,
        include_quartiles=include_quartiles,
    )

    # 비교 중 설계 변경 여부 재확인
    db.expire_all()

    latest_context = load_comparison_context(
        db,
        owner_id,
        design_id,
        body,
    )

    if latest_context != context:
        raise ApiError(
            409,
            "VERSION_CONFLICT",
            "시장 비교 중 설계 조건이 변경되었습니다.",
        )

    verify_market_release(db, batch)

    # 사용자에게 데이터 제약 및 비교 결과 전달
    warnings = build_market_warnings(
        batch,
        selection,
        statistics,
        sample_limit,
        context.calculated_rent_limit_won,
    )

    if statistics.sample_count == 0:
        status = "NO_DATA"

    elif (
        statistics.comparison_status is None
        or selection.scope_status != "COMPLETE"
        or warnings
    ):
        status = "PARTIAL"

    else:
        status = "OK"

    return MarketCompareResponse(
        design_id=context.design_id,
        version=context.version,
        calculation_id=context.calculation_id,
        status=status,
        comparison_status=statistics.comparison_status,
        monthly_rent_q2_won=(
            statistics.monthly_rent_q2_won
        ),
        monthly_rent_q1_won=statistics.monthly_rent_q1_won,
        monthly_rent_q3_won=statistics.monthly_rent_q3_won,
        comparison_rent_won=(
            context.calculated_rent_limit_won
        ),
        sample_count=statistics.sample_count,
        period_start=batch.period_start,
        period_end=batch.period_end,
        coverage=selection.coverage,
        scope_status=selection.scope_status,
        data_version=batch.data_version,
        warnings=warnings,
    )
