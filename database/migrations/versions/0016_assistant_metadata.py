"""Persist public assistant answer metadata."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0016_assistant_metadata"
down_revision = "0015_weights_created_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_turns",
        sa.Column(
            "assistant_metadata",
            postgresql.JSONB(none_as_null=True),
            nullable=True,
        ),
        schema="contract",
    )


def downgrade() -> None:
    op.drop_column(
        "chat_turns",
        "assistant_metadata",
        schema="contract",
    )
