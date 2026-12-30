from datetime import UTC, datetime, timedelta
from secrets import token_urlsafe
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...config import Settings
from ..recommendations.repository import owned_completed_job_for_item
from .models import ContractDocument
from .processor import FIELD_SCHEMA_VERSION, local_processor_base
from .schemas import (
    ApproveMask, DocumentConsent, DocumentFields, DocumentQueued, DocumentStatus, ExtractionQueued,
    Fields, MaskApproved, MaskStatus, StartExtraction, UpdateFields,
)
from .storage import FILE_TTL, owned_document, purge_file, quarantine_path, save_upload, utc


def accept_upload(
    db: Session, owner_id: UUID, settings: Settings, content: bytes, consent: DocumentConsent,
    item_id: UUID | None, replace_document_id: UUID | None,
) -> DocumentQueued:
    if item_id is not None and owned_completed_job_for_item(db, owner_id, item_id) is None:
        raise ApiError(404, "ITEM_NOT_FOUND", "추천 결과를 찾을 수 없습니다.")
    if replace_document_id is not None:
        owned_document(db, owner_id, replace_document_id)
    document_id = uuid4()
    try:
        quarantine_path(settings.contract_quarantine_dir, document_id)
    except OSError:
        raise _storage_unavailable() from None
    if local_processor_base(settings) is None:
        raise ApiError(503, "CONTRACT_PROCESSOR_UNAVAILABLE", "로컬 계약서 처리 서비스가 준비되지 않았습니다.")

    now = datetime.now(UTC)
    # Record the upload before writing the object so a crashed request can be cleaned up.
    doc = ContractDocument(
        document_id=document_id, owner_id=owner_id, item_id=item_id, status="UPLOADING",
        consent_version=consent.version, received_at=now, file_delete_at=now + FILE_TTL,
        work_until=now + timedelta(minutes=2),
    )
    db.add(doc)
    db.commit()
    doc = db.get(ContractDocument, document_id, with_for_update=True, populate_existing=True)
    if doc is None or doc.status != "UPLOADING" or doc.owner_id != owner_id:
        raise ApiError(409, "DOCUMENT_CONFLICT", "계약서 업로드를 다시 시작해 주세요.")
    replaced = owned_document(db, owner_id, replace_document_id, lock=True) if replace_document_id else None
    try:
        save_upload(settings.contract_quarantine_dir, document_id, content)
    except OSError:
        purge_file(doc, settings.contract_quarantine_dir, "REJECTED_DELETED", datetime.now(UTC))
        db.commit()
        raise _storage_unavailable() from None
    doc.status = "CHECK_QUEUED"
    doc.work_until = None
    if replaced is not None:
        purge_file(replaced, settings.contract_quarantine_dir, "EXPIRED_DELETED", datetime.now(UTC))
    db.commit()
    return DocumentQueued(document_id=document_id)


def get_status(doc: ContractDocument) -> DocumentStatus:
    return DocumentStatus(
        document_id=doc.document_id, document_status=doc.status, document_version=doc.document_version,
        review_expires_at=utc(doc.review_expires_at) if doc.review_expires_at else None,
        file_delete_at=utc(doc.file_delete_at),
    )


def request_check(doc: ContractDocument) -> DocumentQueued:
    ensure_active_file(doc, datetime.now(UTC))
    if doc.status not in {"CHECK_QUEUED", "CHECK_RUNNING"}:
        raise ApiError(409, "CHECK_ALREADY_PROCESSED", "검사를 다시 받으려면 계약서를 다시 올려 주세요.")
    return DocumentQueued(document_id=doc.document_id)


def get_mask(doc: ContractDocument) -> MaskStatus:
    if doc.status == "REVIEW_REQUIRED":
        ensure_active_file(doc, datetime.now(UTC))
    return MaskStatus(
        document_status=doc.status, verification_status=doc.verification_status, findings=doc.findings,
        check_version=doc.check_version,
        review_expires_at=utc(doc.review_expires_at) if doc.review_expires_at else None,
    )


def approve_mask(db: Session, doc: ContractDocument, body: ApproveMask) -> MaskApproved:
    ensure_active_file(doc, datetime.now(UTC))
    require_check_version(doc, body.check_version)
    if doc.status not in {"CHECK_PASSED", "REVIEW_REQUIRED"}:
        raise ApiError(409, "DOCUMENT_NOT_APPROVABLE", "검사가 끝난 문서만 승인할 수 있습니다.")
    expected = {UUID(finding["finding_id"]) for finding in doc.findings}
    received = {decision.finding_id for decision in body.decisions}
    if expected != received or len(received) != len(body.decisions):
        raise ApiError(422, "INVALID_FINDING_DECISIONS", "검출된 항목을 모두 한 번씩 확인해 주세요.")
    doc.findings = [finding | {"verification_status": "NOT_PERSONAL_INFO"} for finding in doc.findings]
    doc.status = "APPROVED"
    doc.verification_status = "PASSED"
    doc.review_expires_at = None
    doc.approval_token = token_urlsafe(32)
    result = MaskApproved(file_delete_at=utc(doc.file_delete_at))
    db.commit()
    return result


def queue_extraction(db: Session, doc: ContractDocument, body: StartExtraction) -> ExtractionQueued:
    ensure_active_file(doc, datetime.now(UTC))
    require_check_version(doc, body.check_version)
    if (doc.status not in {"APPROVED", "EXTRACT_QUEUED"} or doc.verification_status != "PASSED"
            or doc.approval_token is None or doc.verification_version is None):
        raise ApiError(409, "DOCUMENT_NOT_APPROVED", "개인정보 검사와 파일 승인을 먼저 완료해 주세요.")
    doc.status = "EXTRACT_QUEUED"
    result = ExtractionQueued(document_version=doc.document_version)
    db.commit()
    return result


def get_fields(doc: ContractDocument) -> DocumentFields:
    if doc.status != "FIELDS_READY" or doc.fields is None:
        ensure_active_file(doc, datetime.now(UTC))
        raise ApiError(409, "FIELDS_NOT_READY", "아직 추출된 계약서 항목을 조회할 수 없습니다.")
    return DocumentFields(
        fields=Fields.model_validate(doc.fields), version=doc.field_version, confirmed=doc.confirmed,
        document_version=doc.document_version, field_evidence=doc.evidence, field_schema_version=FIELD_SCHEMA_VERSION,
    )


def update_fields(db: Session, doc: ContractDocument, body: UpdateFields) -> DocumentFields:
    previous = get_fields(doc)
    if previous.version != body.version:
        raise ApiError(409, "FIELD_VERSION_CONFLICT", "계약서 항목을 다시 조회해 주세요.")
    updated = body.fields.model_dump(mode="json")
    doc.evidence = [row for row in doc.evidence if doc.fields[row["field"]] == updated[row["field"]]]
    doc.fields = updated
    doc.field_version += 1
    doc.confirmed = body.confirmed
    result = get_fields(doc)
    db.commit()
    return result


def delete_document(db: Session, doc: ContractDocument, root: str) -> None:
    purge_file(doc, root, "DELETED", datetime.now(UTC))
    deleted = doc.status == "DELETED"
    db.commit()
    if not deleted:
        raise _storage_unavailable()


def ensure_active_file(doc: ContractDocument, now: datetime) -> None:
    if (doc.file_deleted_at is not None or doc.status == "DELETE_PENDING" or utc(doc.file_delete_at) <= now
            or (doc.review_expires_at is not None and utc(doc.review_expires_at) <= now)):
        raise ApiError(410, "DOCUMENT_EXPIRED", "파일을 다시 올려 주세요.")


def require_check_version(doc: ContractDocument, check_version: int) -> None:
    if doc.check_version != check_version:
        raise ApiError(409, "CHECK_VERSION_CONFLICT", "최신 개인정보 검사 결과를 확인해 주세요.")


def _storage_unavailable() -> ApiError:
    return ApiError(503, "CONTRACT_STORAGE_UNAVAILABLE", "계약서 저장소를 사용할 수 없습니다.")
