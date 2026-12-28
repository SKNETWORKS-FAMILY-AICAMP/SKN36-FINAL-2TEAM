from datetime import UTC, datetime
from hmac import compare_digest, digest
from uuid import UUID

from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..account.rate_limit import LoginRateLimiter
from ..designs.repository import find_owned_design
from ..designs.schemas import as_utc
from ..designs.service import _lock_active_owner
from . import pagination, repository
from .context import ContextEntry, context_data, patch_entries, suggest_entries
from .models import ChatSession, ChatTurn
from .privacy import mask_personal_text
from .schemas import Chat, ChatContext, ChatCreate, ChatType, ContextPatch, Message, MessageRequest, MessageResponse, Page


def create_chat(db: Session, user_id: UUID, body: ChatCreate) -> Chat:
    _lock_active_owner(db, user_id)
    if body.chat_type != "RECOMMENDATION" or body.contract_id is not None:
        raise ApiError(422, "INVALID_CHAT_CONTEXT", "현재는 추천 대화만 생성할 수 있습니다.")
    if body.design_id is not None and find_owned_design(db, user_id, body.design_id) is None:
        raise ApiError(404, "RESOURCE_NOT_FOUND", "연결할 설계를 찾을 수 없습니다.")
    chat = ChatSession(user_id=user_id, design_id=body.design_id, chat_type=body.chat_type,
                       title="독립생활 추천", updated_at=datetime.now(UTC))
    db.add(chat)
    db.flush()
    result = _chat_data(chat)
    db.commit()
    return result


def list_chats(db: Session, user_id: UUID, chat_type: ChatType | None, limit: int, cursor: str | None,
               secret: str) -> Page[Chat]:
    before = pagination.chat_cursor_position(cursor, user_id, chat_type, secret) if cursor is not None else None
    rows = repository.owned_chats(db, user_id, chat_type, limit + 1, before)
    next_cursor = pagination.chat_cursor(rows[limit - 1], user_id, chat_type, secret) if len(rows) > limit else None
    return Page(items=[_chat_data(row) for row in rows[:limit]], next_cursor=next_cursor)


def get_context(db: Session, user_id: UUID, chat_id: UUID) -> ChatContext:
    chat = _require_chat(db, user_id, chat_id)
    return context_data(chat.context_entries, chat.context_version)


def update_context(db: Session, user_id: UUID, chat_id: UUID, body: ContextPatch) -> ChatContext:
    chat = _lock_chat(db, user_id, chat_id)
    _check_version(chat, body.version)
    _set_context(chat, patch_entries(chat.context_entries, body))
    result = context_data(chat.context_entries, chat.context_version)
    db.commit()
    return result


def send_message(db: Session, user_id: UUID, chat_id: UUID, body: MessageRequest, secret: str,
                 limiter: LoginRateLimiter) -> MessageResponse:
    chat = _lock_chat(db, user_id, chat_id)
    fingerprint = digest(secret.encode(), f"chat-message:{chat_id}:{body.content}".encode(), "sha256").hex()
    replay = _replay_message(db, chat, body.client_message_id, fingerprint)
    if replay is not None:
        return replay

    if body.context_version is not None:
        _check_version(chat, body.context_version)
    if not limiter.allow(str(user_id)):
        raise ApiError(429, "RATE_LIMITED", "대화 요청이 많습니다. 잠시 후 다시 시도해 주세요.")

    masked = mask_personal_text(body.content)
    entries, missing = suggest_entries(chat.context_entries, masked)
    _set_context(chat, entries)
    chat.last_turn += 1
    chat.updated_at = datetime.now(UTC)
    turn = ChatTurn(
        chat_id=chat.chat_id, turn_no=chat.last_turn, client_message_id=body.client_message_id,
        input_digest=fingerprint, user_content=masked, assistant_content=_assistant_reply(missing),
        needs_clarification=bool(missing), created_at=chat.updated_at,
    )
    db.add(turn)
    db.flush()
    result = _message_response(turn, context_data(chat.context_entries, chat.context_version))
    db.commit()
    return result


def _replay_message(db: Session, chat: ChatSession, client_message_id: UUID, fingerprint: str) -> MessageResponse | None:
    previous = repository.turn_for_client_message(db, chat.chat_id, client_message_id)
    if previous is None:
        return None
    if not compare_digest(previous.input_digest, fingerprint):
        raise ApiError(409, "CONTEXT_CONFLICT", "같은 메시지 ID에는 같은 내용을 보내 주세요.")
    return _message_response(previous, context_data(chat.context_entries, chat.context_version))


def list_messages(db: Session, user_id: UUID, chat_id: UUID, limit: int, cursor: str | None,
                  secret: str) -> Page[Message]:
    _require_chat(db, user_id, chat_id)
    after = pagination.message_cursor_position(cursor, user_id, chat_id, secret) if cursor is not None else 0
    turns = repository.message_turns(db, chat_id, after // 2 + 1, (limit + 3) // 2)
    positions = [(2 * turn.turn_no - 1 + offset, message)
                 for turn in turns for offset, message in enumerate(_messages(turn))]
    rows = [(position, message) for position, message in positions if position > after]
    next_cursor = pagination.message_cursor(rows[limit - 1][0], user_id, chat_id, secret) if len(rows) > limit else None
    return Page(items=[message for _, message in rows[:limit]], next_cursor=next_cursor)


def delete_chat(db: Session, user_id: UUID, chat_id: UUID) -> None:
    db.delete(_lock_chat(db, user_id, chat_id))
    db.commit()


def _assistant_reply(missing: list[str]) -> str:
    if missing:
        return f"{missing[0]}을(를) 알려 주세요. 추출한 조건은 확인한 뒤 설계에 반영할 수 있어요."
    return "핵심 정보를 확인해 주세요. 확인한 조건은 독립생활 설계에 반영할 수 있어요."


def _set_context(chat: ChatSession, entries: dict[str, ContextEntry]) -> None:
    if entries != chat.context_entries:
        chat.context_entries = entries
        chat.context_version += 1
        chat.updated_at = datetime.now(UTC)


def _check_version(chat: ChatSession, version: int) -> None:
    if chat.context_version != version:
        raise ApiError(409, "CONTEXT_CONFLICT", "핵심 정보가 변경되었습니다. 최신 값을 조회해 주세요.")


def _require_chat(db: Session, user_id: UUID, chat_id: UUID, *, for_update: bool = False) -> ChatSession:
    chat = repository.owned_chat(db, user_id, chat_id, for_update=for_update)
    if chat is None:
        raise ApiError(404, "CHAT_NOT_FOUND", "대화를 찾을 수 없습니다.")
    return chat


def _lock_chat(db: Session, user_id: UUID, chat_id: UUID) -> ChatSession:
    _lock_active_owner(db, user_id)
    return _require_chat(db, user_id, chat_id, for_update=True)


def _chat_data(chat: ChatSession) -> Chat:
    return Chat(chat_id=chat.chat_id, chat_type=chat.chat_type, title=chat.title,
                design_id=chat.design_id, updated_at=as_utc(chat.updated_at))


def _messages(turn: ChatTurn) -> tuple[Message, Message]:
    created_at = as_utc(turn.created_at)
    return (
        Message(message_id=turn.user_message_id, role="USER", content=turn.user_content, created_at=created_at),
        Message(message_id=turn.assistant_message_id, role="ASSISTANT", content=turn.assistant_content, created_at=created_at),
    )


def _message_response(turn: ChatTurn, context: ChatContext) -> MessageResponse:
    user_message, assistant_message = _messages(turn)
    return MessageResponse(user_message=user_message, assistant_message=assistant_message,
                           context=context, needs_clarification=turn.needs_clarification)
