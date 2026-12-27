from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy.orm import Session

from ..recommendations.schemas import Warning
from .repository import next_job_for_update
from .schemas import ReportContent, ReportSource


def process_next_report(db: Session) -> bool:
    # This worker only assembles fixed JSON, so one short transaction can claim
    # the job and store its result. A crashed worker leaves the job queued.
    with db.begin():
        job = next_job_for_update(db)
        if job is None:
            return False
        try:
            source = ReportSource.model_validate(job.source_snapshot)
            job.content = _assemble_report(source).model_dump(mode="json")
        except ValidationError:
            job.status = "FAILED"
            job.error_code = "INVALID_REPORT_SOURCE"
        else:
            job.status = "SUCCEEDED"
        job.finished_at = datetime.now(UTC)
    return True


def _assemble_report(source: ReportSource) -> ReportContent:
    recommendation = source.recommendation
    warnings = (
        [*recommendation.listing.warnings, Warning(
            code="RECOMMENDATION_SOURCE_VERSION",
            message=f"추천 데이터 {recommendation.data_version} · 산식 {recommendation.formula_version}",
        )] if recommendation is not None else
        [Warning(code="RECOMMENDATION_NOT_INCLUDED", message="추천 작업이 선택되지 않아 예산 계산만 포함했습니다.")]
    )
    return ReportContent(
        revision_id=source.revision_id, calculation=source.calculation, data_version=source.data_version,
        formula_version=source.formula_version, job_id=recommendation.job_id if recommendation is not None else None,
        recommendations=recommendation.listing.lists if recommendation is not None else None, warnings=warnings,
    )
