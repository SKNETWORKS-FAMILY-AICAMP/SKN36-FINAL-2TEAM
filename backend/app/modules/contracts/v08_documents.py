from datetime import UTC, datetime, timedelta
from hashlib import sha256
from json import dumps
from secrets import token_urlsafe
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...config import Settings
from ...db.session import build_engine
from .processor import FIELD_SCHEMA_VERSION, local_processor_base
from .schemas import (
    ApproveMask, DocumentConsent, DocumentFields, DocumentQueued, DocumentStatus, ExtractionQueued,
    Fields, MaskApproved, MaskStatus, PublicFinding, StartExtraction, UpdateFields,
)
from .storage import FILE_TTL, quarantine_path, save_upload


def _owned(db: Session, owner: UUID, document_id: UUID, *, lock: bool = False):
    row = db.execute(text("""
        SELECT d.document_id,d.version,d.created_at,d.expires_at,d.mask_state,d.approved_at,d.confirmed_at,
               d.processing_state,d.error_code,d.file_deleted_at,d.review_expires_at,d.lease_type,d.deposit_won,
               d.rent_won,d.start_date,d.end_date,d.field_evidence,s.phase,s.findings,s.field_version,s.fields,
               s.field_evidence AS api_evidence
          FROM contract.contract_documents d LEFT JOIN contract.api_document_state s USING(user_id,document_id)
         WHERE d.user_id=:owner AND d.document_id=:id
    """ + (" FOR UPDATE OF d" if lock else "")), {"owner": owner, "id": document_id}).one_or_none()
    if row is None or (row.error_code == "USER_DELETE" and row.file_deleted_at is not None):
        raise ApiError(404, "DOCUMENT_NOT_FOUND", "계약서 문서를 찾을 수 없습니다.")
    return row


def _review_deadline(row):
    if row.approved_at is not None:
        return None
    if row.review_expires_at is not None:
        return min(row.review_expires_at, row.expires_at, row.created_at + timedelta(hours=1))
    return None


def _status(row):
    if row.error_code == "USER_DELETE":
        return "DELETE_PENDING"
    if row.processing_state == "EXTRACTED":
        return "FIELDS_READY"
    if row.file_deleted_at is not None:
        return "REJECTED_DELETED" if row.processing_state == "FAILED" else "EXPIRED_DELETED"
    if row.processing_state == "FAILED":
        return "DELETE_PENDING"
    if row.approved_at is not None:
        return "EXTRACT_QUEUED" if row.phase == "EXTRACT" else "APPROVED"
    if row.mask_state == "FAIL":
        return "REVIEW_REQUIRED"
    if row.mask_state == "PASS":
        return "CHECK_PASSED"
    return "CHECK_RUNNING" if row.processing_state == "OCR" else "CHECK_QUEUED"


def status(db: Session, owner: UUID, document_id: UUID) -> DocumentStatus:
    row = _owned(db, owner, document_id)
    return DocumentStatus(document_id=row.document_id, document_status=_status(row), document_version=row.version,
                          review_expires_at=_review_deadline(row), file_delete_at=row.expires_at)


def mask(db: Session, owner: UUID, document_id: UUID) -> MaskStatus:
    row = _owned(db, owner, document_id)
    state = _status(row)
    deadline = _review_deadline(row)
    if state == "REVIEW_REQUIRED" and (deadline or row.expires_at) <= datetime.now(UTC):
        raise ApiError(410, "DOCUMENT_EXPIRED", "파일을 다시 올려 주세요.")
    findings = row.findings or []
    if row.phase is None and state in {"REVIEW_REQUIRED", "CHECK_PASSED", "APPROVED", "FIELDS_READY"}:
        rows = db.execute(text("""
            SELECT review_id,kind,page_no,bbox,false_positive FROM contract.masking_reviews
            WHERE user_id=:owner AND document_id=:id AND version=:version
              AND kind IN ('NAME','ADDRESS','SIGNATURE','SEAL')
            ORDER BY page_no,review_id
        """), {"owner": owner, "id": document_id, "version": row.version})
        try:
            findings = [PublicFinding(
                finding_id=item.review_id, kind="STAMP" if item.kind == "SEAL" else item.kind,
                page_no=item.page_no, bbox=dict(zip(("x", "y", "width", "height"), item.bbox, strict=True)),
                verification_status="NOT_PERSONAL_INFO" if item.false_positive else "REVIEW_REQUIRED",
            ) for item in rows]
        except (ValidationError, ValueError):
            raise ApiError(503, "DOCUMENT_REVIEW_UNAVAILABLE", "저장된 문서 검토 결과를 확인할 수 없습니다.") from None
    verification = {
        "CHECK_PASSED": "PASSED", "APPROVED": "PASSED", "EXTRACT_QUEUED": "PASSED", "FIELDS_READY": "PASSED",
        "REVIEW_REQUIRED": "REVIEW_REQUIRED", "REJECTED_DELETED": "REJECTED",
    }.get(state, "PENDING")
    return MaskStatus(document_status=state, verification_status=verification, findings=findings,
                      check_version=0 if row.mask_state == "PENDING" else row.version, review_expires_at=deadline)


def fields(db: Session, owner: UUID, document_id: UUID) -> DocumentFields:
    row = _owned(db, owner, document_id)
    if _status(row) != "FIELDS_READY":
        if row.file_deleted_at is not None or row.expires_at <= datetime.now(UTC):
            raise ApiError(410, "DOCUMENT_EXPIRED", "파일을 다시 올려 주세요.")
        raise ApiError(409, "FIELDS_NOT_READY", "아직 추출된 계약서 항목을 조회할 수 없습니다.")
    try:
        return DocumentFields(
            fields=Fields.model_validate(row.fields) if row.fields is not None else Fields(
                          lease_type="MONTHLY_RENT" if row.lease_type == "MONTHLY" else row.lease_type,
                          deposit=row.deposit_won, monthly_rent=row.rent_won,
                          start_date=row.start_date, end_date=row.end_date),
            version=row.field_version or 1, confirmed=row.confirmed_at is not None, document_version=row.version,
            field_evidence=row.api_evidence if row.fields is not None else row.field_evidence or [],
            field_schema_version=FIELD_SCHEMA_VERSION,
        )
    except ValidationError:
        raise ApiError(503, "DOCUMENT_FIELDS_UNAVAILABLE", "추출된 계약서 항목을 확인할 수 없습니다.") from None


def accept_upload(db: Session, owner: UUID, settings: Settings, content: bytes, consent: DocumentConsent,
                  item_id: UUID | None, replace_document_id: UUID | None) -> DocumentQueued:
    if local_processor_base(settings) is None or not settings.database_document_url:
        raise ApiError(503, "CONTRACT_PROCESSOR_UNAVAILABLE", "로컬 계약서 처리 서비스가 준비되지 않았습니다.")
    if item_id is not None and db.scalar(text("""
        SELECT item_id FROM reco.published WHERE user_id=:owner AND item_id=:item LIMIT 1
    """), {"owner": owner, "item": item_id}) is None:
        raise ApiError(404, "ITEM_NOT_FOUND", "추천 결과를 찾을 수 없습니다.")
    if replace_document_id:
        _owned(db, owner, replace_document_id, lock=True)
    document_id = uuid4()
    try:
        path = quarantine_path(settings.contract_quarantine_dir, document_id)
    except OSError:
        raise ApiError(503, "CONTRACT_STORAGE_UNAVAILABLE", "계약서 저장소를 사용할 수 없습니다.") from None
    from .v08_document_worker import store_receipt

    stored = False
    try:
        store_receipt(db, document_id, owner, path.name, sha256(content).hexdigest(), datetime.now(UTC) + FILE_TTL,
                      item_id, consent.version)
        save_upload(settings.contract_quarantine_dir, document_id, content)
        stored = True
        if replace_document_id:
            db.execute(text("SELECT contract.request_file_delete(:id)"), {"id": replace_document_id})
        db.commit()
    except OSError:
        db.rollback()
        raise ApiError(503, "CONTRACT_STORAGE_UNAVAILABLE", "계약서 저장소를 사용할 수 없습니다.") from None
    except Exception:
        # If commit failed ambiguously the cleanup worker can remove a missing file.
        if stored:
            path.unlink(missing_ok=True)
        raise
    return DocumentQueued(document_id=document_id)


def _active(row) -> None:
    if (row.file_deleted_at is not None or row.error_code is not None or
            min(_review_deadline(row) or row.expires_at, row.expires_at) <= datetime.now(UTC)):
        raise ApiError(410, "DOCUMENT_EXPIRED", "파일을 다시 올려 주세요.")


def request_mask(db: Session, owner: UUID, document_id: UUID) -> DocumentQueued:
    row = _owned(db, owner, document_id)
    _active(row)
    if _status(row) not in {"CHECK_QUEUED", "CHECK_RUNNING"}:
        raise ApiError(409, "CHECK_ALREADY_PROCESSED", "검사 결과를 확인해 주세요.")
    return DocumentQueued(document_id=document_id)


def approve(db: Session, owner: UUID, document_id: UUID, body: ApproveMask) -> MaskApproved:
    row = _owned(db, owner, document_id, lock=True)
    _active(row)
    if row.version != body.check_version:
        raise ApiError(409, "CHECK_VERSION_CONFLICT", "최신 개인정보 검사 결과를 확인해 주세요.")
    if _status(row) not in {"CHECK_PASSED", "REVIEW_REQUIRED"}:
        raise ApiError(409, "DOCUMENT_NOT_APPROVABLE", "검사가 끝난 문서만 승인할 수 있습니다.")
    ids = [item.finding_id for item in body.decisions]
    if set(ids) != {UUID(finding["finding_id"]) for finding in row.findings or []} or len(ids) != len(set(ids)):
        raise ApiError(422, "INVALID_FINDING_DECISIONS", "검출된 항목을 모두 한 번씩 확인해 주세요.")
    if not db.scalar(text("SELECT contract.approve_api_document(:id,:version,CAST(:ids AS uuid[]),:token)"),
                     {"id": document_id, "version": body.check_version, "ids": ids, "token": token_urlsafe(32)}):
        raise ApiError(409, "DOCUMENT_NOT_APPROVABLE", "최신 검사 상태를 확인해 주세요.")
    db.commit()
    return MaskApproved(file_delete_at=row.expires_at)


def queue_extraction(db: Session, owner: UUID, document_id: UUID, body: StartExtraction) -> ExtractionQueued:
    row = _owned(db, owner, document_id, lock=True)
    _active(row)
    if row.version != body.check_version:
        raise ApiError(409, "CHECK_VERSION_CONFLICT", "최신 개인정보 검사 결과를 확인해 주세요.")
    if _status(row) not in {"APPROVED", "EXTRACT_QUEUED"} or row.phase is None:
        raise ApiError(409, "DOCUMENT_NOT_APPROVED", "개인정보 검사와 파일 승인을 먼저 완료해 주세요.")
    db.execute(text("UPDATE contract.api_document_state SET phase='EXTRACT' WHERE document_id=:id"), {"id": document_id})
    db.commit()
    return ExtractionQueued(document_version=row.version)


def update_fields(db: Session, owner: UUID, document_id: UUID, body: UpdateFields) -> DocumentFields:
    row = _owned(db, owner, document_id, lock=True)
    previous = fields(db, owner, document_id)
    if previous.version != body.version:
        raise ApiError(409, "FIELD_VERSION_CONFLICT", "계약서 항목을 다시 조회해 주세요.")
    if row.phase is None:
        raise ApiError(409, "FIELDS_NOT_READY", "이전 추출 문서는 새로 등록해 주세요.")
    old, new = previous.fields.model_dump(mode="json"), body.fields.model_dump(mode="json")
    evidence = [item for item in previous.field_evidence if old[item.field] == new[item.field]]
    db.execute(text("""
        UPDATE contract.api_document_state SET fields=CAST(:fields AS jsonb),field_version=field_version+1,
               field_evidence=CAST(:evidence AS jsonb) WHERE document_id=:id
    """), {"fields": dumps(new), "evidence": dumps([item.model_dump(mode="json") for item in evidence]), "id": document_id})
    db.execute(text("""
        UPDATE contract.contract_documents SET confirmed_at=:confirmed,lease_type=:lease,
          deposit_won=:deposit,rent_won=:rent,start_date=:start,end_date=:end WHERE document_id=:id
    """), {"confirmed": datetime.now(UTC) if body.confirmed else None, "id": document_id,
           "lease": normalized_lease(body.fields.lease_type), "deposit": body.fields.deposit,
           "rent": body.fields.monthly_rent, "start": body.fields.start_date, "end": body.fields.end_date})
    result = fields(db, owner, document_id)
    db.commit()
    return result


def normalized_lease(value):
    return "MONTHLY" if value in {"MONTHLY_RENT", "SEMI_JEONSE"} else value


def delete_document(db: Session, owner: UUID, document_id: UUID, settings: Settings) -> None:
    _owned(db, owner, document_id, lock=True)
    if not settings.database_document_url:
        raise ApiError(503, "CONTRACT_STORAGE_UNAVAILABLE", "계약서 정리 작업이 준비되지 않았습니다.")
    already_deleted = db.scalar(text("SELECT contract.request_file_delete(:id)"), {"id": document_id})
    if already_deleted:
        db.execute(text("DELETE FROM contract.contract_documents WHERE document_id=:id"), {"id": document_id})
    db.commit()
    if not already_deleted:
        from .v08_document_worker import cleanup_requested

        engine = build_engine(settings.database_document_url)
        try:
            cleanup_requested(engine, settings.contract_quarantine_dir, document_id, owner)
        finally:
            engine.dispose()
