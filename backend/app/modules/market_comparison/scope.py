
from pydantic import ValidationError

from ...api.errors import ApiError
from ..designs.models import Design
from ..designs.schemas import Housing, Location
from .schemas import MarketCoordinate, MarketScope


def build_market_scope(draft: Design) -> MarketScope:
    """저장된 설계에서 시장 비교에 필요한 조건만 추출한다."""

    if draft.housing is None:
        raise ApiError(
            422,
            "INCOMPLETE_DESIGN",
            "주거 조건을 입력해 주세요.",
        )

    try:
        housing = Housing.model_validate(draft.housing)

        location = Location.model_validate(
            draft.location or {}
        )

        if (
            location.destination is None
            or location.max_commute_minutes is None
        ):
            raise ApiError(
                422,
                "INCOMPLETE_DESIGN",
                "통근 목적지와 최대 통근시간을 입력해 주세요.",
            )

        # 희망 지역, 최소 보증금, 희망 월세는
        # 시장 거래 표본을 제한하지 않는다.
        return MarketScope(
            housing_types=list(
                dict.fromkeys(housing.housing_types)
            ),
            max_deposit_won=housing.max_deposit,
            min_area_m2=housing.min_area_m2,
            max_area_m2=housing.max_area_m2,
            destination=MarketCoordinate(
                lat=location.destination.latitude,
                lon=location.destination.longitude,
            ),
            max_commute_minutes=location.max_commute_minutes,
        )

    except ValidationError as exc:
        raise ApiError(
            422,
            "INVALID_MARKET_SCOPE",
            "저장된 주거 및 통근 조건을 확인해 주세요.",
        ) from exc
