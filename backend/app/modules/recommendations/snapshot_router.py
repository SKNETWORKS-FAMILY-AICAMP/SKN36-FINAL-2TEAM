from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Path, Query, Request, Response

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from . import v08_snapshots
from .schemas import Scope
from .snapshot_schemas import (
    HistoryDetail, OtherRecommendations, PinResponse, RecommendationHistory, RecommendationRoutes,
)


router = APIRouter(tags=["recommendations"], responses={code: {"model": ErrorResponse}
                   for code in (401, 404, 409, 422, 503)})


def _require_v08(db: DatabaseSession, response: Response) -> None:
    if not uses_v08(db):
        raise ApiError(503, "DATA_UNAVAILABLE", "V08 추천 기록 저장소를 사용할 수 없습니다.")
    response.headers["Cache-Control"] = "no-store"


@router.get("/recommendations/{job_id}/other-items", operation_id="listOtherRecommendationItems",
            responses={400: {"model": ErrorResponse}})
def other_items(
    job_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
    region_scope: Scope, cursor: Annotated[str | None, Query(max_length=1000)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SuccessResponse[OtherRecommendations]:
    _require_v08(db, response)
    data = v08_snapshots.other_items(db, user.user_id, job_id, region_scope, cursor, limit,
                                     request.app.state.settings.jwt_secret)
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/recommendations/{job_id}/items/{item_id}/points/{point_no}/routes",
            operation_id="getRecommendationPointRoutes")
def point_routes(
    job_id: UUID, item_id: UUID, point_no: Annotated[int, Path(ge=1)], request: Request,
    response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[RecommendationRoutes]:
    _require_v08(db, response)
    data = v08_snapshots.point_routes(db, user.user_id, job_id, item_id, point_no)
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/users/me/recommendations", operation_id="listRecommendationHistory")
def history(
    request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[RecommendationHistory]:
    _require_v08(db, response)
    return SuccessResponse(data=v08_snapshots.history(db, user.user_id), meta=response_meta(request))


@router.get("/users/me/recommendations/{job_id}", operation_id="getRecommendationHistory")
def history_detail(
    job_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[HistoryDetail]:
    _require_v08(db, response)
    data = HistoryDetail(recommendation=v08_snapshots.history_detail(db, user.user_id, job_id))
    return SuccessResponse(data=data, meta=response_meta(request))


@router.put("/users/me/recommendations/{job_id}/pin", operation_id="pinRecommendation")
def pin(
    job_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[PinResponse]:
    _require_v08(db, response)
    data = v08_snapshots.set_pin(db, user.user_id, job_id, True)
    return SuccessResponse(data=data, meta=response_meta(request))


@router.delete("/users/me/recommendations/{job_id}/pin", operation_id="unpinRecommendation")
def unpin(
    job_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
) -> SuccessResponse[PinResponse]:
    _require_v08(db, response)
    data = v08_snapshots.set_pin(db, user.user_id, job_id, False)
    return SuccessResponse(data=data, meta=response_meta(request))
