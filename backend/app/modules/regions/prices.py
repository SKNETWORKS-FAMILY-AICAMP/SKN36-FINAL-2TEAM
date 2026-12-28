from datetime import date
from math import isfinite

from ...api.errors import ApiError
from ..recommendations.fixtures import Trade
from .schemas import PriceDistribution, PriceFilters


MIN_PRICE_SAMPLES = 30


def filter_transactions(trades: tuple[Trade, ...], filters: PriceFilters) -> list[Trade]:
    return [
        row for row in trades
        if (filters.housing_types is None or row.housing_type in filters.housing_types)
        and (row.deposit >= filters.min_deposit)
        and (filters.max_deposit is None or row.deposit <= filters.max_deposit)
        and (filters.min_area_m2 is None or row.area_m2 >= filters.min_area_m2)
        and (filters.max_area_m2 is None or row.area_m2 <= filters.max_area_m2)
    ]


def validate_price_ranges(filters: PriceFilters) -> None:
    min_area, max_area = filters.min_area_m2, filters.max_area_m2
    if (filters.min_deposit < 0
            or (filters.max_deposit is not None and filters.max_deposit < filters.min_deposit)
            or any(value is not None and (not isfinite(value) or value <= 0) for value in (min_area, max_area))
            or (min_area is not None and max_area is not None and min_area > max_area)):
        raise ApiError(422, "INVALID_RANGE", "보증금과 전용면적 범위를 확인해 주세요.")


def summarize_prices(trades: list[Trade], period: tuple[date, date]) -> PriceDistribution:
    count = sum(row.count for row in trades)
    distribution = PriceDistribution(sample_count=count, period_start=period[0], period_end=period[1],
                                     data_status="MISSING_DATA")
    if count == 0:
        return distribution
    if count < MIN_PRICE_SAMPLES:
        return distribution.model_copy(update={"data_status": "INSUFFICIENT_SAMPLE"})

    deposit = _quartiles([(row.deposit, row.count) for row in trades], count)
    rent = _quartiles([(row.rent, row.count) for row in trades], count)
    return PriceDistribution(
        sample_count=count, period_start=period[0], period_end=period[1], data_status="ESTIMATED",
        deposit_p25=deposit[0], deposit_median=deposit[1], deposit_p75=deposit[2],
        rent_p25=rent[0], rent_median=rent[1], rent_p75=rent[2],
    )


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
