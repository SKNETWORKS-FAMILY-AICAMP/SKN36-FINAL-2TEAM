from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from ..designs.schemas import Coordinate, DesignInput


JobStatus = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"]
DataStatus = Literal["AVAILABLE", "ESTIMATED", "NO_FACILITY", "INSUFFICIENT_SAMPLE", "ROUTE_UNAVAILABLE",
                     "MISSING_DATA", "NOT_APPLICABLE", "NOT_VERIFIED"]
Scope = Literal["SELECTED", "SEOUL"]
ListType = Literal["DEFAULT", "WITHIN_LIMITS"]


class CandidateRequest(DesignInput):
    revision_id: UUID


class RecommendationRequest(CandidateRequest):
    weight_id: UUID | None = None


class Warning(BaseModel):
    code: str
    message: str
    data_status: DataStatus | None = None


class CandidateResponse(BaseModel):
    candidate_count: int
    selected_count: int
    data_version: str
    warnings: list[Warning]


class Job(BaseModel):
    job_id: UUID
    job_type: Literal["RECOMMENDATION"] = "RECOMMENDATION"
    status: JobStatus
    progress: int | None = None
    stage: str | None = None
    error_code: str | None = None
    created_at: datetime
    finished_at: datetime | None = None
    commute_reference_time: datetime | None = Field(default=None, exclude_if=lambda value: value is None)


class JobResponse(BaseModel):
    job: Job


class RecommendationItem(BaseModel):
    item_id: UUID
    admin_dong_id: str
    dong_name: str
    region_scope: Scope
    list_type: ListType
    total_rank: int
    score: float
    housing_type_counts: dict[str, int]
    area_excluded_count: int
    average_commute_minutes: float | None
    commute_status: DataStatus
    warnings: list[Warning]


class RecommendationList(BaseModel):
    region_scope: Scope
    list_type: ListType
    items: list[RecommendationItem]


class LowCostRegion(BaseModel):
    admin_dong_id: str
    rank: int
    monthly_rent_q2_won: int
    sample_count: int
    policy_version: str


class RecommendationListResponse(BaseModel):
    lists: list[RecommendationList]
    within_limits_count: int
    commute_unknown_count: int
    warnings: list[Warning]
    low_cost_list: list[LowCostRegion] | None = Field(default=None, exclude_if=lambda value: value is None)


class RepresentativePoint(BaseModel):
    point_no: int
    coordinate: Coordinate
    access_mode: Literal["WALK", "BUS", "UNKNOWN"]
    trade_count: int
    data_status: DataStatus
    station_name: str | None
    commute_minutes: float | None


class ScoreBreakdown(BaseModel):
    total_score: float
    housing_score: float | None
    commute_score: float | None
    infrastructure_score: float | None
    formula_version: str


class RecommendationDetail(BaseModel):
    item: RecommendationItem
    representative_points: list[RepresentativePoint]
    score_breakdown: ScoreBreakdown
    warnings: list[Warning]
    data_version: str
