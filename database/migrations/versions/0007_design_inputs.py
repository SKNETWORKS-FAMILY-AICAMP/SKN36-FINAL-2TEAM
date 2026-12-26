"""Store expenses, location, and housing conditions on design drafts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB


revision = "0007_design_inputs"
down_revision = "0006_design_drafts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("designs", sa.Column("expenses", JSONB(), server_default="[]", nullable=False), schema="design")
    op.add_column("designs", sa.Column("location", JSONB()), schema="design")
    op.add_column("designs", sa.Column("housing", JSONB()), schema="design")


def downgrade() -> None:
    op.drop_column("designs", "housing", schema="design")
    op.drop_column("designs", "location", schema="design")
    op.drop_column("designs", "expenses", schema="design")
