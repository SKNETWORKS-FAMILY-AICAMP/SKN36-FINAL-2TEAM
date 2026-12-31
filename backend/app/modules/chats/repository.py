from datetime import datetime
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from .models import ChatSession, ChatTurn
from ...db.v08 import uses_v08
from . import v08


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
    if uses_v08(db):
        return v08.replay_turn(db, chat_id, client_message_id)
    return db.scalar(select(ChatTurn).where(ChatTurn.chat_id == chat_id, ChatTurn.client_message_id == client_message_id))


def message_turns(db: Session, chat_id: UUID, first_turn: int, limit: int) -> list[ChatTurn]:
    return list(db.scalars(select(ChatTurn).where(ChatTurn.chat_id == chat_id, ChatTurn.turn_no >= first_turn)
                           .order_by(ChatTurn.turn_no).limit(limit)))

def recent_message_turns(
    db: Session,
    chat_id: UUID,
    *,
    last_turn: int,
    limit: int = 5,
) -> list[ChatTurn]:
    """현재 대화 스냅샷까지의 최근 대화 턴을 조회한다."""

    if type(limit) is not int or not 1 <= limit <= 5:
        raise ValueError("Invalid history limit")

    if type(last_turn) is not int or last_turn < 0:
        raise ValueError("Invalid last turn")

    if last_turn == 0:
        return []
    if uses_v08(db):
        return v08.recent_turns(db, chat_id, last_turn, limit)

    query = (
        select(ChatTurn)
        .where(
            ChatTurn.chat_id == chat_id,
            ChatTurn.turn_no <= last_turn,
        )
        .order_by(ChatTurn.turn_no.desc())
        .limit(limit)
    )

    rows = list(db.scalars(query))

    # 최근 대화를 조회한 뒤 모델에는 시간순으로 전달한다.
    return list(reversed(rows))
