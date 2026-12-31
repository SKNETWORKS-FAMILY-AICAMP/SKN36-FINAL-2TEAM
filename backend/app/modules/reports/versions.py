from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import urlencode
from uuid import UUID, uuid4

import jwt
from pydantic import Field
from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from ...api.dependencies import CurrentUser, DatabaseSession
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...db.v08 import uses_v08
from ..designs.schemas import DesignInput
from . import v08
from .schemas import ReportContent, ReportRequest


router = APIRouter(prefix="/reports", tags=["reports"],
                   responses={code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 422, 503)})
PDF_AUDIENCE = "report-pdf"
PDF_TTL = timedelta(minutes=5)


class VersionRequest(DesignInput):
    revision_id: UUID
    job_id: UUID | None = None


class PdfRequest(DesignInput):
    version: int | None = Field(default=None, ge=1)


def _v08(db: DatabaseSession, response: Response) -> None:
    if not uses_v08(db):
        raise ApiError(503, "DATA_UNAVAILABLE", "V08 보고서 저장소를 사용할 수 없습니다.")
    response.headers["Cache-Control"] = "no-store"


@router.post("/{report_id}/versions", status_code=202, operation_id="createReportVersion")
def create_version(report_id: UUID, body: VersionRequest, request: Request, response: Response,
                   db: DatabaseSession, user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    base = v08._owned(db, user.user_id, report_id)
    payload = ReportRequest(title=base.title, revision_id=body.revision_id, job_id=body.job_id)
    result = v08.create_report(db, user.user_id, payload,
                               worker_ready=bool(request.app.state.settings.database_report_url), parent=report_id)
    return SuccessResponse(data=result.model_dump(), meta=response_meta(request))


def _comparison(left: ReportContent, right: ReportContent) -> tuple[list[dict], list[dict]]:
    before, after = left.calculation.model_dump(), right.calculation.model_dump()
    changes = [{"field": field, "before": before[field], "after": after[field], "kind": "VALUE"}
               for field in before if before[field] != after[field]]
    if left.revision_id != right.revision_id:
        changes.append({"field": "revision_id", "before": left.revision_id, "after": right.revision_id,
                        "kind": "CONDITION"})
    if left.job_id != right.job_id:
        changes.append({"field": "job_id", "before": left.job_id, "after": right.job_id, "kind": "RECOMMENDATION"})
    warnings = [{"code": key.upper() + "_CHANGED", "message": "저장된 보고서의 판본이 다릅니다."}
                for key in ("data_version", "formula_version") if getattr(left, key) != getattr(right, key)]
    return changes, warnings


@router.get("/{report_id}/versions/compare", operation_id="compareReportVersions")
def compare_versions(
    report_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
    from_version: Annotated[int, Query(ge=1)], to_version: Annotated[int, Query(ge=1)],
) -> SuccessResponse[dict]:
    _v08(db, response)
    if from_version == to_version:
        raise ApiError(422, "INVALID_COMPARISON", "서로 다른 보고서 버전을 선택해 주세요.")
    first = v08.get_report(db, user.user_id, report_id, from_version)
    second = v08.get_report(db, user.user_id, report_id, to_version)
    changes, warnings = _comparison(first.content, second.content)
    return SuccessResponse(data={"changes": changes, "warnings": warnings}, meta=response_meta(request))


@router.get("/compare", operation_id="compareReports")
def compare_reports(
    request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
    report_ids: Annotated[list[UUID], Query(min_length=2, max_length=10)],
    versions: Annotated[list[Annotated[int, Query(ge=1)]] | None, Query(max_length=10)] = None,
) -> SuccessResponse[dict]:
    _v08(db, response)
    if len(set(report_ids)) != len(report_ids) or (versions is not None and len(versions) != len(report_ids)):
        raise ApiError(422, "INVALID_COMPARISON", "보고서 ID와 버전 목록을 확인해 주세요.")
    items = [v08.get_report(db, user.user_id, report, versions[index] if versions is not None else None)
             for index, report in enumerate(report_ids)]
    changes, warnings = [], []
    for item in items[1:]:
        diff, notices = _comparison(items[0].content, item.content)
        changes.extend(change | {"report_id": item.report.report_id} for change in diff)
        warnings.extend(notice | {"report_id": item.report.report_id} for notice in notices)
    return SuccessResponse(data={"items": items, "changes": changes, "warnings": warnings}, meta=response_meta(request))


def _pdf_job(db: DatabaseSession, version_id: UUID, *, include_blob: bool = False):
    columns = "job_id,status,created_at,finished_at,error_code" + (",pdf" if include_blob else "")
    return db.execute(text(f"SELECT {columns} FROM ops.api_report_pdfs WHERE report_id=:version"),
                      {"version": version_id}).one_or_none()


def _job_data(row) -> dict:
    return {"job_id": row.job_id, "job_type": "PDF", "status": row.status, "created_at": row.created_at,
            "finished_at": row.finished_at, "error_code": row.error_code}


@router.post("/{report_id}/pdf", status_code=202, operation_id="requestReportPdf")
def request_pdf(report_id: UUID, body: PdfRequest, request: Request, response: Response, db: DatabaseSession,
                user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    row = v08.completed_row(db, user.user_id, report_id, body.version)
    pdf = _pdf_job(db, row.report_id)
    if pdf is None:
        if not request.app.state.settings.database_report_url:
            raise ApiError(503, "QUEUE_UNAVAILABLE", "보고서 PDF 작업을 접수할 수 없습니다.")
        try:
            db.execute(text("""
                INSERT INTO ops.api_report_pdfs(report_id,job_id) VALUES (:report,:job)
                ON CONFLICT(report_id) DO NOTHING
            """), {"report": row.report_id, "job": uuid4()})
            pdf = _pdf_job(db, row.report_id)
        except OperationalError:
            db.rollback()
            raise ApiError(503, "QUEUE_UNAVAILABLE", "보고서 PDF 작업을 접수할 수 없습니다.") from None
    data = {"job": _job_data(pdf), "report_id": report_id, "version": row.version_no}
    db.commit()
    return SuccessResponse(data=data, meta=response_meta(request))


def _checked_pdf(db: DatabaseSession, version_id: UUID, *, include_blob: bool = False):
    pdf = _pdf_job(db, version_id, include_blob=include_blob)
    if pdf is None:
        raise ApiError(404, "PDF_NOT_FOUND", "이 보고서 버전의 PDF 작업을 찾을 수 없습니다.")
    if pdf.status != "SUCCEEDED":
        raise ApiError(409, "PDF_NOT_READY", "보고서 PDF가 아직 준비되지 않았습니다.")
    return pdf


@router.get("/{report_id}/pdf", operation_id="getReportPdf")
def get_pdf(report_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
            version: Annotated[int | None, Query(ge=1)] = None) -> SuccessResponse[dict]:
    _v08(db, response)
    row = v08.completed_row(db, user.user_id, report_id, version)
    _checked_pdf(db, row.report_id)
    expires = datetime.now(UTC) + PDF_TTL
    token = jwt.encode({"aud": PDF_AUDIENCE, "sub": str(user.user_id), "report": str(report_id),
                        "version": row.version_no, "exp": expires}, request.app.state.settings.jwt_secret, algorithm="HS256")
    return SuccessResponse(data={"download_url": f"/api/v1/reports/{report_id}/pdf/download?{urlencode({'token': token})}",
                                 "expires_at": expires, "version": row.version_no}, meta=response_meta(request))


@router.get("/{report_id}/pdf/download", operation_id="downloadReportPdf", response_class=Response,
            responses={200: {"content": {"application/pdf": {}}}})
def download_pdf(report_id: UUID, request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
                 token: Annotated[str, Query(max_length=1024)]) -> Response:
    _v08(db, response)
    try:
        claims = jwt.decode(token, request.app.state.settings.jwt_secret, algorithms=["HS256"],
                            audience=PDF_AUDIENCE, subject=str(user.user_id),
                            options={"require": ["report", "version", "exp", "sub", "aud"]})
        if claims["report"] != str(report_id) or type(claims["version"]) is not int:
            raise jwt.InvalidTokenError()
    except jwt.InvalidTokenError:
        raise ApiError(403, "INVALID_DOWNLOAD_TOKEN", "PDF 다운로드 링크를 다시 발급해 주세요.") from None
    row = v08.completed_row(db, user.user_id, report_id, claims["version"])
    pdf = _checked_pdf(db, row.report_id, include_blob=True)
    return Response(bytes(pdf.pdf), media_type="application/pdf", headers={
        "Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="report-v{row.version_no}.pdf"',
    })
