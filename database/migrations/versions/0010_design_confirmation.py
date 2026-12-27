"""Track the calculation shown to the user and the revision confirmed from it."""

import sqlalchemy as sa
from alembic import op


revision = "0010_design_confirmation"
down_revision = "0009_design_calculations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("design_calculations", sa.Column("calculation_id", sa.Uuid()), schema="design")
    op.create_unique_constraint("uq_design_calculations_calculation", "design_calculations", ["calculation_id"],
                                schema="design")
    op.add_column("design_revisions", sa.Column("calculation_id", sa.Uuid()), schema="design")
    op.add_column("design_revisions", sa.Column("draft_version", sa.Integer()), schema="design")
    op.create_unique_constraint("uq_design_revisions_calculation", "design_revisions", ["calculation_id"],
                                schema="design")
    op.create_check_constraint(
        "ck_design_revisions_calculation_ref", "design_revisions",
        "(calculation_id IS NULL AND draft_version IS NULL) OR "
        "(calculation_id IS NOT NULL AND draft_version IS NOT NULL AND draft_version >= 1)",
        schema="design",
    )


def downgrade() -> None:
    op.drop_constraint("ck_design_revisions_calculation_ref", "design_revisions", schema="design", type_="check")
    op.drop_constraint("uq_design_revisions_calculation", "design_revisions", schema="design", type_="unique")
    op.drop_column("design_revisions", "draft_version", schema="design")
    op.drop_column("design_revisions", "calculation_id", schema="design")
    op.drop_constraint("uq_design_calculations_calculation", "design_calculations", schema="design", type_="unique")
    op.drop_column("design_calculations", "calculation_id", schema="design")
