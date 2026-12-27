"""Add draft profiles, savings inputs, and confirmed design snapshots."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0008_design_profiles_revisions"
down_revision = "0007_design_inputs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("designs", sa.Column("profile", JSONB()), schema="design")
    op.add_column("designs", sa.Column("emergency_reserve_won", sa.BigInteger()), schema="design")
    op.add_column("designs", sa.Column("savings_goal_won", sa.BigInteger()), schema="design")
    op.add_column("designs", sa.Column("active_revision_id", sa.Uuid()), schema="design")
    op.create_check_constraint("ck_designs_emergency_reserve", "designs", "emergency_reserve_won >= 0", schema="design")
    op.create_check_constraint("ck_designs_savings_goal", "designs", "savings_goal_won >= 0", schema="design")
    op.create_table(
        "design_revisions",
        sa.Column("revision_id", sa.Uuid(), primary_key=True),
        sa.Column("design_id", sa.Uuid(), sa.ForeignKey("design.designs.design_id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("input", JSONB(), nullable=False),
        sa.Column("calculation", JSONB(), nullable=False),
        sa.Column("data_version", sa.String(100), nullable=False),
        sa.Column("formula_version", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("design_id", "revision_no", name="uq_design_revisions_number"),
        sa.UniqueConstraint("design_id", "revision_id", name="uq_design_revisions_owner_id"),
        sa.CheckConstraint("revision_no >= 1", name="ck_design_revisions_number"),
        schema="design",
    )
    op.create_foreign_key(
        "fk_designs_active_revision", "designs", "design_revisions",
        ["design_id", "active_revision_id"], ["design_id", "revision_id"],
        source_schema="design", referent_schema="design",
    )


def downgrade() -> None:
    op.drop_constraint("fk_designs_active_revision", "designs", schema="design", type_="foreignkey")
    op.drop_table("design_revisions", schema="design")
    op.drop_constraint("ck_designs_savings_goal", "designs", schema="design", type_="check")
    op.drop_constraint("ck_designs_emergency_reserve", "designs", schema="design", type_="check")
    for name in ("active_revision_id", "savings_goal_won", "emergency_reserve_won", "profile"):
        op.drop_column("designs", name, schema="design")
