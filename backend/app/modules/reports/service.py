from datetime import UTC, datetime
from uuid import UUID, uuid4

import jwt
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..designs.models import DesignRevision
from ..designs.schemas import as_utc
from ..designs.service import _lock_active_owner
from ..recommendations import repository as recommendations
from ..recommendations.models import RecommendationJob
from . import repository
from .models import Report, ReportJob
from .schemas import (
    ReportAccepted, ReportContent, ReportDetail, ReportJobData, ReportList, ReportRecommendationSource,
    ReportRequest, ReportSource, ReportStatus, ReportSummary,
)


CURSOR_AUDIENCE = "escape-home-reports"


def create_report(db: Session, user_id: UUID, body: ReportRequest) -> ReportAccepted:
    _lock_active_owner(db, user_id)
    revision = recommendations.owned_revision(db, user_id, body.revision_id)
    if revision is None:
        raise _invalid_source()
    source_job = _report_source_job(db, user_id, body.job_id, revision.revision_id)
    snapshot = _snapshot_report_source(revision, source_job)
    report = Report(report_id=uuid4(), user_id=user_id, title=body.title, created_at=datetime.now(UTC))
    job = ReportJob(report_id=report.report_id, source_snapshot=snapshot)
    try:
        db.add(report)
        db.flush()
        db.add(job)
        db.flush()
        result = ReportAccepted(report_id=report.report_id, job=_job_data(job))
        db.commit()
    except OperationalError:
        db.rollback()
        raise ApiError(503, "QUEUE_UNAVAILABLE", "보고서 작업을 접수할 수 없습니다.") from None
    return result


def _report_source_job(db: Session, user_id: UUID, job_id: UUID | None, revision_id: UUID) -> RecommendationJob | None:
    if job_id is None:
        return None
    job = recommendations.owned_job(db, user_id, job_id)
    if job is None or job.revision_id != revision_id or job.status != "SUCCEEDED" or job.result is None:
        raise _invalid_source()
    return job


def _snapshot_report_source(revision: DesignRevision, source_job: RecommendationJob | None) -> dict:
    try:
        recommendation = None
        if source_job is not None:
            recommendation = ReportRecommendationSource(
                job_id=source_job.job_id, listing=source_job.result["listing"],
                data_version=source_job.snapshot["data_version"], formula_version=source_job.snapshot["formula_version"],
            )
        return ReportSource(
            revision_id=revision.revision_id, calculation=revision.calculation,
            data_version=revision.data_version, formula_version=revision.formula_version, recommendation=recommendation,
        ).model_dump(mode="json")
    except (KeyError, TypeError, ValidationError):
        raise _invalid_source() from None


def get_status(db: Session, user_id: UUID, report_id: UUID) -> ReportStatus:
    report, job = _require_report(db, user_id, report_id)
    return ReportStatus(report_id=report.report_id, job=_job_data(job), version=_completed_version(job))


def list_reports(db: Session, user_id: UUID, cursor: str | None, limit: int, secret: str) -> ReportList:
    before = _decode_cursor(cursor, user_id, secret) if cursor is not None else None
    rows = repository.owned_reports(db, user_id, limit + 1, before)
    items = [_summary(report, job) for report, job in rows[:limit]]
    next_cursor = _encode_cursor(items[-1], user_id, secret) if len(rows) > limit else None
    return ReportList(items=items, next_cursor=next_cursor)


def get_report(db: Session, user_id: UUID, report_id: UUID, version: int | None) -> ReportDetail:
    report, job = _require_report(db, user_id, report_id)
    completed_version = _completed_version(job)
    if completed_version is None:
        raise ApiError(409, "REPORT_NOT_READY", "보고서 상태를 먼저 확인해 주세요.")
    if version is not None and version != completed_version:
        raise ApiError(404, "REPORT_NOT_FOUND", "요청한 버전의 보고서를 찾을 수 없습니다.")
    return ReportDetail(report=_summary(report, job), content=ReportContent.model_validate(job.content))


def _require_report(db: Session, user_id: UUID, report_id: UUID) -> tuple[Report, ReportJob]:
    found = repository.owned_report(db, user_id, report_id)
    if found is None:
        raise ApiError(404, "REPORT_NOT_FOUND", "보고서를 찾을 수 없습니다.")
    return found


def _completed_version(job: ReportJob) -> int | None:
    return job.content["version"] if job.status == "SUCCEEDED" and job.content is not None else None


def _summary(report: Report, job: ReportJob) -> ReportSummary:
    return ReportSummary(report_id=report.report_id, title=report.title, latest_version=_completed_version(job),
                         status=job.status, created_at=as_utc(report.created_at))


def _job_data(job: ReportJob) -> ReportJobData:
    return ReportJobData(job_id=job.job_id, status=job.status, progress={"QUEUED": 0, "SUCCEEDED": 100}.get(job.status),
                         error_code=job.error_code, created_at=as_utc(job.created_at),
                         finished_at=as_utc(job.finished_at) if job.finished_at else None)


def _encode_cursor(report: ReportSummary, user_id: UUID, secret: str) -> str:
    return jwt.encode({"aud": CURSOR_AUDIENCE, "sub": str(user_id), "id": str(report.report_id),
                       "created_at": report.created_at.isoformat()}, secret, algorithm="HS256")


def _decode_cursor(cursor: str, user_id: UUID, secret: str) -> tuple[datetime, UUID]:
    try:
        claims = jwt.decode(cursor, secret, algorithms=["HS256"], audience=CURSOR_AUDIENCE, subject=str(user_id),
                            options={"require": ["sub", "id", "created_at"]})
        created_at = datetime.fromisoformat(claims["created_at"])
        if created_at.tzinfo is not None:
            return created_at, UUID(claims["id"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        pass
    raise ApiError(400, "INVALID_CURSOR", "보고서 목록 커서를 확인해 주세요.")


def _invalid_source() -> ApiError:
    return ApiError(422, "INVALID_REPORT_SOURCE", "본인의 확정 설계와 해당 설계의 완료된 추천을 선택해 주세요.")
