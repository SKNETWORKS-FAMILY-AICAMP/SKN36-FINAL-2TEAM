"""Store owner-scoped independent-living design drafts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.schema import CreateSchema


revision = "0006_design_drafts"
down_revision = "0005_kakao_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(CreateSchema("design", if_not_exists=True))
    op.create_table(
        "designs",
        sa.Column("design_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("assets", sa.BigInteger()),
        sa.Column("monthly_income", sa.BigInteger()),
        sa.Column("income_type", sa.String(8)),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(9), nullable=False, server_default="DRAFT"),
        sa.Column("calculation_stale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("assets >= 0", name="ck_designs_assets"),
        sa.CheckConstraint("monthly_income >= 0", name="ck_designs_monthly_income"),
        sa.CheckConstraint("income_type IN ('ACTUAL', 'EXPECTED')", name="ck_designs_income_type"),
        sa.CheckConstraint("status IN ('DRAFT', 'CONFIRMED')", name="ck_designs_status"),
        sa.CheckConstraint("version >= 1", name="ck_designs_version"),
        schema="design",
    )
    op.create_index("ix_designs_owner_updated", "designs", ["user_id", "updated_at", "design_id"], schema="design")


def downgrade() -> None:
    op.drop_table("designs", schema="design")
