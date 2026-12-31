from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import ensure_service_role
from ..recommendations import v08 as recommendations
from . import service
from .schemas import ReportAccepted, ReportContent, ReportDetail, ReportList, ReportRequest, ReportSource, ReportStatus
from .worker import _assemble_report


def create_report(db: Session, owner: UUID, body: ReportRequest, *, worker_ready: bool) -> ReportAccepted:
    source = db.execute(text("""
        SELECT c.api_snapshot FROM design.design_revisions r JOIN design.designs d USING(design_id)
        JOIN design.design_results c ON c.calculation_id=r.calculation_id
        WHERE d.user_id=:owner AND r.revision_id=:revision
    """), {"owner": owner, "revision": body.revision_id}).one_or_none()
    if source is None or source.api_snapshot is None:
        raise service._invalid_source()
    stored = source.api_snapshot
    recommendation = None
    if body.job_id is not None:
        ref = db.execute(text("""
            SELECT r.release_id,r.score_version FROM reco.runs r JOIN ops.jobs j USING(run_id)
            WHERE r.user_id=:owner AND r.revision_id=:revision AND j.job_id=:job
              AND j.job_type='RECOMMEND' AND j.status='SUCCEEDED'
        """), {"owner": owner, "revision": body.revision_id, "job": body.job_id}).one_or_none()
        if ref is None:
            raise service._invalid_source()
        recommendation = {"job_id": body.job_id, "listing": recommendations.get_items(db, owner, body.job_id),
                          "data_version": f"release:{ref.release_id}", "formula_version": ref.score_version}
    try:
        snapshot = ReportSource(revision_id=body.revision_id, calculation=stored["calculation"],
            data_version=stored["data_version"], formula_version=stored["formula_version"],
            recommendation=recommendation).model_dump_json()
    except (ValidationError, KeyError, TypeError):
        raise service._invalid_source() from None
    if not worker_ready:
        raise ApiError(503, "QUEUE_UNAVAILABLE", "보고서 작업을 접수할 수 없습니다.")
    try:
        row = db.execute(text("""
            INSERT INTO ops.api_report_jobs(report_id,job_id,user_id,revision_id,title,source_snapshot)
            VALUES (:report,:job,:owner,:revision,:title,CAST(:snapshot AS jsonb)) RETURNING *
        """), {"report": uuid4(), "job": uuid4(), "owner": owner, "revision": body.revision_id,
               "title": body.title, "snapshot": snapshot}).one()
        result = ReportAccepted(report_id=row.report_id, job=service._job_data(row))
        db.commit()
    except OperationalError:
        db.rollback()
        raise ApiError(503, "QUEUE_UNAVAILABLE", "보고서 작업을 접수할 수 없습니다.") from None
    return result


def _owned(db: Session, owner: UUID, report: UUID):
    row = db.execute(text("SELECT * FROM ops.api_report_jobs WHERE user_id=:owner AND report_id=:report"),
                     {"owner": owner, "report": report}).one_or_none()
    if row is None:
        raise ApiError(404, "REPORT_NOT_FOUND", "보고서를 찾을 수 없습니다.")
    return row


def get_status(db: Session, owner: UUID, report: UUID):
    row = _owned(db, owner, report)
    return ReportStatus(report_id=report, job=service._job_data(row), version=service._completed_version(row))


def get_report(db: Session, owner: UUID, report: UUID, version: int | None):
    row = _owned(db, owner, report)
    latest = service._completed_version(row)
    if latest is None:
        raise ApiError(409, "REPORT_NOT_READY", "보고서 상태를 먼저 확인해 주세요.")
    if version is not None and version != latest:
        raise ApiError(404, "REPORT_NOT_FOUND", "요청한 버전의 보고서를 찾을 수 없습니다.")
    return ReportDetail(report=service._summary(row, row), content=ReportContent.model_validate(row.content))


def list_reports(db: Session, owner: UUID, cursor, limit: int, secret: str):
    params = {"owner": owner, "limit": limit + 1}
    condition = ""
    if cursor is not None:
        params["before"], params["id"] = service._decode_cursor(cursor, owner, secret)
        condition = " AND (created_at,report_id)<(:before,:id)"
    rows = db.execute(text("SELECT * FROM ops.api_report_jobs WHERE user_id=:owner" + condition
                           + " ORDER BY created_at DESC,report_id DESC LIMIT :limit"), params).all()
    items = [service._summary(row, row) for row in rows[:limit]]
    return ReportList(items=items, next_cursor=service._encode_cursor(items[-1], owner, secret)
                      if len(rows) > limit else None)


def process_next(db: Session) -> bool:
    with db.begin():
        ensure_service_role(db, "eh_r3_worker")
        row = db.execute(text("""
            SELECT report_id,source_snapshot FROM ops.api_report_jobs WHERE status='QUEUED'
            ORDER BY created_at,report_id LIMIT 1 FOR UPDATE SKIP LOCKED
        """)).one_or_none()
        if row is None:
            return False
        try:
            report = _assemble_report(ReportSource.model_validate(row.source_snapshot))
        except ValidationError:
            result, status, error = None, "FAILED", "INVALID_REPORT_SOURCE"
        else:
            result, status, error = report.model_dump_json(), "SUCCEEDED", None
        db.execute(text("""
            UPDATE ops.api_report_jobs SET status=:status,content=CAST(:content AS jsonb),error_code=:error,
                    finished_at=clock_timestamp() WHERE report_id=:report
        """), {"report": row.report_id, "status": status, "error": error, "content": result})
        return True
