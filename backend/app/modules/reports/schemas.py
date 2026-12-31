from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from ..designs.schemas import Budget, DesignInput, Title
from ..recommendations.schemas import JobStatus, RecommendationList, RecommendationListResponse, Warning


class ReportRequest(DesignInput):
    revision_id: UUID
    job_id: UUID | None = None
    title: Title


class ReportJobData(BaseModel):
    job_id: UUID
    job_type: Literal["REPORT"] = "REPORT"
    status: JobStatus
    progress: int | None = None
    stage: str | None = None
    error_code: str | None = None
    created_at: datetime
    finished_at: datetime | None = None


class ReportAccepted(BaseModel):
    report_id: UUID
    job: ReportJobData


class ReportStatus(ReportAccepted):
    version: int | None = None


class ReportSummary(BaseModel):
    report_id: UUID
    title: str
    latest_version: int | None = None
    status: JobStatus
    created_at: datetime


class ReportList(BaseModel):
    items: list[ReportSummary]
    next_cursor: str | None = None


class ReportContent(BaseModel):
    version: int = Field(default=1, ge=1)
    revision_id: UUID
    job_id: UUID | None = None
    calculation: Budget
    recommendations: list[RecommendationList] | None = None
    data_version: str
    formula_version: str
    warnings: list[Warning]


class ReportRecommendationSource(BaseModel):
    job_id: UUID
    listing: RecommendationListResponse
    data_version: str
    formula_version: str


class ReportSource(BaseModel):
    revision_id: UUID
    calculation: Budget
    data_version: str
    formula_version: str
    recommendation: ReportRecommendationSource | None = None


class ReportDetail(BaseModel):
    report: ReportSummary
    content: ReportContent
