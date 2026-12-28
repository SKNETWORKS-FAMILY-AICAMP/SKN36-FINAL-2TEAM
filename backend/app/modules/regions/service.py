from unicodedata import normalize

from pydantic import ValidationError

from ...api.errors import ApiError
from ...integrations.kakao_local import KakaoLocalClient, KakaoLocalTimeout, KakaoLocalUnavailable, LAST_PAGE, LocalPlace
from .admin_dongs import seoul_admin_dong_codes
from .fixtures import DATA_VERSION, DISTRICTS, PLACES
from .pagination import InvalidCursor, decode_cursor, encode_cursor
from .schemas import District, Place, PlaceCoordinate, Region, RegionHierarchy, SearchPage


def region_hierarchy() -> RegionHierarchy:
    if not DISTRICTS:
        raise ApiError(503, "REGION_DATA_UNAVAILABLE", "지역 목록을 불러올 수 없습니다.")
    items = [
        District(district_id=code, district_name=name, dongs=[
            Region(admin_dong_id=dong_code, dong_name=dong_name, district_id=code, district_name=name)
            for dong_code, dong_name in dongs
        ])
        for code, name, dongs in DISTRICTS
    ]
    return RegionHierarchy(items=items, data_version=DATA_VERSION)


def search_regions(q: str, limit: int, cursor: str | None, secret: str) -> SearchPage[Region]:
    query = _search_query(q).casefold()
    audience = f"region-search:{DATA_VERSION}"
    page, _ = _read_cursor(cursor, query, limit, audience, secret, {"region"}, "region")
    matches = [
        dong for district in region_hierarchy().items for dong in district.dongs
        if any(query in field for field in (dong.admin_dong_id, dong.dong_name, dong.district_id, dong.district_name))
    ]
    start = (page - 1) * limit
    next_cursor = encode_cursor(query, limit, audience, secret, page + 1, "region") if start + limit < len(matches) else None
    return SearchPage(items=matches[start:start + limit], next_cursor=next_cursor)


def search_locations(q: str, limit: int, cursor: str | None, secret: str, client: KakaoLocalClient) -> SearchPage[Place]:
    query = _search_query(q)
    audience = "location-search:kakao" if client.enabled else "location-search:fixtures-v1"
    modes = {"address", "keyword"} if client.enabled else {"sample"}
    page, kind = _read_cursor(cursor, query, limit, audience, secret, modes, "address" if client.enabled else "sample")
    if client.enabled:
        items, has_more = _kakao_places(client, query, limit, page, kind)
        if cursor is None and not items and not has_more:
            kind = "keyword"
            items, has_more = _kakao_places(client, query, limit, page, kind)
    else:
        items, has_more = _sample_places(query, limit, page)
    next_cursor = encode_cursor(query, limit, audience, secret, page + 1, kind) if has_more else None
    return SearchPage(items=items, next_cursor=next_cursor)


def _kakao_places(client: KakaoLocalClient, query: str, limit: int, page: int, kind: str) -> tuple[list[Place], bool]:
    try:
        places, has_more = client.search(query, limit, page, "address" if kind == "address" else "keyword")
        return _seoul_places(places), has_more
    except KakaoLocalTimeout:
        raise ApiError(504, "LOCATION_TIMEOUT", "주소 검색 요청 시간이 초과되었습니다.") from None
    except (KakaoLocalUnavailable, ValidationError):
        raise ApiError(502, "LOCATION_UPSTREAM_ERROR", "주소 검색 서비스에서 결과를 가져오지 못했습니다.") from None


def _seoul_places(places: list[LocalPlace]) -> list[Place]:
    return [
        Place(name=place.name, address=place.address,
              coordinate=PlaceCoordinate(longitude=place.longitude, latitude=place.latitude),
              admin_dong_id=place.admin_dong_id if place.admin_dong_id in seoul_admin_dong_codes() else None)
        for place in places if place.address.partition(" ")[0] in {"서울", "서울특별시"}
    ]


def _sample_places(query: str, limit: int, page: int) -> tuple[list[Place], bool]:
    matches = [
        Place(name=name, address=address, coordinate=PlaceCoordinate(longitude=longitude, latitude=latitude))
        for name, address, longitude, latitude in PLACES if query in name or query in address
    ]
    start = (page - 1) * limit
    return matches[start:start + limit], start + limit < len(matches)


def _search_query(value: str) -> str:
    query = " ".join(normalize("NFKC", value).split())
    if not 1 <= len(query) <= 100:
        raise ApiError(422, "INVALID_QUERY", "검색어를 1~100자로 입력해 주세요.")
    return query


def _read_cursor(cursor: str | None, query: str, limit: int, audience: str, secret: str,
                 modes: set[str], first: str) -> tuple[int, str]:
    if cursor is None:
        return 1, first
    try:
        return decode_cursor(cursor, query, limit, audience, secret, modes, max_page=LAST_PAGE)
    except InvalidCursor:
        if first == "region":
            raise ApiError(400, "INVALID_CURSOR", "지역 검색 페이지 커서를 확인해 주세요.") from None
        raise ApiError(422, "INVALID_QUERY", "주소 검색어와 페이지 커서를 확인해 주세요.") from None
