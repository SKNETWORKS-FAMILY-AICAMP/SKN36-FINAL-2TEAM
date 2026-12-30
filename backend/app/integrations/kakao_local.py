from dataclasses import dataclass
from typing import Literal

import httpx
from pydantic import BaseModel


PLACE_PAGE_SIZE = 15
LAST_PAGE = 45
SearchType = Literal["address", "keyword"]
PlaceType = Literal["STATION", "BUILDING", "ADDRESS"]


class KakaoLocalUnavailable(Exception):
    pass


class KakaoLocalTimeout(Exception):
    pass


class _Address(BaseModel):
    h_code: str = ""


class _RoadAddress(BaseModel):
    address_name: str = ""


class _Document(BaseModel):
    address_name: str = ""
    address_type: str = ""
    road_address_name: str = ""
    place_name: str = ""
    category_group_code: str = ""
    category_name: str = ""
    address: _Address | None = None
    road_address: _RoadAddress | None = None
    x: str
    y: str


class _Meta(BaseModel):
    is_end: bool


class _SearchResponse(BaseModel):
    documents: list[_Document]
    meta: _Meta


@dataclass(frozen=True)
class LocalPlace:
    name: str
    address: str
    longitude: float
    latitude: float
    admin_dong_id: str | None
    place_type: PlaceType
    line_names: tuple[str, ...] = ()


class KakaoLocalClient:
    def __init__(self, client: httpx.Client, api_key: str) -> None:
        self.client = client
        self.api_key = api_key

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def search(self, query: str, size: int, page: int, kind: SearchType) -> tuple[list[LocalPlace], bool]:
        params = {"query": query, "size": size, "page": page}
        if kind == "address":
            params["analyze_type"] = "exact"
        try:
            response = self.client.get(
                f"https://dapi.kakao.com/v2/local/search/{kind}.json",
                params=params, headers={"Authorization": f"KakaoAK {self.api_key}"},
            )
            response.raise_for_status()
            data = _SearchResponse.model_validate(response.json())
            places = [_place(document, kind) for document in data.documents
                      if kind == "keyword" or document.address_type in {"REGION_ADDR", "ROAD_ADDR"}]
        except httpx.TimeoutException:
            raise KakaoLocalTimeout from None
        except (httpx.HTTPError, ValueError):
            raise KakaoLocalUnavailable from None
        return places, not data.meta.is_end and page < LAST_PAGE


def _place(document: _Document, kind: SearchType) -> LocalPlace:
    road_address = document.road_address.address_name if document.road_address else document.road_address_name
    address = (road_address or document.address_name).strip()
    name = document.place_name.strip() or address
    admin_dong_id = (document.address.h_code or None) if document.address else None
    place_type: PlaceType = "ADDRESS"
    line_names: tuple[str, ...] = ()
    if kind == "keyword":
        categories = tuple(part.strip() for part in document.category_name.split(">"))
        if document.category_group_code == "SW8":
            place_type = "STATION"
            line_names = tuple(part for part in categories if part.endswith(("선", "철도", "경전철", "라인")))
        elif "부동산" in categories and any("건물" in part or "빌딩" in part for part in categories):
            place_type = "BUILDING"
    return LocalPlace(name, address, float(document.x), float(document.y), admin_dong_id, place_type, line_names)
