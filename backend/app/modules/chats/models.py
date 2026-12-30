from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Index, JSON, String, Text, UniqueConstraint, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...db.base import Base


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    __table_args__ = (Index("ix_chat_sessions_user_updated", "user_id", "updated_at", "chat_id"), {"schema": "contract"})

    chat_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"))
    design_id: Mapped[UUID | None] = mapped_column(ForeignKey("design.designs.design_id", ondelete="SET NULL"))
    chat_type: Mapped[str] = mapped_column(String(16))
    title: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    context_version: Mapped[int] = mapped_column(default=1)
    context_entries: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), default=dict)
    last_turn: Mapped[int] = mapped_column(default=0)


class ChatTurn(Base):
    __tablename__ = "chat_turns"
    __table_args__ = (UniqueConstraint("chat_id", "client_message_id", name="uq_chat_turn_client_message"), {"schema": "contract"})

    chat_id: Mapped[UUID] = mapped_column(ForeignKey("contract.chat_sessions.chat_id", ondelete="CASCADE"), primary_key=True)
    turn_no: Mapped[int] = mapped_column(primary_key=True)
    client_message_id: Mapped[UUID] = mapped_column(Uuid)
    input_digest: Mapped[str] = mapped_column(String(64))
    user_message_id: Mapped[UUID] = mapped_column(Uuid, default=uuid4)
    assistant_message_id: Mapped[UUID] = mapped_column(Uuid, default=uuid4)
    user_content: Mapped[str] = mapped_column(Text)
    assistant_content: Mapped[str] = mapped_column(Text)
    needs_clarification: Mapped[bool]

    assistant_metadata: Mapped[dict | None] = mapped_column(
        JSON(none_as_null=True).with_variant(
            JSONB(none_as_null=True),
            "postgresql",
        ),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
