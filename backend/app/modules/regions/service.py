from typing import TYPE_CHECKING
from unicodedata import normalize

from pydantic import ValidationError

from ...api.errors import ApiError
from ...integrations.kakao_local import KakaoLocalClient, KakaoLocalTimeout, KakaoLocalUnavailable, LAST_PAGE, LocalPlace
from .admin_dongs import seoul_admin_dong_codes
from .fixtures import DATA_VERSION, DISTRICTS, PLACES
from .pagination import InvalidCursor, decode_cursor, encode_cursor
from .schemas import District, Place, PlaceCoordinate, Region, RegionHierarchy, SearchPage

if TYPE_CHECKING:
    from ..recommendations.job_snapshot import DevelopmentJobProfile


# 행정안전부 서울 행정동 마스터의 시군구 코드와 이름.
SEOUL_DISTRICT_NAMES = {
    "11110": "종로구", "11140": "중구", "11170": "용산구", "11200": "성동구", "11215": "광진구",
    "11230": "동대문구", "11260": "중랑구", "11290": "성북구", "11305": "강북구", "11320": "도봉구",
    "11350": "노원구", "11380": "은평구", "11410": "서대문구", "11440": "마포구", "11470": "양천구",
    "11500": "강서구", "11530": "구로구", "11545": "금천구", "11560": "영등포구", "11590": "동작구",
    "11620": "관악구", "11650": "서초구", "11680": "강남구", "11710": "송파구", "11740": "강동구",
}
SEOUL_PREFIXES = {"서울", "서울특별시"}
CAPITAL_STATION_PREFIXES = SEOUL_PREFIXES | {"경기", "경기도", "인천", "인천광역시"}


def region_hierarchy(profile: "DevelopmentJobProfile | None" = None) -> RegionHierarchy:
    if profile is not None:
        return _development_hierarchy(profile)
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


def _development_hierarchy(profile: "DevelopmentJobProfile") -> RegionHierarchy:
    provider = profile.housing_provider
    try:
        regions = provider.load_regions()
    except (OSError, ValueError):
        raise ApiError(503, "REGION_DATA_UNAVAILABLE", "지역 목록을 불러올 수 없습니다.") from None
    if not regions or not regions.keys() <= seoul_admin_dong_codes():
        raise ApiError(503, "REGION_DATA_UNAVAILABLE", "지역 목록을 불러올 수 없습니다.")

    districts: dict[str, District] = {}
    for dong_code, dong_name in sorted(regions.items()):
        district_code = dong_code[:5]
        district_name = SEOUL_DISTRICT_NAMES[district_code]
        if district_code not in districts:
            districts[district_code] = District(district_id=district_code, district_name=district_name, dongs=[])
        districts[district_code].dongs.append(Region(
            admin_dong_id=dong_code, dong_name=dong_name, district_id=district_code, district_name=district_name,
        ))
    return RegionHierarchy(items=list(districts.values()), data_version=provider.binding.data_version)


def search_regions(q: str, limit: int, cursor: str | None, secret: str,
                   profile: "DevelopmentJobProfile | None" = None) -> SearchPage[Region]:
    query = _search_query(q).casefold()
    hierarchy = region_hierarchy(profile)
    audience = f"region-search:{hierarchy.data_version}"
    page, _ = _read_cursor(cursor, query, limit, audience, secret, {"region"}, "region")
    matches = [
        dong for district in hierarchy.items for dong in district.dongs
        if any(query in field for field in (dong.admin_dong_id, dong.dong_name, dong.district_id, dong.district_name))
    ]
    start = (page - 1) * limit
    next_cursor = encode_cursor(query, limit, audience, secret, page + 1, "region") if start + limit < len(matches) else None
    return SearchPage(items=matches[start:start + limit], next_cursor=next_cursor)


def search_locations(q: str, limit: int, cursor: str | None, secret: str, client: KakaoLocalClient) -> SearchPage[Place]:
    query = _search_query(q)
    audience = "location-search:kakao-v2" if client.enabled else "location-search:fixtures-v1"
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
        return _public_places(places), has_more
    except KakaoLocalTimeout:
        raise ApiError(504, "LOCATION_TIMEOUT", "주소 검색 요청 시간이 초과되었습니다.") from None
    except (KakaoLocalUnavailable, ValidationError):
        raise ApiError(502, "LOCATION_UPSTREAM_ERROR", "주소 검색 서비스에서 결과를 가져오지 못했습니다.") from None


def _public_places(places: list[LocalPlace]) -> list[Place]:
    return [
        Place(name=place.name, address=place.address,
              coordinate=PlaceCoordinate(longitude=place.longitude, latitude=place.latitude),
              admin_dong_id=place.admin_dong_id if place.admin_dong_id in seoul_admin_dong_codes() else None,
              place_type=place.place_type, line_names=place.line_names or None)
        for place in places
        if place.address.partition(" ")[0] in (CAPITAL_STATION_PREFIXES if place.place_type == "STATION" else SEOUL_PREFIXES)
    ]


def _sample_places(query: str, limit: int, page: int) -> tuple[list[Place], bool]:
    matches = [
        Place(name=name, address=address, coordinate=PlaceCoordinate(longitude=longitude, latitude=latitude),
              place_type="ADDRESS")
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
        return decode_cursor(cursor, query, limit, audience, secret, modes,
                             max_page=None if first == "region" else LAST_PAGE)
    except InvalidCursor:
        if first == "region":
            raise ApiError(400, "INVALID_CURSOR", "지역 검색 페이지 커서를 확인해 주세요.") from None
        raise ApiError(422, "INVALID_QUERY", "주소 검색어와 페이지 커서를 확인해 주세요.") from None
