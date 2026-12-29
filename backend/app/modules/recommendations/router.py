from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ErrorResponse, SuccessResponse, response_meta
from . import service
from .schemas import (
    CandidateRequest, CandidateResponse, JobResponse, RecommendationDetail, RecommendationListResponse,
    RecommendationRequest,
)


router = APIRouter(
    prefix="/recommendations", tags=["recommendations"],
    responses={code: {"model": ErrorResponse} for code in (401, 404, 422)},
)
job_errors = {code: {"model": ErrorResponse} for code in (409, 503)}
RequestKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


@router.post("/candidates", operation_id="previewCandidates", responses={503: {"model": ErrorResponse}})
def preview_candidates(
    body: CandidateRequest, request: Request, response: Response,
    db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[CandidateResponse]:
    data = service.preview_candidates(
        db, user.user_id, body.revision_id,
        development_profile=request.app.state.recommendation_development_profile,
    )
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("", status_code=202, operation_id="createRecommendation", responses=job_errors)
def create_recommendation(
    body: RecommendationRequest, request: Request, response: Response,
    db: DatabaseSession, user: CurrentUser,
    key: RequestKey = None,
) -> SuccessResponse[JobResponse]:
    job = service.create_recommendation(
        db, user.user_id, body, key,
        development_profile=request.app.state.recommendation_development_profile,
    )
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=JobResponse(job=job), meta=response_meta(request))

@router.get("/{job_id}", operation_id="getRecommendationJob")
def get_recommendation_job(
    job_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[JobResponse]:
    job = service.get_job(db, user.user_id, job_id)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=JobResponse(job=job), meta=response_meta(request))


@router.get("/{job_id}/items", operation_id="listRecommendationItems", responses={409: {"model": ErrorResponse}})
def list_recommendation_items(
    job_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[RecommendationListResponse]:
    data = service.get_items(db, user.user_id, job_id)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/{job_id}/items/{item_id}", operation_id="getRecommendationItem", responses={409: {"model": ErrorResponse}})
def get_recommendation_item(
    job_id: UUID, item_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[RecommendationDetail]:
    data = service.get_item(db, user.user_id, job_id, item_id)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("/{job_id}/retry", status_code=202, operation_id="retryRecommendation", responses=job_errors)
def retry_recommendation(
    job_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser, key: RequestKey = None,
) -> SuccessResponse[JobResponse]:
    job = service.retry_recommendation(
        db, user.user_id, job_id, key,
        development_profile=request.app.state.recommendation_development_profile,
    )
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=JobResponse(job=job), meta=response_meta(request))
