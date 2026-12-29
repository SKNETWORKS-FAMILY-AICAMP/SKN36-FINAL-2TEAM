
"""Track confirmed recommendation weight creation time."""

import sqlalchemy as sa
from alembic import op


revision = "0015_weights_created_at"
down_revision = "0014_reports_and_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:

    # 기존 데이터의 저장 시각을 임의로 생성하지 않는다.
    op.add_column(
        "preference_weights",
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        schema="design",
    )

    # 신규 데이터부터 저장 시각을 기록한다.
    op.alter_column(
        "preference_weights",
        "created_at",
        existing_type=sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        schema="design",
    )


def downgrade() -> None:

    op.drop_column(
        "preference_weights",
        "created_at",
        schema="design",
    )
