from ...api.errors import ApiError
from ..regions.admin_dongs import seoul_admin_dong_codes
from ..regions.region_codes import seoul_region_codes
from .schemas import Location


def validate_location(location: Location) -> None:
    point = location.destination
    minutes = location.max_commute_minutes
    codes = location.selected_dong_ids
    if ((codes and not seoul_admin_dong_codes().issuperset(codes))
            or (point is not None and not (-180 <= point.longitude <= 180 and -90 <= point.latitude <= 90))
            or (minutes is not None and not 1 <= minutes <= 180)):
        raise ApiError(422, "INVALID_LOCATION", "서울 행정동 코드, 목적지 좌표 또는 통근시간을 확인해 주세요.")

    if location.region_selections:
        codes_by_level = seoul_region_codes()
        if any(item.region_code not in codes_by_level[item.region_level] for item in location.region_selections):
            raise ApiError(422, "INVALID_LOCATION", "희망 지역의 서울 지역 코드와 구분을 확인해 주세요.")
