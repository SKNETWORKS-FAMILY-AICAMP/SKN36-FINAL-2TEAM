"""Create member profiles for API-005 and API-006."""

from alembic import op
import sqlalchemy as sa


revision = "0002_account_profiles"
down_revision = "0001_account_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("users", "email", existing_type=sa.String(254), nullable=True, schema="account")
    op.create_table(
        "user_profiles",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("age_band", sa.String(8)),
        sa.Column("employment_type", sa.String(20)),
        sa.Column("household_size", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("age_band IN ('UNDER_20', '20-24', '25-29', '30-34', '35-39', '40_PLUS')",
                           name="ck_account_user_profiles_age_band"),
        sa.CheckConstraint("employment_type IN ('EMPLOYED', 'SELF_EMPLOYED', 'FREELANCER', 'JOB_SEEKER', 'STUDENT', 'OTHER')",
                           name="ck_account_user_profiles_employment_type"),
        sa.CheckConstraint("household_size >= 1", name="ck_account_user_profiles_household_size"),
        schema="account",
    )


def downgrade() -> None:
    op.alter_column("users", "email", existing_type=sa.String(254), nullable=False, schema="account")
    op.drop_table("user_profiles", schema="account")
