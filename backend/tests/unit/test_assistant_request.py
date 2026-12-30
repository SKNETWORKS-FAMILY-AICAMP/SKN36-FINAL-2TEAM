"""도우미 모델 요청 및 대화 이력 검증 테스트."""

from uuid import uuid4

import pytest

from backend.app.modules.chats.assistant_request import (
    build_assistant_request,
    validate_assistant_snapshot,
)

from backend.app.modules.chats.models import (
    ChatSession,
    ChatTurn,
)

from backend.app.modules.chats.schemas import (
    MessageRequest,
)


@pytest.fixture
def chat():
    return ChatSession(
        chat_id=uuid4(),
        chat_type="ASSISTANT",
        context_version=1,
        last_turn=1,
        context_entries={},
    )


@pytest.fixture
def turn(chat):
    return ChatTurn(
        chat_id=chat.chat_id,
        turn_no=1,
        user_message_id=uuid4(),
        assistant_message_id=uuid4(),
        user_content="전세 계약이 무엇인가요?",
        assistant_content="임대차 계약의 한 유형입니다.",
    )


def test_build_assistant_request(chat, turn):
    """도우미 요청의 대화 맥락 및 개인정보 보호를 검증한다."""

    body = MessageRequest(
        client_message_id=uuid4(),
        content=(
            "연락처는 010-1234-5678입니다. "
            "계약 관련 질문이 있습니다."
        ),
    )

    result = build_assistant_request(
        chat,
        body,
        [turn],
        request_id="request-1",
        trace_id="trace-1",
    )

    assert result.chat_type == "ASSIST"
    assert result.actor_type == "MEMBER"
    assert result.context_version == 1

    assert "010-1234-5678" not in result.message.text
    assert "[가림]" in result.message.text

    assert result.structured_context.values == {}
    assert result.structured_context.field_states == {}

    assert len(result.recent_messages) == 2

    assert [
        message.role
        for message in result.recent_messages
    ] == ["user", "assistant"]


def test_reject_recommendation_chat(chat):
    """추천 세션의 도우미 모델 호출을 차단한다."""

    chat.chat_type = "RECOMMENDATION"

    with pytest.raises(ValueError):
        validate_assistant_snapshot(
            chat,
            [],
        )


def test_reject_foreign_chat_history(chat, turn):
    """다른 세션의 대화 이력 전달을 차단한다."""

    turn.chat_id = uuid4()

    with pytest.raises(ValueError):
        validate_assistant_snapshot(
            chat,
            [turn],
        )


def test_reject_future_chat_history(chat, turn):
    """현재 스냅샷 이후의 대화 전달을 차단한다."""

    turn.turn_no = chat.last_turn + 1

    with pytest.raises(ValueError):
        validate_assistant_snapshot(
            chat,
            [turn],
        )