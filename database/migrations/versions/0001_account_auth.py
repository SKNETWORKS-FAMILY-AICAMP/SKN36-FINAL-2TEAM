"""Create the account tables for API-001 through API-004."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.schema import CreateSchema


revision = "0001_account_auth"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(CreateSchema("account", if_not_exists=True))
    op.create_table(
        "users",
        sa.Column("user_id", sa.Uuid(), primary_key=True),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("disabled_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("email", name="uq_account_users_email"),
        schema="account",
    )
    op.create_table(
        "user_consents",
        sa.Column("consent_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("consent_type", sa.String(30), nullable=False),
        sa.Column("policy_version", sa.String(7), nullable=False),
        sa.Column("agreed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("user_id", "consent_type", "policy_version", "agreed_at", name="uq_account_consents_event"),
        sa.CheckConstraint("consent_type IN ('TERMS', 'PRIVACY', 'CONTRACT_DOC', 'NOTIFICATION')", name="ck_account_consent_type"),
        schema="account",
    )
    op.create_table(
        "auth_sessions",
        sa.Column("session_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("family_id", sa.Uuid(), sa.ForeignKey("account.auth_sessions.session_id", ondelete="CASCADE"), nullable=False),
        sa.Column("refresh_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rotated_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("refresh_hash", name="uq_account_auth_sessions_refresh_hash"),
        schema="account",
    )
    for column in ("user_id", "family_id", "expires_at"):
        op.create_index(f"ix_account_auth_sessions_{column}", "auth_sessions", [column], schema="account")


def downgrade() -> None:
    op.drop_table("auth_sessions", schema="account")
    op.drop_table("user_consents", schema="account")
    op.drop_table("users", schema="account")
