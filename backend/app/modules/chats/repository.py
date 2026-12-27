from datetime import datetime
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from .models import ChatSession, ChatTurn


def owned_chat(db: Session, user_id: UUID, chat_id: UUID, *, for_update: bool = False) -> ChatSession | None:
    query = select(ChatSession).where(ChatSession.chat_id == chat_id, ChatSession.user_id == user_id)
    return db.scalar(query.with_for_update() if for_update else query)


def owned_chats(db: Session, user_id: UUID, chat_type: str | None, limit: int,
                before: tuple[datetime, UUID] | None) -> list[ChatSession]:
    query = select(ChatSession).where(ChatSession.user_id == user_id)
    if chat_type is not None:
        query = query.where(ChatSession.chat_type == chat_type)
    if before is not None:
        query = query.where(tuple_(ChatSession.updated_at, ChatSession.chat_id) < tuple_(*before))
    return list(db.scalars(query.order_by(ChatSession.updated_at.desc(), ChatSession.chat_id.desc()).limit(limit)))


def turn_for_client_message(db: Session, chat_id: UUID, client_message_id: UUID) -> ChatTurn | None:
    return db.scalar(select(ChatTurn).where(ChatTurn.chat_id == chat_id, ChatTurn.client_message_id == client_message_id))


def message_turns(db: Session, chat_id: UUID, first_turn: int, limit: int) -> list[ChatTurn]:
    return list(db.scalars(select(ChatTurn).where(ChatTurn.chat_id == chat_id, ChatTurn.turn_no >= first_turn)
                           .order_by(ChatTurn.turn_no).limit(limit)))
