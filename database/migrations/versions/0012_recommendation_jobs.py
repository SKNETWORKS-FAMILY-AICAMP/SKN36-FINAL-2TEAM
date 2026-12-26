"""Persist recommendation jobs, immutable inputs, and api_design_v3 results."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.schema import CreateSchema


revision = "0012_recommendation_jobs"
down_revision = "0011_lifestyle_and_weights"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(CreateSchema("ops", if_not_exists=True))
    op.create_table(
        "jobs",
        sa.Column("job_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision_id", sa.Uuid(), sa.ForeignKey("design.design_revisions.revision_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("weight_id", sa.Uuid(), sa.ForeignKey("design.preference_weights.weight_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("retry_of", sa.Uuid(), sa.ForeignKey("ops.jobs.job_id", ondelete="CASCADE")),
        sa.Column("idempotency_key", sa.String(128)),
        sa.Column("status", sa.String(9), server_default="QUEUED", nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("result", JSONB()),
        sa.Column("claim_id", sa.Uuid()),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(64)),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_recommendation_job_key"),
        sa.UniqueConstraint("retry_of", name="uq_recommendation_job_retry"),
        sa.CheckConstraint("status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'CANCELLED')",
                           name="ck_recommendation_job_status"),
        schema="ops",
    )
    op.create_index("ix_recommendation_job_queue", "jobs", ["status", "created_at"], schema="ops")


def downgrade() -> None:
    op.drop_table("jobs", schema="ops")
