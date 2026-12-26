"""Move authentication to Kakao and queue legacy test accounts for removal."""

import sqlalchemy as sa
from alembic import op


revision = "0005_kakao_accounts"
down_revision = "0004_account_deletion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "kakao_accounts",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("kakao_id", sa.String(20), nullable=False),
        sa.UniqueConstraint("kakao_id", name="uq_account_kakao_accounts_kakao_id"),
        schema="account",
    )
    op.create_table(
        "kakao_flows",
        sa.Column("state_hash", sa.String(64), primary_key=True),
        sa.Column("proof_hash", sa.String(64), nullable=False),
        sa.Column("nonce", sa.String(64), nullable=False),
        sa.Column("redirect_uri", sa.String(2048), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE")),
        sa.Column("session_id", sa.Uuid()),
        schema="account",
    )
    op.create_index("ix_account_kakao_flows_expires_at", "kakao_flows", ["expires_at"], schema="account")
    op.create_table(
        "kakao_signups",
        sa.Column("token_hash", sa.String(64), primary_key=True),
        sa.Column("proof_hash", sa.String(64), nullable=False),
        sa.Column("kakao_id", sa.String(20), nullable=False),
        sa.Column("nickname", sa.String(100), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        schema="account",
    )
    op.create_index("ix_account_kakao_signups_expires_at", "kakao_signups", ["expires_at"], schema="account")
    op.create_index("ix_account_kakao_signups_kakao_id", "kakao_signups", ["kakao_id"], schema="account")
    op.add_column("account_deletions", sa.Column("kakao_unlinked_at", sa.DateTime(timezone=True)), schema="account")

    # All accounts from earlier revisions were password-based test accounts.
    op.execute("UPDATE account.users SET disabled_at = now() WHERE disabled_at IS NULL")
    op.execute("DELETE FROM account.deletion_authorizations")
    op.execute("""
        INSERT INTO account.account_deletions (user_id, next_attempt_at, attempts)
        SELECT user_id, now(), 0 FROM account.users
        ON CONFLICT (user_id) DO NOTHING
    """)
    op.drop_column("users", "password_hash", schema="account")


def downgrade() -> None:
    raise NotImplementedError("Kakao-only migration cannot restore removed password credentials or deleted accounts.")
