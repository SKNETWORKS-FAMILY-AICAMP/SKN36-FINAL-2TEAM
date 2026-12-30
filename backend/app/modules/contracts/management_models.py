from datetime import date, datetime
from uuid import UUID

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...db.base import Base


class LeaseContract(Base):
    __tablename__ = "lease_contracts"
    __table_args__ = (Index("ix_lease_contract_owner", "owner_id", "contract_id"), {"schema": "contract"})

    contract_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"))
    document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("contract.contract_documents.document_id", ondelete="SET NULL")
    )
    item_id: Mapped[UUID | None]
    fields: Mapped[dict] = mapped_column(JSON)
    notification_opt_in: Mapped[bool]
    version: Mapped[int]


class ClauseAnalysisJob(Base):
    __tablename__ = "clause_analysis_jobs"
    __table_args__ = (
        UniqueConstraint("document_id", "analysis_version", name="uq_document_analysis_version"),
        UniqueConstraint("contract_id", "analysis_version", name="uq_contract_analysis_version"),
        Index("ix_clause_analysis_work", "status", "created_at"),
        {"schema": "contract"},
    )

    job_id: Mapped[UUID] = mapped_column(primary_key=True)
    document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("contract.contract_documents.document_id", ondelete="CASCADE")
    )
    contract_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("contract.lease_contracts.contract_id", ondelete="CASCADE")
    )
    source_version: Mapped[int]
    field_version: Mapped[int]
    analysis_version: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    work_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    work_id: Mapped[UUID | None]
    result: Mapped[dict | None] = mapped_column(JSON)


class ContractReminder(Base):
    __tablename__ = "contract_reminders"
    __table_args__ = ({"schema": "contract"},)

    contract_id: Mapped[UUID] = mapped_column(
        ForeignKey("contract.lease_contracts.contract_id", ondelete="CASCADE"), primary_key=True
    )
    due_on: Mapped[date]
