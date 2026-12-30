"""도우미 Supervisor에 전달할 모델 요청을 구성한다."""

from .assistant_contract import (
    AssistantRequest,
    AssistantStructuredContext,
)

from .model_contract import ModelMessage
from .model_request import build_recent_messages
from .models import ChatSession, ChatTurn
from .privacy import mask_personal_text
from .schemas import MessageRequest


def validate_assistant_snapshot(
    chat: ChatSession,
    turns: list[ChatTurn],
) -> None:
    """도우미 세션과 대화 이력의 정합성을 검증한다."""

    if chat.chat_type != "ASSISTANT":
        raise ValueError(
            "Assistant chat session is required"
        )

    for turn in turns:
        if turn.chat_id != chat.chat_id:
            raise ValueError(
                "History does not belong to the chat"
            )

        if turn.turn_no > chat.last_turn:
            raise ValueError(
                "History exceeds the chat snapshot"
            )


def build_assistant_request(
    chat: ChatSession,
    body: MessageRequest,
    turns: list[ChatTurn],
    *,
    request_id: str,
    trace_id: str,
) -> AssistantRequest:
    """도우미 모델 서버에 전달할 최종 요청을 생성한다."""

    validate_assistant_snapshot(chat, turns)

    masked_content = mask_personal_text(
        body.content
    )

    return AssistantRequest(
        chat_type="ASSIST",
        actor_type="MEMBER",
        request_id=request_id,
        trace_id=trace_id,
        context_version=chat.context_version,

        message=ModelMessage(
            id=str(body.client_message_id),
            role="user",
            text=masked_content,
        ),

        # 추천 전용 경제·주거 조건은 전달하지 않는다.
        structured_context=AssistantStructuredContext(),

        recent_messages=build_recent_messages(
            turns
        ),
    )