from fastapi import APIRouter, Request, Response

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ErrorResponse, SuccessResponse, response_meta
from . import service
from .schemas import ComparisonRequest, ComparisonResponse


router = APIRouter(prefix="/comparisons", tags=["comparisons"])


@router.post("", operation_id="compareRegions", response_model_exclude_none=True,
             responses={code: {"model": ErrorResponse} for code in (401, 404, 422, 503)})
def compare_regions(body: ComparisonRequest, request: Request, response: Response, db: DatabaseSession,
                    user: CurrentUser) -> SuccessResponse[ComparisonResponse]:
    data = service.compare_regions(db, user.user_id, body)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))
