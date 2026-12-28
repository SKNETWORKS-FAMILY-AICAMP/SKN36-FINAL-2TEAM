from datetime import datetime
from uuid import UUID

import jwt

from ...api.errors import ApiError
from .models import ChatSession


def chat_cursor(row: ChatSession, user_id: UUID, chat_type: str | None, secret: str) -> str:
    return _encode("chat-list", user_id, secret, chat_type=chat_type, chat_id=str(row.chat_id),
                   updated_at=row.updated_at.isoformat())


def chat_cursor_position(cursor: str, user_id: UUID, chat_type: str | None, secret: str) -> tuple[datetime, UUID]:
    payload = _decode(cursor, "chat-list", user_id, secret)
    try:
        if payload["chat_type"] == chat_type:
            return datetime.fromisoformat(payload["updated_at"]), UUID(payload["chat_id"])
    except (KeyError, TypeError, ValueError):
        pass
    raise _invalid_cursor()


def message_cursor(position: int, user_id: UUID, chat_id: UUID, secret: str) -> str:
    return _encode("chat-messages", user_id, secret, chat_id=str(chat_id), position=position)


def message_cursor_position(cursor: str, user_id: UUID, chat_id: UUID, secret: str) -> int:
    payload = _decode(cursor, "chat-messages", user_id, secret)
    position = payload.get("position")
    if payload.get("chat_id") != str(chat_id) or type(position) is not int or position < 1:
        raise _invalid_cursor()
    return position


def _encode(audience: str, user_id: UUID, secret: str, **claims) -> str:
    return jwt.encode({"aud": audience, "sub": str(user_id), **claims}, secret, algorithm="HS256")


def _decode(cursor: str, audience: str, user_id: UUID, secret: str) -> dict:
    try:
        return jwt.decode(cursor, secret, algorithms=["HS256"], audience=audience, subject=str(user_id),
                          options={"require": ["sub"]})
    except jwt.InvalidTokenError:
        raise _invalid_cursor() from None


def _invalid_cursor() -> ApiError:
    return ApiError(400, "INVALID_CURSOR", "대화 조회 커서를 확인해 주세요.")
