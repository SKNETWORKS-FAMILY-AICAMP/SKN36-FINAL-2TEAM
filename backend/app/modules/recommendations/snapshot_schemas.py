from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from ..designs.schemas import Coordinate


class OtherRecommendationItem(BaseModel):
    admin_dong_id: str
    dong_name: str
    district_name: str
    total_rank: int
    average_commute_minutes: float | None
    housing_score: float | None
    commute_score: float | None
    infrastructure_score: float | None
    deposit_median_won: int | None = Field(ge=0)
    monthly_rent_median_won: int | None = Field(ge=0)
    sample_count: int | None = Field(ge=0)
    matching_trade_count: int | None = Field(ge=0)
    estimated_trade_count: int | None = Field(ge=0)


class OtherRecommendations(BaseModel):
    items: list[OtherRecommendationItem]
    next_cursor: str | None
    data_version: str


class RouteCoordinate(Coordinate):
    longitude: float = Field(ge=-180, le=180)
    latitude: float = Field(ge=-90, le=90)


class RouteSegment(BaseModel):
    mode: str
    line_name: str | None = None
    boarding_name: str | None = None
    alighting_name: str | None = None
    duration_minutes: float = Field(ge=0)
    coordinates: list[RouteCoordinate]


class SavedRoute(BaseModel):
    route_no: int = Field(ge=1, le=3)
    duration_minutes: float = Field(ge=0)
    segments: list[RouteSegment] = Field(min_length=1)


class RecommendationRoutes(BaseModel):
    routes: list[SavedRoute] = Field(max_length=3)
    data_status: str
    data_version: str
    reference_time: datetime
    commute_method_version: str


class HistoryEntry(BaseModel):
    job_id: UUID
    created_at: datetime
    pinned: bool
    conditions: dict
    budget: dict
    weights: dict
    lifestyle_type: str
    top_items: list[dict]
    data_version: str


class RecommendationHistory(BaseModel):
    recent: list[HistoryEntry]
    pinned: list[HistoryEntry]
    recent_limit: int = 10
    pinned_limit: int = 5


class HistoryDetail(BaseModel):
    recommendation: HistoryEntry


class PinResponse(BaseModel):
    job_id: UUID
    pinned: bool
