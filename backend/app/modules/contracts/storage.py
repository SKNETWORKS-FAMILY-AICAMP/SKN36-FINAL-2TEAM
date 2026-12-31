from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
from stat import S_ISREG
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, object_session

from ...api.errors import ApiError
from .models import ContractDocument
from .management_models import ClauseAnalysisJob


FILE_TTL = timedelta(hours=24)
REVIEW_TTL = timedelta(hours=1)


def utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def quarantine_path(root: str, document_id: UUID) -> Path:
    directory = Path(root)
    if not directory.is_absolute() or not directory.is_dir():
        raise OSError("quarantine unavailable")
    return directory / f"{document_id}.bin"


def save_upload(root: str, document_id: UUID, content: bytes) -> None:
    path = quarantine_path(root, document_id)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(content)
    except OSError:
        path.unlink(missing_ok=True)
        raise


def document_ref(root: str, document_id: UUID) -> str:
    path = quarantine_path(root, document_id)
    if not S_ISREG(path.lstat().st_mode):
        raise OSError("quarantine object unavailable")
    return path.name


def purge_file(doc: ContractDocument, root: str, target: str, now: datetime) -> None:
    doc.approval_token = None
    doc.work_id = None
    doc.work_until = None
    if target != "FIELDS_READY":
        db = object_session(doc)
        if db is not None:
            db.execute(delete(ClauseAnalysisJob).where(ClauseAnalysisJob.document_id == doc.document_id))
        doc.findings = []
        doc.fields = None
        doc.evidence = []
        doc.confirmed = False
        doc.review_expires_at = None
    try:
        if doc.file_deleted_at is None:
            quarantine_path(root, doc.document_id).unlink(missing_ok=True)
            doc.file_deleted_at = now
    except OSError:
        doc.status = "DELETE_PENDING"
        doc.delete_target = target
        doc.delete_retry_at = now + timedelta(seconds=30)
    else:
        doc.status = target
        doc.delete_target = None
        doc.delete_retry_at = None


def owned_document(db: Session, owner_id: UUID, document_id: UUID, *, lock: bool = False) -> ContractDocument:
    query = select(ContractDocument).where(
        ContractDocument.document_id == document_id, ContractDocument.owner_id == owner_id,
        ContractDocument.status.not_in(("UPLOADING", "DELETED")),
    )
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    document = db.scalar(query)
    if document is None or document.delete_target == "DELETED":
        raise ApiError(404, "DOCUMENT_NOT_FOUND", "계약서 문서를 찾을 수 없습니다.")
    return document
