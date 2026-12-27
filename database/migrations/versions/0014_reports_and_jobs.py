"""Persist report metadata and the worker queue for the first report version."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0014_reports_and_jobs"
down_revision = "0013_recommendation_chats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "reports",
        sa.Column("report_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        schema="ops",
    )
    op.create_index("ix_reports_owner_created", "reports", ["user_id", "created_at", "report_id"], schema="ops")
    op.create_table(
        "report_jobs",
        sa.Column("job_id", sa.Uuid(), primary_key=True),
        sa.Column("report_id", sa.Uuid(), sa.ForeignKey("ops.reports.report_id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("status", sa.String(9), server_default="QUEUED", nullable=False),
        sa.Column("source_snapshot", JSONB(), nullable=False),
        sa.Column("content", JSONB()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED')", name="ck_report_job_status"),
        schema="ops",
    )
    op.create_index("ix_report_jobs_queue", "report_jobs", ["status", "created_at", "job_id"], schema="ops")


def downgrade() -> None:
    op.drop_table("report_jobs", schema="ops")
    op.drop_table("reports", schema="ops")
