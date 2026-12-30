from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from .models import ContractDocument
from .processor import LocalContractProcessor, Verification
from .schemas import PublicFinding
from .storage import REVIEW_TTL, purge_file, utc


REVIEW_KINDS = {"NAME", "ADDRESS", "SIGNATURE", "STAMP"}
HARD_REJECTION_CODES = {"UNREADABLE", "READ_FAILED", "OCR_FAILED", "RESIDENT_NUMBER", "PHONE", "ACCOUNT_NUMBER"}


def process_next_document(db: Session, root: str, processor: LocalContractProcessor | None) -> bool:
    now = datetime.now(UTC)
    with db.begin():
        expired = db.scalar(
            select(ContractDocument).where(or_(
                and_(ContractDocument.status == "DELETE_PENDING", ContractDocument.delete_retry_at <= now),
                and_(
                    ContractDocument.status.not_in(("DELETED", "DELETE_PENDING")),
                    or_(
                        ContractDocument.owner_id.is_(None),
                        and_(
                            ContractDocument.file_deleted_at.is_(None),
                            or_(ContractDocument.file_delete_at <= now, ContractDocument.review_expires_at <= now),
                        ),
                        and_(ContractDocument.status == "UPLOADING", ContractDocument.work_until <= now),
                    ),
                ),
            )).order_by(ContractDocument.file_delete_at).limit(1).with_for_update(skip_locked=True)
        )
        if expired is not None:
            if expired.owner_id is None:
                target = "DELETED"
            else:
                target = expired.delete_target or ("FIELDS_READY" if expired.status == "FIELDS_READY" else "EXPIRED_DELETED")
            purge_file(expired, root, target, now)
            return True
        if processor is None:
            return False
        claim = _claim_document(db, now)

    if claim is None:
        return False
    document_id, work_id = claim
    with db.begin():
        doc = db.get(ContractDocument, document_id, with_for_update=True, populate_existing=True)
        if doc is not None and doc.work_id == work_id:
            _process_claim(doc, root, processor)
    return True


def _claim_document(db: Session, now: datetime) -> tuple[UUID, UUID] | None:
    doc = db.scalar(
        select(ContractDocument).where(
            ContractDocument.status.in_(("CHECK_QUEUED", "CHECK_RUNNING", "EXTRACT_QUEUED")),
            ContractDocument.owner_id.is_not(None), ContractDocument.file_deleted_at.is_(None),
            ContractDocument.file_delete_at > now,
            or_(ContractDocument.work_until.is_(None), ContractDocument.work_until <= now),
        ).order_by(ContractDocument.received_at).limit(1).with_for_update(skip_locked=True)
    )
    if doc is None:
        return None
    work_id = uuid4()
    doc.work_id = work_id
    doc.work_until = now + timedelta(minutes=2)
    if doc.status == "CHECK_QUEUED":
        doc.status = "CHECK_RUNNING"
    return doc.document_id, work_id


def _process_claim(doc: ContractDocument, root: str, processor: LocalContractProcessor) -> None:
    now = datetime.now(UTC)
    if doc.owner_id is None or utc(doc.file_delete_at) <= now:
        purge_file(doc, root, "DELETED" if doc.owner_id is None else "EXPIRED_DELETED", now)
        return
    try:
        if doc.status == "CHECK_RUNNING":
            verification = processor.verify(doc)
            _apply_verification(doc, root, verification, datetime.now(UTC))
        elif doc.status == "EXTRACT_QUEUED":
            if not doc.approval_token or doc.verification_status != "PASSED":
                raise ApiError(409, "DOCUMENT_NOT_APPROVED", "개인정보 검사와 파일 승인을 먼저 완료해 주세요.")
            extracted = processor.extract(doc)
            now = datetime.now(UTC)
            if utc(doc.file_delete_at) <= now:
                purge_file(doc, root, "EXPIRED_DELETED", now)
                return
            doc.fields = extracted.fields.model_dump(mode="json")
            doc.evidence = [row.model_dump(mode="json") for row in extracted.field_evidence]
            doc.confirmed = False
            doc.field_version = 1
            doc.approval_token = None
            doc.status = "FIELDS_READY"
    except (ApiError, OSError):
        doc.verification_status = "REJECTED"
        purge_file(doc, root, "REJECTED_DELETED", datetime.now(UTC))
    finally:
        doc.work_id = None
        doc.work_until = None


def _apply_verification(doc: ContractDocument, root: str, result: Verification, now: datetime) -> None:
    if utc(doc.file_delete_at) <= now:
        purge_file(doc, root, "EXPIRED_DELETED", now)
        return
    doc.check_version += 1
    doc.verification_version = result.verification_version
    if (
        result.decision == "REJECT" or result.delete_required or result.requires_reupload
        or not result.approval_eligible or HARD_REJECTION_CODES.intersection(result.reason_codes)
        or any(finding.kind not in REVIEW_KINDS for finding in result.findings)
        or (result.decision == "PASS" and result.findings)
        or (result.decision == "REVIEW_REQUIRED" and not result.findings)
    ):
        doc.verification_status = "REJECTED"
        purge_file(doc, root, "REJECTED_DELETED", now)
        return
    if result.decision == "PASS":
        doc.status = "CHECK_PASSED"
        doc.verification_status = "PASSED"
        return
    doc.status = "REVIEW_REQUIRED"
    doc.verification_status = "REVIEW_REQUIRED"
    doc.review_expires_at = min(now + REVIEW_TTL, utc(doc.file_delete_at))
    doc.findings = [
        PublicFinding(finding_id=uuid4(), page_no=row.page_no, bbox=row.bbox, kind=row.kind,
                      verification_status="REVIEW_REQUIRED").model_dump(mode="json")
        for row in result.findings
    ]
