from ...api.errors import ApiError
from ..designs.weights import FACILITY_CODES
from ..recommendations.schemas import DataStatus
from .detail_fixtures import (
    ADMIN_TO_LEGAL, BOUNDARIES, BOUNDARY_DATA_VERSION, CENTERS, FACILITY_DATA_VERSION, FACILITY_INVENTORY,
    LEGAL_DONG_NAMES, LEGAL_DONG_TRADES, LEGAL_PRICE_DATA_VERSION, LOCAL_TRADES, PRICE_DATA_VERSION, PRICE_PERIOD,
)
from .pagination import InvalidCursor, decode_cursor, encode_cursor
from .prices import filter_transactions, summarize_prices, validate_price_ranges
from .schemas import (
    BoundaryFeature, BoundaryResponse, FacilitiesResponse, Facility, LegalDongPrice, LegalDongPricesResponse, PlaceCoordinate,
    PriceDistributionResponse, PriceFilters, Region,
)
from .service import region_hierarchy


FACILITY_CATEGORIES = frozenset((*FACILITY_CODES, "shopping"))


def get_boundary(dong_id: str) -> BoundaryResponse:
    region = _require_dong(dong_id)
    geometry = BOUNDARIES.get(dong_id)
    if geometry is None:
        raise ApiError(503, "GEOMETRY_UNAVAILABLE", "지역 경계를 불러올 수 없습니다.")
    return BoundaryResponse(boundary=BoundaryFeature(geometry=geometry, properties=region),
                            data_version=BOUNDARY_DATA_VERSION, data_status="ESTIMATED")


def list_facilities(dong_id: str, category: str | None, limit: int, cursor: str | None, secret: str,
                    ) -> FacilitiesResponse:
    _require_dong(dong_id)
    categories = _requested_categories(category)
    if not FACILITY_INVENTORY:
        raise ApiError(503, "DATA_UNAVAILABLE", "생활시설 데이터를 불러올 수 없습니다.")
    items, status = _facility_results(dong_id, categories)

    audience = f"region-facilities:{FACILITY_DATA_VERSION}:{dong_id}"
    query = ",".join(sorted(categories))
    try:
        page = decode_cursor(cursor, query, limit, audience, secret, {"facility"})[0] if cursor is not None else 1
    except InvalidCursor:
        raise ApiError(422, "INVALID_INPUT", "생활시설 조회 커서를 확인해 주세요.") from None
    start = (page - 1) * limit
    next_cursor = (encode_cursor(query, limit, audience, secret, page + 1, "facility")
                   if start + limit < len(items) else None)
    return FacilitiesResponse(items=items[start:start + limit], next_cursor=next_cursor,
                              data_status=status, data_version=FACILITY_DATA_VERSION)


def _requested_categories(category: str | None) -> frozenset[str]:
    if category is None:
        return FACILITY_CATEGORIES
    code = category.strip().lower()
    if code == "food":
        return frozenset({"restaurant", "cafe"})
    if code not in FACILITY_CATEGORIES:
        raise ApiError(422, "INVALID_INPUT", "생활시설 분류를 확인해 주세요.")
    return frozenset({code})


def _facility_results(dong_id: str, categories: frozenset[str]) -> tuple[list[Facility], DataStatus]:
    inventory = FACILITY_INVENTORY.get(dong_id, {})
    records = [(code, name) for code, facilities in inventory.items() for name in facilities]
    longitude, latitude = CENTERS[dong_id]
    items = [
        Facility(facility_id=f"fixture-{dong_id}-{code}-{number}", name=name, category=code,
                 coordinate=PlaceCoordinate(longitude=round(longitude + number * 0.0002, 6), latitude=latitude))
        for number, (code, name) in enumerate(records, start=1) if code in categories
    ]
    if items:
        return items, "ESTIMATED"
    return [], "NO_FACILITY" if categories.issubset(inventory) else "MISSING_DATA"


def get_price_distribution(dong_id: str, filters: PriceFilters) -> PriceDistributionResponse:
    _require_dong(dong_id)
    validate_price_ranges(filters)
    matching_trades = filter_transactions(LOCAL_TRADES.get(dong_id, ()), filters)
    return PriceDistributionResponse(distribution=summarize_prices(matching_trades, PRICE_PERIOD),
                                     data_version=PRICE_DATA_VERSION)


def get_legal_dong_prices(dong_id: str, filters: PriceFilters) -> LegalDongPricesResponse:
    _require_dong(dong_id)
    validate_price_ranges(filters)
    items = [
        LegalDongPrice(
            legal_dong_id=code, legal_dong_name=LEGAL_DONG_NAMES[code],
            distribution=summarize_prices(filter_transactions(LEGAL_DONG_TRADES.get(code, ()), filters), PRICE_PERIOD),
        )
        for code in dict.fromkeys(ADMIN_TO_LEGAL.get(dong_id, ()))
    ]
    return LegalDongPricesResponse(items=items, data_version=LEGAL_PRICE_DATA_VERSION)


def _require_dong(dong_id: str) -> Region:
    for district in region_hierarchy().items:
        for dong in district.dongs:
            if dong.admin_dong_id == dong_id:
                return dong
    raise ApiError(404, "REGION_NOT_FOUND", "등록된 행정동을 찾을 수 없습니다.")
