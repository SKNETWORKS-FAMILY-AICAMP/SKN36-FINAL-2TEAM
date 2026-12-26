"""Store one-time deletion approvals and durable deletion requests."""

import sqlalchemy as sa
from alembic import op


revision = "0004_account_deletion"
down_revision = "0003_account_v03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "deletion_authorizations",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        schema="account",
    )
    op.create_table(
        "account_deletions",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        schema="account",
    )
    op.create_index("ix_account_account_deletions_next_attempt_at", "account_deletions", ["next_attempt_at"],
                    schema="account")


def downgrade() -> None:
    op.drop_table("account_deletions", schema="account")
    op.drop_table("deletion_authorizations", schema="account")
