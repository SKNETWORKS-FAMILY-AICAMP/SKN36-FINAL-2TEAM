"""Persist design calculation snapshots by draft version."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0009_design_calculations"
down_revision = "0008_design_profiles_revisions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "design_calculations",
        sa.Column("design_id", sa.Uuid(), sa.ForeignKey("design.designs.design_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("draft_version", sa.Integer(), primary_key=True),
        sa.Column("input", JSONB(), nullable=False),
        sa.Column("calculation", JSONB(), nullable=False),
        sa.Column("data_version", sa.String(100), nullable=False),
        sa.Column("formula_version", sa.String(100), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("draft_version >= 1", name="ck_design_calculations_version"),
        schema="design",
    )


def downgrade() -> None:
    op.drop_table("design_calculations", schema="design")
