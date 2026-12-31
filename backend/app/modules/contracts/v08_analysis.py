from datetime import UTC, datetime
from json import dumps
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import ensure_service_role
from . import v08_documents, v08_management
from .management_schemas import (
    AnalysisWarning, ContractFields, DocumentAnalysis, DocumentAnalysisResult, Job,
    QueuedAnalysis, RegisteredAnalysis, RegisteredAnalysisResult,
)
from .processor import local_processor_base
from .review_worker import ContractReviewer


def _source(db, owner, target_id, is_document, *, lock=False):
    if is_document:
        row = v08_documents._owned(db, owner, target_id, lock=lock)
        if row.processing_state != "EXTRACTED" or row.confirmed_at is None or row.approved_at is None:
            raise ApiError(409, "DOCUMENT_NOT_READY", "개인정보 검사, 승인 및 계약 필드 확인을 완료해 주세요.")
        data = v08_documents.fields(db, owner, target_id)
        return row.version, data.version, ContractFields.model_validate(data.fields.model_dump()), False
    row = v08_management._owned(db, owner, target_id, lock)
    return row.version, row.version, v08_management._fields(row), row.api_clause_text_cipher is not None


def _latest(db, owner, target_id, is_document):
    key = "document_id" if is_document else "contract_id"
    return db.execute(text(f"""
        SELECT * FROM contract.api_analysis_jobs WHERE user_id=:owner AND {key}=:id
        ORDER BY analysis_version DESC LIMIT 1
    """), {"owner": owner, "id": target_id}).one_or_none()


def _queued(row):
    return QueuedAnalysis(job=Job(job_id=row.job_id, status=row.state, created_at=row.created_at,
                                  progress=100 if row.state == "SUCCEEDED" else 0))


def queue(db: Session, owner: UUID, target_id: UUID, settings, *, is_document: bool, expected_version=None):
    version, field_version, fields, has_free_text = _source(db, owner, target_id, is_document, lock=True)
    if expected_version is not None and expected_version != version:
        raise ApiError(409, "VERSION_CONFLICT", "최신 계약 정보를 다시 조회해 주세요.")
    payload = fields.for_review()
    if not is_document and not payload.model_dump(exclude_none=True, exclude_defaults=True):
        raise ApiError(409, "CONTRACT_NOT_READY", "먼저 계약 필드를 확인해 주세요.")
    latest = _latest(db, owner, target_id, is_document)
    if latest and (latest.source_version, latest.field_version) == (version, field_version) and latest.state != "FAILED":
        return _queued(latest)
    if local_processor_base(settings) is None or not settings.database_document_url:
        raise ApiError(503, "QUEUE_UNAVAILABLE", "계약서 분석 서비스가 준비되지 않았습니다.")
    row = db.execute(text("""
        INSERT INTO contract.api_analysis_jobs(job_id,user_id,document_id,contract_id,source_version,field_version,
               analysis_version,state,review_input) VALUES (:job,:owner,:doc,:contract,:version,:fields,:number,
               'QUEUED',CAST(:payload AS jsonb)) RETURNING job_id,state,created_at
    """), {"job": uuid4(), "owner": owner, "doc": target_id if is_document else None,
           "contract": None if is_document else target_id, "version": version, "fields": field_version,
           "number": latest.analysis_version + 1 if latest else 1,
           "payload": dumps({"fields": payload.model_dump(mode="json"), "has_free_text": has_free_text})}).one()
    response = _queued(row)
    db.commit()
    return response


def read(db: Session, owner: UUID, target_id: UUID, *, is_document: bool):
    version, field_version, _, _ = _source(db, owner, target_id, is_document)
    row = _latest(db, owner, target_id, is_document)
    if row is None:
        raise ApiError(404, "ANALYSIS_NOT_FOUND", "계약 분석 결과를 찾을 수 없습니다.")
    if row.state == "FAILED":
        raise ApiError(503, "ANALYSIS_FAILED", "계약 분석을 완료하지 못했습니다. 다시 요청해 주세요.")
    if row.state != "SUCCEEDED":
        raise ApiError(409, "ANALYSIS_NOT_READY", "계약 분석이 아직 완료되지 않았습니다.")
    args = row.result | {"analysis_version": row.analysis_version,
                        "stale": (row.source_version, row.field_version) != (version, field_version)}
    if is_document:
        return DocumentAnalysisResult(analysis=DocumentAnalysis(document_version=row.source_version, **args))
    return RegisteredAnalysisResult(analysis=RegisteredAnalysis(contract_version=row.source_version, **args))


def process_next(db: Session, reviewer: ContractReviewer) -> bool:
    with db.begin():
        ensure_service_role(db, "eh_v08_document")
        row = db.execute(text("""
            SELECT * FROM contract.api_analysis_jobs WHERE state='QUEUED'
            ORDER BY created_at,job_id LIMIT 1 FOR UPDATE SKIP LOCKED
        """)).one_or_none()
        if row is None:
            return False
        result = None
        try:
            # The input is a versioned snapshot of only structured, non-sensitive fields.
            result = reviewer.review(ContractFields.model_validate(row.review_input["fields"]), row.field_version)
            if row.review_input["has_free_text"]:
                warnings = result.setdefault("warnings", [])
                warnings.append(AnalysisWarning(code="FREE_TEXT_OMITTED",
                    message="직접 입력한 자유문 특약은 분석에 포함되지 않았습니다.").model_dump())
        except (ApiError, ValueError):
            pass
        db.execute(text("UPDATE contract.api_analysis_jobs SET state=:state,result=CAST(:result AS jsonb) "
                        "WHERE job_id=:id"),
                   {"state": "SUCCEEDED" if result is not None else "FAILED",
                    "result": dumps(result) if result is not None else None, "id": row.job_id})
        return True
