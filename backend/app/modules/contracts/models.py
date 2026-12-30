from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from ...db.base import Base


class ContractDocument(Base):
    __tablename__ = "contract_documents"
    __table_args__ = (
        Index("ix_contract_documents_work", "status", "work_until"),
        Index("ix_contract_documents_file_expiry", "file_delete_at"),
        {"schema": "contract"},
    )

    document_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID | None] = mapped_column(ForeignKey("account.users.user_id", ondelete="SET NULL"), index=True)
    item_id: Mapped[UUID | None]
    status: Mapped[str] = mapped_column(String(32))
    verification_status: Mapped[str] = mapped_column(String(24), default="PENDING")
    document_version: Mapped[int] = mapped_column(default=1)
    check_version: Mapped[int] = mapped_column(default=0)
    verification_version: Mapped[str | None] = mapped_column(String(80))
    consent_version: Mapped[str] = mapped_column(String(80))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    file_delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    review_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delete_target: Mapped[str | None] = mapped_column(String(32))
    delete_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    work_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    work_id: Mapped[UUID | None]
    findings: Mapped[list] = mapped_column(JSON, default=list)
    approval_token: Mapped[str | None] = mapped_column(String(64))
    fields: Mapped[dict | None] = mapped_column(JSON)
    evidence: Mapped[list] = mapped_column(JSON, default=list)
    field_version: Mapped[int] = mapped_column(default=0)
    confirmed: Mapped[bool] = mapped_column(default=False)
