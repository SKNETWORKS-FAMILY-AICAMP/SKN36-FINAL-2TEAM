from datetime import date

from ..recommendations.fixtures import CANDIDATES
from .prices import PriceSample
from .schemas import LinearRing, MultiPolygon, Polygon


BOUNDARY_DATA_VERSION = "api_design_v3-boundary-fixtures-v1"
FACILITY_DATA_VERSION = "api_design_v3-facility-fixtures-v1"
PRICE_DATA_VERSION = "api_design_v3-price-fixtures-v1"
LEGAL_PRICE_DATA_VERSION = "api_design_v3-legal-price-fixtures-v1"
PRICE_PERIOD = (date(2026, 10, 1), date(2026, 10, 31))

# The same synthetic representative points and local transaction groups used by recommendation.
CENTERS = {candidate.code: (candidate.longitude, candidate.latitude) for candidate in CANDIDATES}
LOCAL_TRADES = {
    candidate.code: tuple(
        PriceSample(row.housing_type, row.deposit, row.rent, row.area_m2, row.count, "MONTHLY_RENT")
        for row in candidate.trades
    )
    for candidate in CANDIDATES
}

# The crosswalk and October transaction groups are synthetic. Transactions are
# keyed only by legal dong so both administrative dongs see the same statistics.
ADMIN_TO_LEGAL = {
    "1162052500": ("1162010100",),
    "1162054500": ("1162010100",),
    "1159053000": ("1159010200",),
}
LEGAL_DONG_NAMES = {"1162010100": "봉천동", "1159010200": "상도동"}
LEGAL_DONG_TRADES = {
    "1162010100": (
        PriceSample("APARTMENT", 8_000_000, 420_000, 24, 20, "MONTHLY_RENT"),
        PriceSample("APARTMENT", 10_000_000, 500_000, 30, 16, "MONTHLY_RENT"),
        PriceSample("MULTI_FAMILY", 7_000_000, 350_000, 23, 8, "MONTHLY_RENT"),
    ),
    "1159010200": (PriceSample("APARTMENT", 11_000_000, 500_000, 25, 32, "MONTHLY_RENT"),),
}


def _rectangle(x: float, y: float) -> LinearRing:
    west, east = round(x - 0.002, 6), round(x + 0.002, 6)
    south, north = round(y - 0.002, 6), round(y + 0.002, 6)
    return ((west, south), (east, south), (east, north), (west, north), (west, south))


# Synthetic shapes cover both GeoJSON geometry types. The second part of the
# MultiPolygon is separated from its main rectangle.
BOUNDARIES = {
    code: Polygon(coordinates=(_rectangle(x, y),)) for code, (x, y) in CENTERS.items()
}
BOUNDARIES["1159053000"] = MultiPolygon(coordinates=(
    (_rectangle(*CENTERS["1159053000"]),), (_rectangle(126.966, 37.50),),
))

# A key with an empty tuple means its category was checked and no facility was
# found. An absent key means the sample has no coverage for that category.
FACILITY_INVENTORY = {
    "1111051500": {"hospital": ("테스트 청운효자 의원",), "pharmacy": ("테스트 청운효자 약국",)},
    "1111053000": {"restaurant": ("테스트 사직 식당",), "cafe": ("테스트 사직 카페",)},
    "1159052000": {"mart": ("테스트 노량진 마트",), "laundry": ("테스트 노량진 세탁소",)},
    "1159053000": {"hospital": ("테스트 상도 의원",), "restaurant": ("테스트 상도 식당",)},
    "1162052500": {"hospital": ("테스트 보라매 의원",), "pharmacy": (),
                   "restaurant": ("테스트 보라매 식당",), "cafe": ("테스트 보라매 카페",)},
    "1162054500": {"convenience_store": ("테스트 청림 편의점",), "cafe": ("테스트 청림 카페",)},
    "1162056500": {"pharmacy": ("테스트 성현 약국",), "fitness": ("테스트 성현 체육시설",)},
}
