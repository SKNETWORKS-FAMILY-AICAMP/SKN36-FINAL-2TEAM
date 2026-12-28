from datetime import datetime
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from .models import Report, ReportJob


def owned_report(db: Session, user_id: UUID, report_id: UUID) -> tuple[Report, ReportJob] | None:
    row = db.execute(select(Report, ReportJob).join(ReportJob, ReportJob.report_id == Report.report_id).where(
        Report.user_id == user_id, Report.report_id == report_id,
    )).one_or_none()
    return (row.Report, row.ReportJob) if row is not None else None


def owned_reports(db: Session, user_id: UUID, limit: int,
                  before: tuple[datetime, UUID] | None) -> list[tuple[Report, ReportJob]]:
    query = select(Report, ReportJob).join(ReportJob, ReportJob.report_id == Report.report_id).where(Report.user_id == user_id)
    if before is not None:
        query = query.where(tuple_(Report.created_at, Report.report_id) < tuple_(*before))
    rows = db.execute(query.order_by(Report.created_at.desc(), Report.report_id.desc()).limit(limit))
    return [(report, job) for report, job in rows]


def next_job_for_update(db: Session) -> ReportJob | None:
    return db.scalar(select(ReportJob).where(ReportJob.status == "QUEUED")
                     .order_by(ReportJob.created_at, ReportJob.job_id).limit(1).with_for_update(skip_locked=True))
