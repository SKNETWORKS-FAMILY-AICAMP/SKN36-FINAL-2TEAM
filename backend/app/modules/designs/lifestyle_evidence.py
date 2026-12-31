
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import uses_v08

from ..chats.privacy import mask_personal_text
from ..chats.v08 import session_for_send

from ..chats.repository import (
    owned_chat,
    recent_message_turns,
)

from .lifestyle_contract import (
    ALLOWED_LIFESTYLE_TYPES,
    LifestyleClassificationInput,
    LifestyleClassificationResult,
    LifestyleMessage,
    LifestylePriority,
)


MAX_LIFESTYLE_TURNS = 5
MAX_MESSAGE_LENGTH = 1200


def load_lifestyle_messages(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    chat_id: UUID,
    *,
    lock: bool = False,
) -> list[LifestyleMessage]:
    """현재 회원 및 설계에 연결된 실제 사용자 발화만 조회한다."""

    is_v08 = uses_v08(db)
    if is_v08:
        chat = session_for_send(db, owner_id, chat_id, lock=lock)
    elif lock:
        chat = owned_chat(db, owner_id, chat_id, for_update=True)
    else:
        chat = owned_chat(db, owner_id, chat_id)

    if (
        chat is None
        or chat.design_id != design_id
        or chat.chat_type != "RECOMMENDATION"
    ):
        raise ApiError(
            404,
            "CHAT_NOT_FOUND",
            "현재 설계의 추천 대화를 찾을 수 없습니다.",
        )

    if is_v08:
        turns = db.execute(text("""
            SELECT message_id AS user_message_id,safe_text AS user_content
            FROM chat.messages WHERE session_id=:chat AND user_id=:owner AND speaker='USER'
            ORDER BY seq DESC LIMIT :limit
        """), {"chat": chat_id, "owner": owner_id, "limit": MAX_LIFESTYLE_TURNS}).all()[::-1]
    else:
        turns = recent_message_turns(
            db,
            chat_id,
            last_turn=chat.last_turn,
            limit=MAX_LIFESTYLE_TURNS,
        )

    messages = []

    for turn in turns:

        content = mask_personal_text(
            turn.user_content
        ).strip()

        if not content:
            continue

        messages.append(
            LifestyleMessage(
                id=str(turn.user_message_id),
                role="user",
                text=content[:MAX_MESSAGE_LENGTH],
            )
        )

    return messages


def build_classification_input(
    messages: list[LifestyleMessage],
    priority: LifestylePriority | None,
) -> LifestyleClassificationInput:
    """생활 유형 분류 모델의 입력을 구성한다."""

    if not messages:
        raise ApiError(
            422,
            "LIFESTYLE_INPUT_REQUIRED",
            "생활 유형 분석에 필요한 대화를 입력해 주세요.",
        )

    return LifestyleClassificationInput(
        messages=messages,
        explicit_priority=priority,
        allowed_types=list(
            ALLOWED_LIFESTYLE_TYPES
        ),
    )


def validate_classification_result(
    payload: LifestyleClassificationInput,
    raw_result: object,
) -> LifestyleClassificationResult:
    """모델의 유형 분류와 발화 근거를 검증한다."""

    try:
        result = (
            LifestyleClassificationResult.model_validate(
                raw_result
            )
        )

    except ValidationError:
        raise ApiError(
            502,
            "INVALID_LIFESTYLE_RESPONSE",
            "생활 유형 분석 결과를 확인할 수 없습니다.",
        ) from None

    allowed_ids = {
        message.id
        for message in payload.messages
    }

    allowed_types = set(
        payload.allowed_types
    )

    for candidate in result.candidates:

        if candidate.type not in allowed_types:
            raise ApiError(
                502,
                "INVALID_LIFESTYLE_RESPONSE",
                "지원하지 않는 생활 유형이 반환되었습니다.",
            )

        if not set(
            candidate.evidence_message_ids
        ).issubset(allowed_ids):

            raise ApiError(
                502,
                "INVALID_LIFESTYLE_EVIDENCE",
                "생활 유형의 발화 근거를 확인할 수 없습니다.",
            )

    return result
