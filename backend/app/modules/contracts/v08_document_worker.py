from datetime import UTC, datetime, timedelta
from json import dumps
from types import SimpleNamespace
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import ensure_service_role
from .processor import LocalContractProcessor
from .schemas import PublicFinding
from .storage import quarantine_path
from .v08_documents import normalized_lease
from .worker import HARD_REJECTION_CODES, REVIEW_KINDS


def store_receipt(db, document_id, owner, key, digest, expires, item, consent) -> None:
    db.execute(text("""
        INSERT INTO contract.contract_documents(document_id,user_id,object_key,file_digest,expires_at,item_id)
        VALUES (:id,:owner,:key,:digest,:expires,:item)
    """), {"id": document_id, "owner": owner, "key": key, "digest": digest, "expires": expires, "item": item})
    db.execute(text("""
        INSERT INTO contract.api_document_state(document_id,user_id,consent_version,phase)
        VALUES (:id,:owner,:consent,'CHECK')
    """), {"id": document_id, "owner": owner, "consent": consent})


def _remove_file(db: Session, root: str, row) -> None:
    path = quarantine_path(root, row.document_id)
    if row.object_key != path.name:
        raise OSError("unsupported contract storage key")
    path.unlink(missing_ok=True)
    db.execute(text("SELECT contract.confirm_file_deleted(:id,:key)"), {"id": row.document_id, "key": row.object_key})


def cleanup_requested(engine: Engine, root: str, document_id: UUID, owner: UUID) -> None:
    try:
        with Session(engine) as db, db.begin():
            ensure_service_role(db, "eh_v08_document")
            row = db.execute(text("""
                SELECT document_id,object_key FROM contract.file_cleanup_queue
                WHERE user_id=:owner AND document_id=:id AND reason='USER_DELETE'
            """), {"owner": owner, "id": document_id}).one_or_none()
            if row is not None:
                _remove_file(db, root, row)
            db.execute(text("""
                DELETE FROM contract.contract_documents
                WHERE user_id=:owner AND document_id=:id AND error_code='USER_DELETE' AND file_deleted_at IS NOT NULL
            """), {"owner": owner, "id": document_id})
    except OSError:
        raise ApiError(503, "CONTRACT_STORAGE_UNAVAILABLE", "계약서 파일을 정리하지 못했습니다.") from None


def _verification(db: Session, row, result, now: datetime) -> None:
    contradictory = ((result.decision == "PASS" and result.findings) or
                     (result.decision == "REVIEW_REQUIRED" and not result.findings))
    if (result.decision == "REJECT" or result.delete_required or result.requires_reupload or
            not result.approval_eligible or HARD_REJECTION_CODES.intersection(result.reason_codes) or
            any(finding.kind not in REVIEW_KINDS for finding in result.findings) or contradictory):
        _fail(db, row.document_id)
        return
    # Persist only validated bounding boxes and the public review category.
    findings = [PublicFinding(finding_id=uuid4(),kind=item.kind,page_no=item.page_no,bbox=item.bbox,
                              verification_status="REVIEW_REQUIRED").model_dump(mode="json") for item in result.findings]
    db.execute(text("""
        UPDATE contract.contract_documents SET mask_state=:mask, processing_state='CHECKED',review_expires_at=:review
        WHERE document_id=:id
    """), {"mask": "PASS" if result.decision == "PASS" else "FAIL",
           "review": min(row.expires_at, row.created_at + timedelta(hours=1), now + timedelta(hours=1)),
           "id": row.document_id})
    db.execute(text("""
        UPDATE contract.api_document_state SET phase='IDLE',findings=CAST(:findings AS jsonb),
            verification_version=:version WHERE document_id=:id
    """), {"findings": dumps(findings), "version": result.verification_version, "id": row.document_id})


def _extraction(db: Session, row, result) -> None:
    fields = result.fields
    evidence = [item.model_dump(mode="json") for item in result.field_evidence]
    db.execute(text("""
        UPDATE contract.contract_documents SET processing_state='EXTRACTED',lease_type=:lease,deposit_won=:deposit,
            rent_won=:rent,start_date=:start,end_date=:end,field_evidence=CAST(:evidence AS jsonb)
        WHERE document_id=:id
    """), {"id": row.document_id, "lease": normalized_lease(fields.lease_type), "deposit": fields.deposit,
           "rent": fields.monthly_rent, "start": fields.start_date, "end": fields.end_date, "evidence": dumps(evidence)})
    db.execute(text("""
        UPDATE contract.api_document_state SET phase='IDLE',approval_token=NULL,field_version=1,
            fields=CAST(:fields AS jsonb),field_evidence=CAST(:evidence AS jsonb) WHERE document_id=:id
    """), {"fields": fields.model_dump_json(), "evidence": dumps(evidence), "id": row.document_id})


def _fail(db: Session, document_id: UUID) -> None:
    db.execute(text("UPDATE contract.contract_documents SET processing_state='FAILED',error_code='READ_FAILURE' "
                    "WHERE document_id=:id"), {"id": document_id})
    db.execute(text("UPDATE contract.api_document_state SET phase='IDLE',approval_token=NULL WHERE document_id=:id"),
               {"id": document_id})


def process_next(db: Session, root: str, processor: LocalContractProcessor | None) -> bool:
    with db.begin():
        ensure_service_role(db, "eh_v08_document")
        cleanup = db.execute(text("""
            SELECT q.document_id,q.object_key,q.reason FROM contract.file_cleanup_queue q
            JOIN contract.api_document_state s USING(document_id) JOIN contract.contract_documents d USING(document_id)
            WHERE q.due_at<=now() OR q.reason='USER_DELETE'
            ORDER BY q.due_at,q.document_id LIMIT 1 FOR UPDATE OF d SKIP LOCKED
        """)).one_or_none()
        if cleanup is not None:
            _remove_file(db, root, cleanup)
            if cleanup.reason == "USER_DELETE":
                db.execute(text("DELETE FROM contract.contract_documents WHERE document_id=:id"),
                           {"id": cleanup.document_id})
            return True
        expired = db.scalar(text("SELECT contract.expire_documents(50)"))
        if processor is None:
            return bool(expired)
        row = db.execute(text("""
            SELECT d.document_id,d.version,d.expires_at,d.created_at,d.approved_at,s.phase,
                   s.approval_token,s.verification_version
            FROM contract.contract_documents d JOIN contract.api_document_state s USING(document_id)
            WHERE d.object_key=d.document_id::text||'.bin' AND d.file_deleted_at IS NULL
              AND d.error_code IS NULL AND d.expires_at>clock_timestamp()
              AND ((s.phase='CHECK' AND d.processing_state='UPLOADED'
                 AND d.created_at+interval '1 hour'>clock_timestamp())
                OR (s.phase='EXTRACT' AND d.approved_at IS NOT NULL AND d.processing_state='CHECKED'))
            ORDER BY d.created_at,d.document_id LIMIT 1 FOR UPDATE OF d SKIP LOCKED
        """)).one_or_none()
        if row is None:
            return bool(expired)
        view = SimpleNamespace(document_id=row.document_id, document_version=row.version, check_version=row.version,
                               approval_token=row.approval_token, verification_version=row.verification_version,
                               file_delete_at=row.expires_at)
        try:
            if row.phase == "CHECK":
                result = processor.verify(view)
                _verification(db, row, result, datetime.now(UTC))
            else:
                result = processor.extract(view)
                if row.expires_at > datetime.now(UTC):
                    _extraction(db, row, result)
        except (ApiError, OSError, ValueError):
            _fail(db, row.document_id)
        return True
