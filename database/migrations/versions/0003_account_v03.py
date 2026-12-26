"""Add V03 account fields and storage for logout device unlinking."""

import sqlalchemy as sa
from alembic import op


revision = "0003_account_v03"
down_revision = "0002_account_profiles"
branch_labels = None
depends_on = None

AGE_CHECK = "ck_account_user_profiles_age_band"
OLD_AGE_VALUES = "age_band IN ('UNDER_20', '20-24', '25-29', '30-34', '35-39', '40_PLUS')"
NEW_AGE_VALUES = "age_band IN ('UNDER_20', '20-24', '25-29', '30-34', '35-39', '40_PLUS', '35_PLUS')"


def upgrade() -> None:
    op.add_column("users", sa.Column("nickname", sa.String(100), nullable=False, server_default="사용자"),
                  schema="account")
    op.drop_constraint(AGE_CHECK, "user_profiles", schema="account", type_="check")
    op.create_check_constraint(AGE_CHECK, "user_profiles", NEW_AGE_VALUES, schema="account")
    op.create_table(
        "push_devices",
        sa.Column("device_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(7), nullable=False),
        sa.Column("push_token", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("push_token", name="uq_account_push_devices_token"),
        sa.CheckConstraint("platform IN ('ANDROID', 'IOS', 'WEB')", name="ck_account_push_devices_platform"),
        schema="account",
    )
    op.create_index("ix_account_push_devices_user_id", "push_devices", ["user_id"], schema="account")


def downgrade() -> None:
    op.drop_constraint(AGE_CHECK, "user_profiles", schema="account", type_="check")
    op.create_check_constraint(AGE_CHECK, "user_profiles", OLD_AGE_VALUES, schema="account")
    op.drop_table("push_devices", schema="account")
    op.drop_column("users", "nickname", schema="account")
