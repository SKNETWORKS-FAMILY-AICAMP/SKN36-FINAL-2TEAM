from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from pydantic import StringConstraints
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, OperationalError

from ..api.dependencies import CurrentUser, DatabaseSession
from ..api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ..db.v08 import uses_v08
from .designs.schemas import DesignInput, as_utc
from .recommendations import v08 as recommendations
from .regions.pagination import InvalidCursor, decode_cursor, encode_cursor


router = APIRouter(tags=["operations"], responses={code: {"model": ErrorResponse}
                   for code in (400, 401, 403, 404, 409, 422, 503)})
Dataset = Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_]*$")]
Stage = Literal["COLLECT", "HANDLE", "VALIDATE"]
RunStatus = Literal["QUEUED", "RUNNING", "FAILED", "VERIFIED"]
RUN_COLUMNS = "run_id,dataset,stage,status,retry_of,release_id,accepted_rows,rejected_rows,created_at,finished_at"


class RunRequest(DesignInput):
    dataset: Dataset
    stage: Stage


def _v08(db: DatabaseSession, response: Response) -> None:
    if not uses_v08(db):
        raise ApiError(503, "DATA_UNAVAILABLE", "V08 작업 저장소를 사용할 수 없습니다.")
    response.headers["Cache-Control"] = "no-store"


def _operator(db: DatabaseSession, response: Response) -> None:
    _v08(db, response)
    if not db.scalar(text("SELECT ops.api_is_data_operator()")):
        raise ApiError(403, "FORBIDDEN", "운영자 권한이 필요합니다.")


@router.get("/admin/data-runs", operation_id="listDataRuns")
def list_runs(
    request: Request, response: Response, db: DatabaseSession, user: CurrentUser,
    dataset: Dataset | None = None, status: RunStatus | None = None,
    cursor: Annotated[str | None, Query(max_length=512)] = None, limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SuccessResponse[dict]:
    _operator(db, response)
    binding = f"{user.user_id}:{dataset}:{status}"
    secret = request.app.state.settings.jwt_secret
    audience = "admin-data-runs"
    page = 1
    if cursor is not None:
        try:
            page, _ = decode_cursor(cursor, binding, limit, audience, secret, {"runs"})
        except InvalidCursor:
            raise ApiError(400, "INVALID_CURSOR", "실행 이력의 페이지를 확인해 주세요.") from None
    rows = db.execute(text(f"""
        SELECT {RUN_COLUMNS} FROM ops.api_data_run_list
        WHERE (CAST(:dataset AS text) IS NULL OR dataset=:dataset) AND (CAST(:status AS text) IS NULL OR status=:status)
        ORDER BY created_at DESC,run_id DESC OFFSET :offset LIMIT :limit
    """), {"dataset": dataset, "status": status, "offset": (page - 1) * limit, "limit": limit + 1}).mappings().all()
    token = encode_cursor(binding, limit, audience, secret, page + 1, "runs") if len(rows) > limit else None
    return SuccessResponse(data={"items": [dict(row) for row in rows[:limit]], "next_cursor": token},
                           meta=response_meta(request))


def _status(job_id: UUID, job_type: str, status: str, created_at, finished_at=None, stage=None) -> dict:
    return {"job_id": job_id, "job_type": job_type, "status": status,
            "progress": {"QUEUED": 0, "SUCCEEDED": 100}.get(status), "stage": stage,
            "created_at": as_utc(created_at), "finished_at": as_utc(finished_at) if finished_at else None}


def _run_job(row) -> dict:
    return _status(row.run_id, "DATA_PIPELINE", "SUCCEEDED" if row.status == "VERIFIED" else row.status,
                   row.created_at, row.finished_at, row.stage)


def _queue_run(db: DatabaseSession, dataset: str | None, stage: str | None, retry: UUID | None) -> dict:
    try:
        run_id = db.scalar(text("SELECT ops.api_enqueue_data_run(:dataset,:stage,:retry)"),
                           {"dataset": dataset, "stage": stage, "retry": retry})
        row = db.execute(text(f"SELECT {RUN_COLUMNS} FROM ops.api_data_run_list WHERE run_id=:id"),
                         {"id": run_id}).one()
        data = {"run": dict(row._mapping), "job": _run_job(row)}
        db.commit()
        return data
    except DBAPIError as exc:
        db.rollback()
        known = {
            "42501": (403, "FORBIDDEN", "운영자 권한이 필요합니다."),
            "22023": (422, "UNKNOWN_DATASET", "승인된 데이터셋과 실행 단계를 선택해 주세요."),
            "23505": (409, "RUN_ALREADY_ACTIVE", "같은 데이터셋과 단계의 작업이 진행 중입니다."),
            "P0002": (404, "RUN_NOT_FOUND", "데이터 작업을 찾을 수 없습니다."),
            "55000": (409, "RUN_NOT_RETRYABLE", "이 데이터 작업을 재실행할 수 없습니다."),
        }.get(getattr(exc.orig, "sqlstate", None))
        if known is not None:
            raise ApiError(*known) from None
        if isinstance(exc, OperationalError):
            raise ApiError(503, "QUEUE_UNAVAILABLE", "데이터 작업을 접수할 수 없습니다.") from None
        raise


@router.post("/admin/data-runs", operation_id="createDataRun", status_code=202)
def create_run(body: RunRequest, request: Request, response: Response, db: DatabaseSession,
               user: CurrentUser) -> SuccessResponse[dict]:
    _operator(db, response)
    return SuccessResponse(data=_queue_run(db, body.dataset, body.stage, None), meta=response_meta(request))


@router.post("/admin/data-runs/{run_id}/retry", operation_id="retryDataRun", status_code=202)
def retry_run(run_id: UUID, request: Request, response: Response, db: DatabaseSession,
              user: CurrentUser) -> SuccessResponse[dict]:
    _operator(db, response)
    return SuccessResponse(data=_queue_run(db, None, None, run_id), meta=response_meta(request))


def _member_job(db: DatabaseSession, owner: UUID, job: UUID) -> dict | None:
    params = {"id": job, "owner": owner}
    row = db.execute(text("""
        SELECT r.job_id,'REPORT' AS job_type,r.status,r.created_at,r.finished_at
        FROM ops.api_report_jobs r WHERE r.job_id=:id AND r.user_id=:owner
        UNION ALL
        SELECT p.job_id,'PDF',p.status,p.created_at,p.finished_at
        FROM ops.api_report_pdfs p JOIN ops.api_report_jobs r USING(report_id)
        WHERE p.job_id=:id AND r.user_id=:owner
        UNION ALL
        SELECT a.job_id,'CONTRACT_ANALYSIS',a.state,a.created_at,NULL::timestamptz
        FROM contract.api_analysis_jobs a WHERE a.job_id=:id AND a.user_id=:owner
        UNION ALL
        SELECT d.processing_id,'OCR',
               CASE WHEN file_deleted_at IS NOT NULL OR error_code='USER_DELETE' THEN 'CANCELLED'
               WHEN processing_state='FAILED' THEN 'FAILED' WHEN s.phase='EXTRACT' THEN 'QUEUED'
               WHEN processing_state='OCR' THEN 'RUNNING'
               WHEN processing_state IN ('CHECKED','EXTRACTED') THEN 'SUCCEEDED' ELSE 'QUEUED' END,
               d.created_at,NULL::timestamptz
        FROM contract.contract_documents d LEFT JOIN contract.api_document_state s USING(user_id,document_id)
        WHERE (d.processing_id=:id OR d.document_id=:id) AND d.user_id=:owner
        LIMIT 1
    """), params).one_or_none()
    if row is None:
        return None
    return _status(row.job_id, row.job_type, row.status, row.created_at, row.finished_at)


@router.get("/jobs/{job_id}", operation_id="getJob")
def get_job(job_id: UUID, request: Request, response: Response, db: DatabaseSession,
            user: CurrentUser) -> SuccessResponse[dict]:
    _v08(db, response)
    job = _member_job(db, user.user_id, job_id)
    if job is None:
        try:
            recommendation = recommendations.get_job(db, user.user_id, job_id)
            job = recommendation.model_dump(exclude={"error_code"})
        except ApiError as exc:
            if exc.code != "JOB_NOT_FOUND":
                raise
    if job is None and db.scalar(text("SELECT ops.api_is_data_operator()")):
        run = db.execute(text(f"SELECT {RUN_COLUMNS} FROM ops.api_data_run_list WHERE run_id=:id"),
                         {"id": job_id}).one_or_none()
        if run is not None:
            job = _run_job(run)
    if job is None:
        raise ApiError(404, "JOB_NOT_FOUND", "조회할 작업을 찾을 수 없습니다.")
    return SuccessResponse(data={"job": job}, meta=response_meta(request))
