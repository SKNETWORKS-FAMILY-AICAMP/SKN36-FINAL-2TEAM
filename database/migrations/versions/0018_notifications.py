"""Persist notification rules, occurrences and per-device deliveries."""

import sqlalchemy as sa
from alembic import op


revision = "0018_notifications"
down_revision = "0017_contract_management"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notification_rules",
        sa.Column("rule_id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_type", sa.String(24), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("recurrence", sa.String(10), nullable=False),
        sa.Column("day_of_month", sa.Integer()),
        sa.Column("lead_days", sa.Integer(), nullable=False),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True)),
        sa.Column("event_id", sa.Uuid()),
        sa.Column("contract_id", sa.Uuid(), sa.ForeignKey("contract.lease_contracts.contract_id", ondelete="CASCADE"),
                  unique=True),
        sa.Column("source", sa.JSON()),
        schema="contract",
    )
    op.create_index("ix_notification_rules_owner", "notification_rules", ["owner_id", "rule_id"], schema="contract")
    op.create_index("ix_notification_rules_due", "notification_rules", ["next_at"], schema="contract")
    op.create_table(
        "notifications",
        sa.Column("notification_id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("account.users.user_id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_id", sa.Uuid(), sa.ForeignKey("contract.notification_rules.rule_id", ondelete="SET NULL")),
        sa.Column("occurrence_key", sa.String(180), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("notification_type", sa.String(24), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("message", sa.String(500), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        sa.Column("paid_at", sa.DateTime(timezone=True)),
        sa.Column("target", sa.JSON()),
        sa.UniqueConstraint("rule_id", "occurrence_key", name="uq_notification_occurrence"),
        schema="contract",
    )
    op.create_index("ix_notifications_owner_read", "notifications", ["owner_id", "read_at"], schema="contract")
    op.create_table(
        "notification_deliveries",
        sa.Column("notification_id", sa.Uuid(),
                  sa.ForeignKey("contract.notifications.notification_id", ondelete="CASCADE"), primary_key=True),
        sa.Column("device_id", sa.Uuid(), sa.ForeignKey("account.push_devices.device_id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("due_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        schema="contract",
    )
    op.create_index("ix_notification_deliveries_due", "notification_deliveries", ["due_at"], schema="contract")
    op.execute("""
        INSERT INTO contract.notification_rules
            (rule_id, owner_id, rule_type, title, enabled, version, recurrence, lead_days,
             scheduled_at, next_at, contract_id)
        SELECT gen_random_uuid(), c.owner_id, 'CONTRACT_END', '계약 종료일', true, 1, 'ONCE', 0,
               (r.due_on + time '09:00') AT TIME ZONE 'Asia/Seoul',
               (r.due_on + time '09:00') AT TIME ZONE 'Asia/Seoul', c.contract_id
        FROM contract.contract_reminders r
        JOIN contract.lease_contracts c USING (contract_id)
        WHERE c.notification_opt_in AND r.due_on >= (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date
    """)


def downgrade() -> None:
    op.drop_table("notification_deliveries", schema="contract")
    op.drop_table("notifications", schema="contract")
    op.drop_table("notification_rules", schema="contract")
