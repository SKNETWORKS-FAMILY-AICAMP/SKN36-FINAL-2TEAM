"""Store contract document processing state and structured results."""

from alembic import op
import sqlalchemy as sa


revision = "0016_contract_documents"
down_revision = "0015_weights_created_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "contract_documents",
        sa.Column("document_id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="SET NULL")),
        sa.Column("item_id", sa.Uuid()),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("verification_status", sa.String(24), nullable=False),
        sa.Column("document_version", sa.Integer(), nullable=False),
        sa.Column("check_version", sa.Integer(), nullable=False),
        sa.Column("verification_version", sa.String(80)),
        sa.Column("consent_version", sa.String(80), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("file_delete_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("review_expires_at", sa.DateTime(timezone=True)),
        sa.Column("file_deleted_at", sa.DateTime(timezone=True)),
        sa.Column("delete_target", sa.String(32)),
        sa.Column("delete_retry_at", sa.DateTime(timezone=True)),
        sa.Column("work_until", sa.DateTime(timezone=True)),
        sa.Column("work_id", sa.Uuid()),
        sa.Column("findings", sa.JSON(), nullable=False),
        sa.Column("approval_token", sa.String(64)),
        sa.Column("fields", sa.JSON()),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("field_version", sa.Integer(), nullable=False),
        sa.Column("confirmed", sa.Boolean(), nullable=False),
        schema="contract",
    )
    op.create_index("ix_contract_documents_work", "contract_documents", ["status", "work_until"], schema="contract")
    op.create_index("ix_contract_documents_file_expiry", "contract_documents", ["file_delete_at"], schema="contract")
    op.create_index("ix_contract_contract_documents_owner_id", "contract_documents", ["owner_id"], schema="contract")


def downgrade() -> None:
    op.drop_table("contract_documents", schema="contract")
