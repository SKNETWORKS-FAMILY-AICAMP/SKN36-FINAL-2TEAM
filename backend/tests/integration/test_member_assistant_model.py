"""회원 도우미 챗봇 모델 연동 및 데이터 정합성 테스트."""

from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from backend.app.api.errors import ApiError
from backend.app.modules.chats.assistant_contract import (
    AssistantResponse,
)
from backend.app.modules.chats.models import (
    ChatSession,
    ChatTurn,
)
from backend.tests.integration._support import (
    bearer,
    login,
)


CHATS = "/api/v1/chats"


@pytest.fixture
def owner(client):
    return bearer(login(client, "123")["tokens"])


@pytest.fixture
def chat_id(client, owner):
    response = client.post(
        CHATS,
        headers=owner,
        json={"chat_type": "ASSISTANT"},
    )

    assert response.status_code == 201, response.text

    return response.json()["data"]["chat"]["chat_id"]


@pytest.fixture
def provider(client):
    """실제 모델 서버 대신 테스트 Provider를 주입한다."""

    model = Mock()

    model.respond.return_value = AssistantResponse(
        assistant_message="확인 가능한 법률 근거가 부족합니다.",
        intent="LEGAL_QUESTION",
        answer_status="NO_EVIDENCE",
        needs_clarification=False,
        legal_answer_status="NO_EVIDENCE",
    )

    client.app.state.assistant_model_provider = model

    return model


def make_message(
    content: str = "전세 계약 관련 질문입니다.",
    version: int = 1,
) -> dict:
    """독립된 테스트 메시지를 생성한다."""

    return {
        "client_message_id": str(uuid4()),
        "content": content,
        "context_version": version,
    }


def assert_empty_chat(client, chat_id):
    """실패한 요청이 대화 상태를 변경하지 않았는지 확인한다."""

    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        assert chat is not None
        assert chat.last_turn == 0
        assert chat.context_entries == {}

        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        )

        assert turn is None


def test_assistant_model_conversation(
    client,
    owner,
    chat_id,
    provider,
):
    """모델 호출, 마스킹, 저장 및 연속 대화를 검증한다."""

    endpoint = f"{CHATS}/{chat_id}/messages"

    recommendation_provider = Mock()

    client.app.state.recommendation_model_provider = (
        recommendation_provider
    )

    body = make_message(
        "연락처는 010-1234-5678입니다. 전세 계약 질문입니다."
    )

    response = client.post(
        endpoint,
        headers=owner,
        json=body,
    )

    assert response.status_code == 200, response.text

    first = response.json()["data"]

    payload = provider.respond.call_args.args[0]

    assert payload.chat_type == "ASSIST"
    assert payload.actor_type == "MEMBER"
    assert payload.recent_messages == []

    assert payload.structured_context.values == {}
    assert payload.structured_context.field_states == {}

    assert "010-1234-5678" not in payload.message.text
    assert "[가림]" in payload.message.text

    assert "[가림]" in first["user_message"]["content"]

    assert first["context"]["values"] == {}
    assert first["context"]["version"] == 1

    # 추천 모델은 호출하지 않아야 한다.
    recommendation_provider.respond.assert_not_called()

    # 동일 메시지 재전송은 기존 저장 결과를 반환한다.
    replay = client.post(
        endpoint,
        headers=owner,
        json=body,
    )

    assert replay.status_code == 200
    assert replay.json()["data"] == first
    assert provider.respond.call_count == 1

    # 동일 ID로 다른 내용을 전달하면 충돌 처리한다.
    conflict = client.post(
        endpoint,
        headers=owner,
        json={
            **body,
            "content": "다른 질문입니다.",
        },
    )

    assert conflict.status_code == 409
    assert provider.respond.call_count == 1

    # 다음 질문에는 이전 대화가 포함되어야 한다.
    followup = client.post(
        endpoint,
        headers=owner,
        json=make_message("그럼 어떤 정보를 확인해야 하나요?"),
    )

    assert followup.status_code == 200, followup.text

    payload = provider.respond.call_args.args[0]

    assert len(payload.recent_messages) == 2

    assert [
        message.role
        for message in payload.recent_messages
    ] == ["user", "assistant"]

    # 저장된 대화 이력을 조회한다.
    history = client.get(
        endpoint,
        headers=owner,
    )

    assert history.status_code == 200

    items = history.json()["data"]["items"]

    assert len(items) == 4

    assert [
        item["role"]
        for item in items
    ] == ["USER", "ASSISTANT", "USER", "ASSISTANT"]

    # DB에도 두 개의 완결된 대화 턴만 저장되어야 한다.
    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        turns = list(
            db.scalars(
                select(ChatTurn)
                .where(ChatTurn.chat_id == UUID(chat_id))
                .order_by(ChatTurn.turn_no)
            )
        )

        assert chat.last_turn == 2
        assert chat.context_entries == {}
        assert len(turns) == 2

        assert "010-1234-5678" not in turns[0].user_content


def test_assistant_model_ownership(
    client,
    chat_id,
    provider,
):
    """다른 회원은 모델 호출 자체가 불가능해야 한다."""

    other = bearer(login(client, "456")["tokens"])

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=other,
        json=make_message(),
    )

    assert response.status_code == 404

    provider.respond.assert_not_called()

    assert_empty_chat(client, chat_id)


def test_assistant_model_clarification(
    client,
    owner,
    chat_id,
    provider,
):
    """추가 정보가 필요한 상황을 정상 처리한다."""

    provider.respond.return_value = AssistantResponse(
        assistant_message="계약 조건을 알려 주세요.",
        intent="CONTRACT_QUESTION",
        answer_status="CLARIFICATION_REQUIRED",
        needs_clarification=True,
        legal_answer_status="CLARIFICATION_REQUIRED",
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 200, response.text

    data = response.json()["data"]

    assert data["needs_clarification"] is True
    assert data["assistant_message"]["content"]


@pytest.mark.parametrize(
    "status, code",
    [
        (503, "MODEL_PROVIDER_UNAVAILABLE"),
        (504, "MODEL_TIMEOUT"),
        (502, "MODEL_UPSTREAM_ERROR"),
    ],
)
def test_assistant_model_failure(
    client,
    owner,
    chat_id,
    provider,
    status,
    code,
):
    """모델 장애 발생 시 메시지를 저장하지 않는다."""

    provider.respond.side_effect = ApiError(
        status,
        code,
        "모델 서버 오류",
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == status

    assert response.json()["error"]["code"] == code

    assert_empty_chat(client, chat_id)


def test_invalid_assistant_model_response(
    client,
    owner,
    chat_id,
    provider,
):
    """필수 필드가 누락된 모델 응답을 차단한다."""

    provider.respond.return_value = {
        "assistant_message": "불완전한 응답",
    }

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 502

    assert (
        response.json()["error"]["code"]
        == "INVALID_MODEL_RESPONSE"
    )

    assert_empty_chat(client, chat_id)


def test_unverified_answer_is_blocked(
    client,
    owner,
    chat_id,
    provider,
):
    """근거 검증 전에는 모델 답변을 공개하거나 저장하지 않는다."""

    provider.respond.return_value = AssistantResponse(
        assistant_message="검증되지 않은 법률 답변",
        intent="LEGAL_QUESTION",
        answer_status="ANSWERED",
        needs_clarification=False,
        legal_answer_status="ANSWERED",
        citations=["unverified-source"],
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 503

    assert (
        response.json()["error"]["code"]
        == "ASSISTANT_VALIDATION_UNAVAILABLE"
    )

    assert "검증되지 않은 법률 답변" not in response.text

    assert_empty_chat(client, chat_id)


def test_assistant_model_snapshot_conflict(
    client,
    owner,
    chat_id,
    provider,
):
    """모델 응답 대기 중 대화 상태가 변경되면 저장을 차단한다."""

    original_response = provider.respond.return_value

    def respond(payload):
        # 별도 DB 세션에서 상태 변경을 모의한다.
        with client.app.state.session_factory() as db:
            chat = db.get(ChatSession, UUID(chat_id))

            chat.context_version += 1

            db.commit()

        return original_response

    provider.respond.side_effect = respond

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 409

    assert (
        response.json()["error"]["code"]
        == "CONTEXT_CONFLICT"
    )

    assert_empty_chat(client, chat_id)

    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        assert chat.context_version == 2


def test_assistant_model_stale_request(
    client,
    owner,
    chat_id,
    provider,
):
    """오래된 컨텍스트 버전의 요청을 모델 호출 전에 거부한다."""

    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        chat.context_version = 2

        db.commit()

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(version=1),
    )

    assert response.status_code == 409

    provider.respond.assert_not_called()

    assert_empty_chat(client, chat_id)