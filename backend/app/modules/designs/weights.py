from decimal import Decimal
from typing import Literal

from ...api.errors import ApiError
from .lifestyle_schemas import Weights


FACILITY_CODES = (
    "study_cafe", "bookstore", "academy", "hospital", "pharmacy", "fitness", "mart", "laundry",
    "convenience_store", "entertainment", "restaurant", "cafe", "animal_hospital", "gas_station",
)
WEIGHT_UNITS = 1_000_000
Priority = Literal["housing", "commute", "life"]
PriorityOrder = tuple[Priority, Priority, Priority]


def upper_weights(order: PriorityOrder) -> dict[Priority, float]:
    return dict(zip(order, (0.50, 0.30, 0.20), strict=True))


def normalize_weights(weights: Weights) -> Weights:
    top = _normalize_group({
        "housing_cost_weight": weights.housing_cost_weight, "commute_weight": weights.commute_weight,
        "facility_weight": weights.facility_weight,
    })
    facilities = weights.facility_weights or {}
    if set(facilities).difference(FACILITY_CODES):
        raise ApiError(422, "INVALID_WEIGHTS", "지원하는 생활시설 코드만 입력해 주세요.")
    if any(not 0 <= value <= 1 for value in facilities.values()):
        raise ApiError(422, "INVALID_WEIGHTS", "가중치는 0 이상 1 이하로 입력해 주세요.")
    facility_weights = _normalize_group(facilities) if top["facility_weight"] > 0 else None
    return Weights(**top, facility_weights=facility_weights)


def _normalize_group(weights: dict[str, float | Decimal]) -> dict[str, float]:
    if any(not 0 <= value <= 1 for value in weights.values()):
        raise ApiError(422, "INVALID_WEIGHTS", "가중치는 0 이상 1 이하로 입력해 주세요.")
    decimal_weights = {key: Decimal(str(value)) for key, value in weights.items()}
    total = sum(decimal_weights.values())
    if not total:
        raise ApiError(422, "INVALID_WEIGHTS", "활성화된 가중치 그룹에는 0보다 큰 값이 필요합니다.")

    scaled = {key: value * WEIGHT_UNITS / total for key, value in decimal_weights.items()}
    units = {key: int(value) for key, value in scaled.items()}
    remainder = WEIGHT_UNITS - sum(units.values())
    ranked = sorted(units, key=lambda key: (units[key] - scaled[key], key))
    for key in ranked[:remainder]:
        units[key] += 1
    return {key: value / WEIGHT_UNITS for key, value in units.items()}
