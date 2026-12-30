"""Merge the assistant and document heads and persist lease contracts and analysis jobs."""

from alembic import op
import sqlalchemy as sa


revision = "0017_contract_management"
down_revision = ("0016_assistant_metadata", "0016_contract_documents")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lease_contracts",
        sa.Column("contract_id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("contract.contract_documents.document_id", ondelete="SET NULL")),
        sa.Column("item_id", sa.Uuid()),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("notification_opt_in", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        schema="contract",
    )
    op.create_index("ix_lease_contract_owner", "lease_contracts", ["owner_id", "contract_id"], schema="contract")
    op.create_table(
        "clause_analysis_jobs",
        sa.Column("job_id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("contract.contract_documents.document_id", ondelete="CASCADE")),
        sa.Column("contract_id", sa.Uuid(), sa.ForeignKey("contract.lease_contracts.contract_id", ondelete="CASCADE")),
        sa.Column("source_version", sa.Integer(), nullable=False),
        sa.Column("field_version", sa.Integer(), nullable=False),
        sa.Column("analysis_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("work_until", sa.DateTime(timezone=True)),
        sa.Column("work_id", sa.Uuid()),
        sa.Column("result", sa.JSON()),
        sa.UniqueConstraint("document_id", "analysis_version", name="uq_document_analysis_version"),
        sa.UniqueConstraint("contract_id", "analysis_version", name="uq_contract_analysis_version"),
        schema="contract",
    )
    op.create_index("ix_clause_analysis_work", "clause_analysis_jobs", ["status", "created_at"], schema="contract")
    op.create_table(
        "contract_reminders",
        sa.Column("contract_id", sa.Uuid(), sa.ForeignKey("contract.lease_contracts.contract_id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("due_on", sa.Date(), nullable=False),
        schema="contract",
    )


def downgrade() -> None:
    op.drop_table("contract_reminders", schema="contract")
    op.drop_table("clause_analysis_jobs", schema="contract")
    op.drop_table("lease_contracts", schema="contract")
