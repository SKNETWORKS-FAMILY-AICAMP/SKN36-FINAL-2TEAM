"""Store recommendation chats, context and completed message pairs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.schema import CreateSchema


revision = "0013_recommendation_chats"
down_revision = "0012_recommendation_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(CreateSchema("contract", if_not_exists=True))
    op.create_table(
        "chat_sessions",
        sa.Column("chat_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("design_id", sa.Uuid(), sa.ForeignKey("design.designs.design_id", ondelete="SET NULL")),
        sa.Column("chat_type", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("context_version", sa.Integer(), nullable=False),
        sa.Column("context_entries", JSONB(), nullable=False),
        sa.Column("last_turn", sa.Integer(), nullable=False),
        schema="contract",
    )
    op.create_index("ix_chat_sessions_user_updated", "chat_sessions", ["user_id", "updated_at", "chat_id"], schema="contract")
    op.create_table(
        "chat_turns",
        sa.Column("chat_id", sa.Uuid(), sa.ForeignKey("contract.chat_sessions.chat_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("turn_no", sa.Integer(), primary_key=True),
        sa.Column("client_message_id", sa.Uuid(), nullable=False),
        sa.Column("input_digest", sa.String(64), nullable=False),
        sa.Column("user_message_id", sa.Uuid(), nullable=False),
        sa.Column("assistant_message_id", sa.Uuid(), nullable=False),
        sa.Column("user_content", sa.Text(), nullable=False),
        sa.Column("assistant_content", sa.Text(), nullable=False),
        sa.Column("needs_clarification", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("chat_id", "client_message_id", name="uq_chat_turn_client_message"),
        schema="contract",
    )


def downgrade() -> None:
    op.drop_table("chat_turns", schema="contract")
    op.drop_table("chat_sessions", schema="contract")
