from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...config import Settings
from .management import require_confirmed_document
from .management_models import ClauseAnalysisJob, LeaseContract
from .management_schemas import (
    ContractFields, DocumentAnalysis, DocumentAnalysisResult, Job, QueuedAnalysis, RegisteredAnalysis,
    RegisteredAnalysisResult,
)
from .models import ContractDocument
from .processor import local_processor_base
from .storage import utc


type Target = ContractDocument | LeaseContract


def target_version(target: Target) -> tuple[int, int]:
    if isinstance(target, ContractDocument):
        return target.document_version, target.field_version
    return target.version, target.version


def _jobs(target: Target):
    if isinstance(target, ContractDocument):
        return ClauseAnalysisJob.document_id == target.document_id
    return ClauseAnalysisJob.contract_id == target.contract_id


def queue_analysis(
    db: Session, target: Target, settings: Settings, *, expected_version: int | None = None,
) -> QueuedAnalysis:
    version, field_version = target_version(target)
    if expected_version is not None and version != expected_version:
        raise ApiError(409, "VERSION_CONFLICT", "최신 계약 정보를 다시 조회해 주세요.")
    if isinstance(target, ContractDocument):
        require_confirmed_document(target)
    elif not ContractFields.model_validate(target.fields).for_review().model_dump(
        exclude_none=True, exclude_defaults=True,
    ):
        raise ApiError(409, "CONTRACT_NOT_READY", "먼저 계약 필드를 확인해 주세요.")
    latest = db.scalar(select(ClauseAnalysisJob).where(_jobs(target))
                       .order_by(ClauseAnalysisJob.analysis_version.desc()).limit(1))
    if latest and (version, field_version) == (latest.source_version, latest.field_version) and latest.status in {
        "QUEUED", "RUNNING", "SUCCEEDED"
    }:
        return _queued(latest)
    if local_processor_base(settings) is None:
        raise ApiError(503, "QUEUE_UNAVAILABLE", "계약서 분석 서비스가 준비되지 않았습니다.")
    job = ClauseAnalysisJob(
        job_id=uuid4(),
        document_id=target.document_id if isinstance(target, ContractDocument) else None,
        contract_id=target.contract_id if isinstance(target, LeaseContract) else None,
        source_version=version,
        field_version=field_version,
        analysis_version=latest.analysis_version + 1 if latest else 1,
        status="QUEUED",
        created_at=datetime.now(UTC),
    )
    db.add(job)
    result = _queued(job)
    db.commit()
    return result


def _queued(job: ClauseAnalysisJob) -> QueuedAnalysis:
    return QueuedAnalysis(job=Job(job_id=job.job_id, status=job.status, created_at=utc(job.created_at),
                                  progress=100 if job.status == "SUCCEEDED" else 0))


def read_analysis(db: Session, target: Target) -> DocumentAnalysisResult | RegisteredAnalysisResult:
    if isinstance(target, ContractDocument):
        require_confirmed_document(target)
    job = db.scalar(select(ClauseAnalysisJob).where(_jobs(target))
                    .order_by(ClauseAnalysisJob.analysis_version.desc()).limit(1))
    if job is None:
        raise ApiError(404, "ANALYSIS_NOT_FOUND", "계약 분석 결과를 찾을 수 없습니다.")
    if job.status == "FAILED":
        raise ApiError(503, "ANALYSIS_FAILED", "계약 분석을 완료하지 못했습니다. 다시 요청해 주세요.")
    if job.status != "SUCCEEDED":
        raise ApiError(409, "ANALYSIS_NOT_READY", "계약 분석이 아직 완료되지 않았습니다.")
    values = {
        **job.result,
        "analysis_version": job.analysis_version,
        "stale": target_version(target) != (job.source_version, job.field_version),
    }
    if isinstance(target, ContractDocument):
        return DocumentAnalysisResult(analysis=DocumentAnalysis(document_version=job.source_version, **values))
    return RegisteredAnalysisResult(analysis=RegisteredAnalysis(contract_version=job.source_version, **values))
