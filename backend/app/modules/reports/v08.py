from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import ensure_service_role
from ..recommendations import v08 as recommendations
from . import service
from .schemas import ReportAccepted, ReportContent, ReportDetail, ReportList, ReportRequest, ReportSource, ReportStatus, ReportSummary
from .worker import _assemble_report


def _source_snapshot(db: Session, owner: UUID, body: ReportRequest) -> str:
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
              AND j.job_type='RECOMMEND' AND j.status IN ('SUCCEEDED','PARTIAL')
        """), {"owner": owner, "revision": body.revision_id, "job": body.job_id}).one_or_none()
        if ref is None:
            raise service._invalid_source()
        recommendation = {"job_id": body.job_id, "listing": recommendations.get_items(db, owner, body.job_id),
                          "data_version": f"release:{ref.release_id}", "formula_version": ref.score_version}
    try:
        return ReportSource(revision_id=body.revision_id, calculation=stored["calculation"],
            data_version=stored["data_version"], formula_version=stored["formula_version"],
            recommendation=recommendation).model_dump_json()
    except (ValidationError, KeyError, TypeError):
        raise service._invalid_source() from None

def create_report(db: Session, owner: UUID, body: ReportRequest, *, worker_ready: bool,
                  parent: UUID | None = None) -> ReportAccepted:
    snapshot = _source_snapshot(db, owner, body)
    if not worker_ready:
        raise ApiError(503, "QUEUE_UNAVAILABLE", "보고서 작업을 접수할 수 없습니다.")
    try:
        version = 1
        if parent is not None:
            db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('report-version:' || CAST(:id AS text),0))"),
                       {"id": parent})
            _owned(db, owner, parent)
            latest = _latest_job(db, owner, parent)
            if latest.status == "QUEUED":
                raise ApiError(409, "VERSION_IN_PROGRESS", "이 보고서의 버전을 생성하고 있습니다.")
            version = latest.version_no + 1
        row = db.execute(text("""
            INSERT INTO ops.api_report_jobs(report_id,job_id,user_id,revision_id,title,source_snapshot,parent_report_id,version_no)
            VALUES (:report,:job,:owner,:revision,:title,CAST(:snapshot AS jsonb),:parent,:version) RETURNING *
        """), {"report": uuid4(), "job": uuid4(), "owner": owner, "revision": body.revision_id,
               "title": body.title, "snapshot": snapshot, "parent": parent, "version": version}).one()
        result = ReportAccepted(report_id=parent or row.report_id, job=service._job_data(row))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if parent is not None and getattr(exc.orig, "sqlstate", None) == "23505":
            raise ApiError(409, "VERSION_IN_PROGRESS", "이 보고서의 버전을 생성하고 있습니다.") from None
        raise
    except OperationalError:
        db.rollback()
        raise ApiError(503, "QUEUE_UNAVAILABLE", "보고서 작업을 접수할 수 없습니다.") from None
    return result


def _owned(db: Session, owner: UUID, report: UUID):
    row = db.execute(text("SELECT * FROM ops.api_report_jobs WHERE user_id=:owner AND report_id=:report AND parent_report_id IS NULL"),
                     {"owner": owner, "report": report}).one_or_none()
    if row is None:
        raise ApiError(404, "REPORT_NOT_FOUND", "보고서를 찾을 수 없습니다.")
    return row


def _latest_job(db: Session, owner: UUID, report: UUID):
    return db.execute(text("""
        SELECT * FROM ops.api_report_jobs WHERE user_id=:owner AND (report_id=:report OR parent_report_id=:report)
        ORDER BY version_no DESC LIMIT 1
    """), {"owner": owner, "report": report}).one()


def get_status(db: Session, owner: UUID, report: UUID):
    _owned(db, owner, report)
    row = _latest_job(db, owner, report)
    return ReportStatus(report_id=report, job=service._job_data(row), version=service._completed_version(row))


def completed_row(db: Session, owner: UUID, report: UUID, version: int | None):
    _owned(db, owner, report)
    row = db.execute(text("""
        SELECT * FROM ops.api_report_jobs
        WHERE user_id=:owner AND (report_id=:report OR parent_report_id=:report)
          AND ((CAST(:version AS integer) IS NULL AND status='SUCCEEDED') OR version_no=:version)
        ORDER BY version_no DESC LIMIT 1
    """), {"owner": owner, "report": report, "version": version}).one_or_none()
    if row is None and version is not None:
        raise ApiError(404, "VERSION_NOT_FOUND", "요청한 버전의 보고서를 찾을 수 없습니다.")
    if row is None or row.status != "SUCCEEDED" or row.content is None:
        raise ApiError(409, "REPORT_NOT_READY", "보고서 상태를 먼저 확인해 주세요.")
    return row


def get_report(db: Session, owner: UUID, report: UUID, version: int | None):
    row = completed_row(db, owner, report, version)
    return ReportDetail(report=service._summary(_owned(db, owner, report), row),
                        content=ReportContent.model_validate(row.content))


def list_reports(db: Session, owner: UUID, cursor, limit: int, secret: str):
    params = {"owner": owner, "limit": limit + 1}
    condition = ""
    if cursor is not None:
        params["before"], params["id"] = service._decode_cursor(cursor, owner, secret)
        condition = " AND (r.created_at,r.report_id)<(:before,:id)"
    rows = db.execute(text("""
        SELECT r.report_id,r.title,r.created_at,last.status,
               (SELECT max(s.version_no) FROM ops.api_report_jobs s
                WHERE (s.report_id=r.report_id OR s.parent_report_id=r.report_id) AND s.status='SUCCEEDED') AS latest_version
        FROM ops.api_report_jobs r JOIN LATERAL
             (SELECT j.status FROM ops.api_report_jobs j WHERE j.report_id=r.report_id OR j.parent_report_id=r.report_id
              ORDER BY j.version_no DESC LIMIT 1) last ON true
        WHERE r.user_id=:owner AND r.parent_report_id IS NULL
    """ + condition + " ORDER BY r.created_at DESC,r.report_id DESC LIMIT :limit"), params).mappings().all()
    items = [ReportSummary.model_validate(row) for row in rows[:limit]]
    return ReportList(items=items, next_cursor=service._encode_cursor(items[-1], owner, secret)
                      if len(rows) > limit else None)


def process_next(db: Session) -> bool:
    with db.begin():
        ensure_service_role(db, "eh_r3_worker")
        row = db.execute(text("""
            SELECT report_id,source_snapshot,version_no FROM ops.api_report_jobs WHERE status='QUEUED'
            ORDER BY created_at,report_id LIMIT 1 FOR UPDATE SKIP LOCKED
        """)).one_or_none()
        if row is None:
            return False
        try:
            report = _assemble_report(ReportSource.model_validate(row.source_snapshot))
        except ValidationError:
            result, status, error = None, "FAILED", "INVALID_REPORT_SOURCE"
        else:
            result = report.model_copy(update={"version": row.version_no}).model_dump_json()
            status, error = "SUCCEEDED", None
        db.execute(text("""
            UPDATE ops.api_report_jobs SET status=:status,content=CAST(:content AS jsonb),error_code=:error,
                    finished_at=clock_timestamp() WHERE report_id=:report
        """), {"report": row.report_id, "status": status, "error": error, "content": result})
        return True
