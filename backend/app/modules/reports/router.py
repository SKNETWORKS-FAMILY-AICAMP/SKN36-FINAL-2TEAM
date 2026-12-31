from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from . import service, v08
from .schemas import ReportAccepted, ReportDetail, ReportList, ReportRequest, ReportStatus


router = APIRouter(prefix="/reports", tags=["reports"], responses={401: {"model": ErrorResponse}})


@router.post("", status_code=202, operation_id="createReport", response_model_exclude_none=True,
             responses={code: {"model": ErrorResponse} for code in (422, 503)})
def create_report(body: ReportRequest, request: Request, response: Response, db: DatabaseSession,
                  user: CurrentUser) -> SuccessResponse[ReportAccepted]:
    data = (v08.create_report(db, user.user_id, body, worker_ready=bool(request.app.state.settings.database_report_url))
            if uses_v08(db) else service.create_report(db, user.user_id, body))
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/{report_id}/status", operation_id="getReportStatus", response_model_exclude_none=True,
            responses={404: {"model": ErrorResponse}})
def get_report_status(report_id: UUID, request: Request, response: Response, db: DatabaseSession,
                      user: CurrentUser) -> SuccessResponse[ReportStatus]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.get_status(db, user.user_id, report_id)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("", operation_id="listReports", response_model_exclude_none=True, responses={400: {"model": ErrorResponse}})
def list_reports(request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
                 cursor: Annotated[str | None, Query(max_length=512)] = None,
                 limit: Annotated[int, Query(ge=1, le=100)] = 20) -> SuccessResponse[ReportList]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.list_reports(db, user.user_id, cursor, limit, request.app.state.settings.jwt_secret)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/{report_id}", operation_id="getReport",
            responses={code: {"model": ErrorResponse} for code in (404, 409)})
def get_report(report_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
               version: Annotated[int | None, Query(ge=1)] = None) -> SuccessResponse[ReportDetail]:
    adapter = v08 if uses_v08(db) else service
    data = adapter.get_report(db, user.user_id, report_id, version)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))
