
from dataclasses import dataclass
from typing import Literal

from .trade_repository import RentBin


ComparisonStatus = Literal["SHORT", "SUFFICIENT"]


@dataclass(frozen=True)
class MarketStatistics:
    sample_count: int
    monthly_rent_q2_won: int | None
    comparison_status: ComparisonStatus | None


def rent_at_index(
    histogram: tuple[RentBin, ...],
    index: int,
) -> int:
    """누적 거래 빈도에서 정렬된 거래의 위치를 찾는다."""

    cumulative = 0

    for item in histogram:
        cumulative += item.sample_count

        if index < cumulative:
            return item.monthly_rent_won

    raise ValueError("거래 인덱스가 범위를 벗어났습니다.")


def calculate_market_q2(
    histogram: tuple[RentBin, ...],
) -> int | None:
    """거래 빈도를 반영한 정확한 월세 중앙값 계산."""

    if not histogram:
        return None

    for item in histogram:
        if (
            type(item.monthly_rent_won) is not int
            or item.monthly_rent_won <= 0
            or type(item.sample_count) is not int
            or item.sample_count <= 0
        ):
            raise ValueError("유효하지 않은 거래 집계입니다.")

    ordered = tuple(
        sorted(
            histogram,
            key=lambda item: item.monthly_rent_won,
        )
    )

    total = sum(
        item.sample_count
        for item in ordered
    )

    left = rent_at_index(
        ordered,
        (total - 1) // 2,
    )

    right = rent_at_index(
        ordered,
        total // 2,
    )

    # 원 단위 정수 반환: 0.5원은 올림 처리한다.
    return (left + right + 1) // 2


def compare_budget_to_market(
    histogram: tuple[RentBin, ...],
    calculated_rent_limit_won: int | None,
    *,
    min_sample_count: int,
) -> MarketStatistics:
    """유효한 거래 표본을 사용하여 가용 예산과 Q2를 비교한다."""

    if (
        type(min_sample_count) is not int
        or min_sample_count < 1
    ):
        raise ValueError("최소 표본 수는 양의 정수여야 합니다.")

    if calculated_rent_limit_won is not None and (
        type(calculated_rent_limit_won) is not int
        or calculated_rent_limit_won < 0
    ):
        raise ValueError("가용 월세 상한이 올바르지 않습니다.")

    q2 = calculate_market_q2(histogram)

    sample_count = sum(
        item.sample_count
        for item in histogram
    )

    if sample_count < min_sample_count:
        return MarketStatistics(
            sample_count=sample_count,
            monthly_rent_q2_won=None,
            comparison_status=None,
        )

    if q2 is None or calculated_rent_limit_won is None:
        status = None

    elif calculated_rent_limit_won < q2:
        status = "SHORT"

    else:
        status = "SUFFICIENT"

    return MarketStatistics(
        sample_count=sample_count,
        monthly_rent_q2_won=q2,
        comparison_status=status,
    )
