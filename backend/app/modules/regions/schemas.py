from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from ..designs.schemas import HousingType
from ..recommendations.schemas import DataStatus


class Region(BaseModel):
    admin_dong_id: str
    dong_name: str
    district_id: str
    district_name: str


class District(BaseModel):
    district_id: str
    district_name: str
    dongs: list[Region]


class RegionHierarchy(BaseModel):
    items: list[District]
    data_version: str


class SearchPage[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


class PlaceCoordinate(BaseModel):
    longitude: Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False)]
    latitude: Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]


class Place(BaseModel):
    name: str
    address: str
    coordinate: PlaceCoordinate
    admin_dong_id: str | None = None


type LinearRing = tuple[tuple[float, float], ...]


class Polygon(BaseModel):
    type: Literal["Polygon"] = "Polygon"
    coordinates: tuple[LinearRing, ...]


class MultiPolygon(BaseModel):
    type: Literal["MultiPolygon"] = "MultiPolygon"
    coordinates: tuple[tuple[LinearRing, ...], ...]


class BoundaryFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: Annotated[Polygon | MultiPolygon, Field(discriminator="type")]
    properties: Region


class BoundaryResponse(BaseModel):
    boundary: BoundaryFeature
    data_version: str
    data_status: DataStatus


class Facility(BaseModel):
    facility_id: str
    name: str
    category: str
    coordinate: PlaceCoordinate
    address: str | None = None


class FacilitiesResponse(SearchPage[Facility]):
    data_status: DataStatus
    data_version: str


class PriceFilters(BaseModel):
    housing_types: list[HousingType] | None = None
    min_deposit: int = 0
    max_deposit: int | None = None
    min_area_m2: float | None = None
    max_area_m2: float | None = None


class PriceDistribution(BaseModel):
    sample_count: int
    deposit_p25: int | None = None
    deposit_median: int | None = None
    deposit_p75: int | None = None
    rent_p25: int | None = None
    rent_median: int | None = None
    rent_p75: int | None = None
    period_start: date
    period_end: date
    data_status: DataStatus


class PriceDistributionResponse(BaseModel):
    distribution: PriceDistribution
    data_version: str


class LegalDongPrice(BaseModel):
    legal_dong_id: str
    legal_dong_name: str
    distribution: PriceDistribution


class LegalDongPricesResponse(BaseModel):
    items: list[LegalDongPrice]
    data_version: str
