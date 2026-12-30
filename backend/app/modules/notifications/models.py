from datetime import datetime
from uuid import UUID

from sqlalchemy import JSON, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ...db.base import Base


class Rule(Base):
    __tablename__ = "notification_rules"
    __table_args__ = (
        Index("ix_notification_rules_owner", "owner_id", "rule_id"),
        Index("ix_notification_rules_due", "next_at"),
        {"schema": "contract"},
    )

    rule_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"))
    rule_type: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool]
    version: Mapped[int]
    recurrence: Mapped[str] = mapped_column(String(10))
    day_of_month: Mapped[int | None]
    lead_days: Mapped[int]
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    event_id: Mapped[UUID | None]
    contract_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("contract.lease_contracts.contract_id", ondelete="CASCADE"), unique=True
    )
    source: Mapped[dict | None] = mapped_column(JSON)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("rule_id", "occurrence_key", name="uq_notification_occurrence"),
        Index("ix_notifications_owner_read", "owner_id", "read_at"),
        {"schema": "contract"},
    )

    notification_id: Mapped[UUID] = mapped_column(primary_key=True)
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"))
    rule_id: Mapped[UUID | None] = mapped_column(ForeignKey("contract.notification_rules.rule_id", ondelete="SET NULL"))
    occurrence_key: Mapped[str] = mapped_column(String(180))
    rule_version: Mapped[int]
    notification_type: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(200))
    message: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    target: Mapped[dict | None] = mapped_column(JSON)


class PushDelivery(Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (
        Index("ix_notification_deliveries_due", "due_at"),
        {"schema": "contract"},
    )

    notification_id: Mapped[UUID] = mapped_column(
        ForeignKey("contract.notifications.notification_id", ondelete="CASCADE"), primary_key=True
    )
    device_id: Mapped[UUID] = mapped_column(
        ForeignKey("account.push_devices.device_id", ondelete="CASCADE"), primary_key=True
    )
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int]
