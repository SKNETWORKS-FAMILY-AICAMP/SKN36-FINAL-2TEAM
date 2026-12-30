"""도우미 모델 호출 및 응답 처리 비즈니스 로직."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.orm import Session

from ...api.errors import ApiError

from ...integrations.assistant_model import (
    AssistantModelProvider,
)

from . import repository
from .assistant_contract import AssistantResponse
from .assistant_request import build_assistant_request
from .models import ChatSession
from .schemas import MessageRequest


@dataclass(frozen=True)
class AssistantSnapshot:
    """모델 호출 전 대화 상태를 보존한다."""

    chat_id: UUID
    context_version: int
    last_turn: int

    @classmethod
    def from_chat(
        cls,
        chat: ChatSession,
    ) -> "AssistantSnapshot":
        return cls(
            chat_id=chat.chat_id,
            context_version=chat.context_version,
            last_turn=chat.last_turn,
        )


@dataclass(frozen=True)
class AssistantTurnResult:
    """검증된 모델 호출 결과와 이전 대화 상태."""

    snapshot: AssistantSnapshot
    user_content: str
    response: AssistantResponse


def validate_snapshot(
    chat: ChatSession,
    snapshot: AssistantSnapshot,
) -> None:
    """모델 응답 대기 중 대화가 변경됐는지 확인한다."""

    if (
        chat.chat_type != "ASSISTANT"
        or AssistantSnapshot.from_chat(chat) != snapshot
    ):
        raise ApiError(
            409,
            "CONTEXT_CONFLICT",
            "대화 내용이 변경되었습니다. 다시 시도해 주세요.",
        )


def request_assistant_response(
    db: Session,
    chat: ChatSession,
    body: MessageRequest,
    provider: AssistantModelProvider,
    *,
    request_id: str,
    trace_id: str,
) -> AssistantTurnResult:
    """대화 상태를 확보한 뒤 도우미 모델을 호출한다."""

    snapshot = AssistantSnapshot.from_chat(chat)

    turns = repository.recent_message_turns(
        db,
        snapshot.chat_id,
        last_turn=snapshot.last_turn,
    )

    payload = build_assistant_request(
        chat,
        body,
        turns,
        request_id=request_id,
        trace_id=trace_id,
    )

    # 외부 모델 응답을 기다리는 동안 DB 잠금을 유지하지 않는다.
    db.rollback()

    try:
        response = AssistantResponse.model_validate(
            provider.respond(payload)
        )

    except ValidationError:
        raise ApiError(
            502,
            "INVALID_MODEL_RESPONSE",
            "도우미 모델 응답 형식을 확인할 수 없습니다.",
        ) from None

    return AssistantTurnResult(
        snapshot=snapshot,
        user_content=payload.message.text,
        response=response,
    )
