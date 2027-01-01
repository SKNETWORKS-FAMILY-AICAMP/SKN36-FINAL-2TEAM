
from dataclasses import dataclass
from typing import Literal

from .trade_repository import RentBin


ComparisonStatus = Literal["SHORT", "SUFFICIENT"]


@dataclass(frozen=True)
class MarketStatistics:
    sample_count: int
    monthly_rent_q2_won: int | None
    comparison_status: ComparisonStatus | None
    monthly_rent_q1_won: int | None = None
    monthly_rent_q3_won: int | None = None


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

    ordered = _ordered_histogram(histogram)
    return _percentile(ordered, 1, 2) if ordered else None


def _ordered_histogram(histogram: tuple[RentBin, ...]) -> tuple[RentBin, ...]:
    for item in histogram:
        if (
            type(item.monthly_rent_won) is not int
            or item.monthly_rent_won <= 0
            or type(item.sample_count) is not int
            or item.sample_count <= 0
        ):
            raise ValueError("유효하지 않은 거래 집계입니다.")

    return tuple(sorted(histogram, key=lambda item: item.monthly_rent_won))


def _percentile(ordered: tuple[RentBin, ...], numerator: int, denominator: int) -> int:
    """Interpolate in frequency order using the existing median's won rounding rule."""
    total = sum(item.sample_count for item in ordered)
    index, fraction = divmod((total - 1) * numerator, denominator)
    left = rent_at_index(ordered, index)
    right = rent_at_index(ordered, index + 1) if fraction else left
    return (left * (denominator - fraction) + right * fraction + denominator // 2) // denominator


def compare_budget_to_market(
    histogram: tuple[RentBin, ...],
    calculated_rent_limit_won: int | None,
    *,
    min_sample_count: int,
    include_quartiles: bool = False,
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

    ordered = _ordered_histogram(histogram)
    q2 = _percentile(ordered, 1, 2) if ordered else None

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
        monthly_rent_q1_won=_percentile(ordered, 1, 4) if include_quartiles else None,
        monthly_rent_q3_won=_percentile(ordered, 3, 4) if include_quartiles else None,
    )
