from collections import Counter
from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Literal

from ...api.errors import ApiError
from .schemas import PriceBin, PriceDistribution, PriceFilters, PriceHistograms


MIN_PRICE_SAMPLES = 30
MONTHLY_RENT_BIN_WON = 100_000
DEPOSIT_BIN_WON = 5_000_000
JEONSE_BIN_WON = 10_000_000


@dataclass(frozen=True)
class PriceSample:
    housing_type: str
    deposit: int
    rent: int
    area_m2: float | None
    count: int
    rent_type: Literal["MONTHLY_RENT", "JEONSE"]
    estimated_assignment: bool = False


def filter_transactions(
    trades: tuple[PriceSample, ...], filters: PriceFilters,
) -> tuple[list[PriceSample], int]:
    candidates = [
        row for row in trades
        if (filters.housing_types is None or row.housing_type in filters.housing_types)
        and (row.deposit >= filters.min_deposit)
        and (filters.max_deposit is None or row.deposit <= filters.max_deposit)
    ]
    if filters.min_area_m2 is None and filters.max_area_m2 is None:
        return candidates, 0
    matching = [
        row for row in candidates
        if row.area_m2 is not None
        and (filters.min_area_m2 is None or row.area_m2 >= filters.min_area_m2)
        and (filters.max_area_m2 is None or row.area_m2 <= filters.max_area_m2)
    ]
    return matching, sum(row.count for row in candidates) - sum(row.count for row in matching)


def validate_price_ranges(filters: PriceFilters) -> None:
    min_area, max_area = filters.min_area_m2, filters.max_area_m2
    if (filters.min_deposit < 0
            or (filters.max_deposit is not None and filters.max_deposit < filters.min_deposit)
            or any(value is not None and (not isfinite(value) or value <= 0) for value in (min_area, max_area))
            or (min_area is not None and max_area is not None and min_area > max_area)):
        raise ApiError(422, "INVALID_RANGE", "보증금과 전용면적 범위를 확인해 주세요.")


def summarize_prices(
    trades: list[PriceSample], period: tuple[date, date], *,
    area_excluded_count: int, source_available: bool, sample_scope: Literal["ADMIN_DONG", "LEGAL_DONG"],
) -> PriceDistribution:
    count = sum(row.count for row in trades)
    monthly = [row for row in trades if row.rent_type == "MONTHLY_RENT"]
    jeonse = [row for row in trades if row.rent_type == "JEONSE"]
    monthly_rents = [(row.rent, row.count) for row in monthly]
    monthly_deposits = [(row.deposit, row.count) for row in monthly]
    monthly_count = sum(row.count for row in monthly)
    distribution = PriceDistribution(
        sample_count=count, local_trade_count=count, expanded_trade_count=0,
        area_excluded_count=area_excluded_count, sample_scope=sample_scope,
        estimated_trade_count=sum(row.count for row in trades if row.estimated_assignment),
        period_start=period[0], period_end=period[1],
        data_status="MISSING_DATA" if not source_available else "ESTIMATED",
        histograms=PriceHistograms(
            monthly_rent=_histogram(monthly_rents, MONTHLY_RENT_BIN_WON),
            deposit=_histogram(monthly_deposits, DEPOSIT_BIN_WON),
            jeonse=_histogram([(row.deposit, row.count) for row in jeonse], JEONSE_BIN_WON),
        ),
    )
    if 0 < count < MIN_PRICE_SAMPLES:
        return distribution.model_copy(update={"data_status": "INSUFFICIENT_SAMPLE"})
    if monthly_count >= MIN_PRICE_SAMPLES:
        deposit = _quartiles(monthly_deposits, monthly_count)
        rent = _quartiles(monthly_rents, monthly_count)
        return distribution.model_copy(update={
            "deposit_p25": deposit[0], "deposit_median": deposit[1], "deposit_p75": deposit[2],
            "rent_p25": rent[0], "rent_median": rent[1], "rent_p75": rent[2],
        })
    return distribution


def _histogram(values: list[tuple[int, int]], width: int) -> list[PriceBin]:
    buckets: Counter[int] = Counter()
    for amount, count in values:
        buckets[(amount // width) * width] += count
    return [
        PriceBin(min_won=lower, upper_exclusive_won=lower + width, count=count)
        for lower, count in sorted(buckets.items())
    ]


def _quartiles(value_counts: list[tuple[int, int]], count: int) -> tuple[int, int, int]:
    # Nearest rank, counting each represented contract without expanding the grouped rows.
    ordered = sorted(value_counts)
    ranks = [(count * percentile + 99) // 100 for percentile in (25, 50, 75)]
    index, cumulative = 0, ordered[0][1]
    quartiles = []
    for rank in ranks:
        while cumulative < rank:
            index += 1
            cumulative += ordered[index][1]
        quartiles.append(ordered[index][0])
    return quartiles[0], quartiles[1], quartiles[2]
