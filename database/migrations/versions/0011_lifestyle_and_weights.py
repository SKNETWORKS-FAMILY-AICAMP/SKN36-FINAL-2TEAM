"""Store prototype lifestyle question sets, AI suggestions, and confirmed weights."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0011_lifestyle_and_weights"
down_revision = "0010_design_confirmation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lifestyle_question_sets",
        sa.Column("question_set_id", sa.Uuid(), primary_key=True),
        sa.Column("revision_id", sa.Uuid(), sa.ForeignKey("design.design_revisions.revision_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("question_version", sa.String(32), nullable=False),
        sa.Column("selection_key", sa.String(150), nullable=False),
        sa.UniqueConstraint("revision_id", "question_version", "selection_key", name="uq_lifestyle_question_selection"),
        schema="design",
    )
    op.create_table(
        "lifestyle_profiles",
        sa.Column("profile_id", sa.Uuid(), primary_key=True),
        sa.Column("question_set_id", sa.Uuid(), sa.ForeignKey(
            "design.lifestyle_question_sets.question_set_id", ondelete="CASCADE"), nullable=False),
        sa.Column("suggestion", JSONB(), nullable=False),
        sa.Column("model_version", sa.String(100), nullable=False),
        schema="design",
    )
    op.create_table(
        "preference_weights",
        sa.Column("weight_id", sa.Uuid(), primary_key=True),
        sa.Column("revision_id", sa.Uuid(), sa.ForeignKey("design.design_revisions.revision_id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("weights", JSONB(), nullable=False),
        sa.Column("lifestyle_profile_id", sa.Uuid(), sa.ForeignKey("design.lifestyle_profiles.profile_id",
                                                                   ondelete="SET NULL")),
        sa.UniqueConstraint("revision_id", "version", name="uq_preference_weights_version"),
        sa.CheckConstraint("version >= 1", name="ck_preference_weights_version"),
        schema="design",
    )


def downgrade() -> None:
    op.drop_table("preference_weights", schema="design")
    op.drop_table("lifestyle_profiles", schema="design")
    op.drop_table("lifestyle_question_sets", schema="design")
