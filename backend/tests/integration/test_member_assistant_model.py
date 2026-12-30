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

        evidence=[
            {
                "evidence_id": "unverified-source",
                "effective_date": "2025-01-01",
            },
        ],

        claim_evidence=[
            {
                "evidence_ids": [
                    "unverified-source",
                ],
            },
        ],

        index_version="test-index-v1",
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 503

    assert (
        response.json()["error"]["code"]
        == "ASSISTANT_SOURCE_UNAVAILABLE"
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


def registered_source():
    return {
        "source_id": "public-law-1",
        "title": "테스트 법령",
        "reference": "제1조",
        "url": "https://law.example.test/article/1",
        "effective_date": "2025-01-01",
        "data_status": "AVAILABLE",
    }


def configure_registry(client, key="chunk-1"):
    import json
    from dataclasses import replace

    client.app.state.settings = replace(
        client.app.state.settings,
        assistant_source_registry=json.dumps({
            key: registered_source(),
        }),
    )


def verified_model_response(**overrides):
    data = {
        "assistant_message": (
            "등록된 근거를 참고해 주세요. "
            "test@example.com"
        ),
        "intent": "LEGAL_QUESTION",
        "answer_status": "ANSWERED",
        "legal_answer_status": "ANSWERED",
        "needs_clarification": False,
        "citations": ["chunk-1"],
        "evidence": [
            {
                "evidence_id": "chunk-1",
                "effective_date": "2025-01-01",
            },
        ],
        "claim_evidence": [
            {"evidence_ids": ["chunk-1"]},
        ],
        "index_version": "test-v1",
    }

    data.update(overrides)

    return AssistantResponse.model_validate(data)


def test_registered_answer_persistence(
    client, owner, chat_id, provider,
):
    configure_registry(client)

    provider.respond.return_value = (
        verified_model_response()
    )

    path = f"{CHATS}/{chat_id}/messages"
    body = make_message()

    response = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert response.status_code == 200, response.text

    data = response.json()["data"]

    assert data["chatbot_type"] == "ASSISTANT"
    assert data["answer_status"] == "ANSWERED"

    message = data["assistant_message"]

    assert message["citations"] == [registered_source()]
    assert "test@example.com" not in message["content"]
    assert "[가림]" in message["content"]

    assert "evidence" not in message
    assert "claim_evidence" not in message
    assert "index_version" not in message

    # 레지스트리 설정이 변경되어도 기존 답변은 보존한다.
    configure_registry(client, key="other-chunk")

    replay = client.post(
        path,
        headers=owner,
        json=body,
    )

    assert replay.status_code == 200
    assert replay.json()["data"] == data
    assert provider.respond.call_count == 1

    history = client.get(path, headers=owner)

    assert history.status_code == 200

    items = history.json()["data"]["items"]

    assert len(items) == 2
    assert "citations" not in items[0]
    assert items[1] == message

    with client.app.state.session_factory() as db:
        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        )

        assert turn.assistant_metadata["citations"] == [
            registered_source()
        ]


def test_unknown_registered_answer(
    client, owner, chat_id, provider,
):
    configure_registry(client, key="other-chunk")

    provider.respond.return_value = (
        verified_model_response()
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 502

    assert response.json()["error"]["code"] == (
        "INVALID_ASSISTANT_EVIDENCE"
    )

    assert_empty_chat(client, chat_id)


def test_no_evidence_metadata(
    client, owner, chat_id, provider,
):
    path = f"{CHATS}/{chat_id}/messages"

    response = client.post(
        path,
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 200, response.text

    data = response.json()["data"]

    assert data["answer_status"] == "NO_EVIDENCE"
    assert data["assistant_message"]["citations"] == []

    history = client.get(path, headers=owner)

    assert history.status_code == 200

    message = history.json()["data"]["items"][1]

    assert message["answer_status"] == "NO_EVIDENCE"
    assert message["citations"] == []


def test_policy_answer_requires_validation(
    client, owner, chat_id, provider,
):
    configure_registry(client)

    provider.respond.return_value = verified_model_response(
        intent="POLICY_QUESTION",
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 503

    assert response.json()["error"]["code"] == (
        "ASSISTANT_VALIDATION_UNAVAILABLE"
    )

    assert_empty_chat(client, chat_id)


def test_conflicting_answer_status(
    client, owner, chat_id, provider,
):
    configure_registry(client)

    provider.respond.return_value = verified_model_response(
        answer_status="NO_EVIDENCE",
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 502

    assert_empty_chat(client, chat_id)


def configure_policy_registry(client, key="chunk-1"):
    import json
    from dataclasses import replace

    source = {
        **registered_source(),
        "source_id": "policy-source-1",
        "title": "테스트 주거 지원 정책",
        "reference": "공고문 신청 요건",
        "url": "https://policy.example.test/notice/1",
    }

    client.app.state.settings = replace(
        client.app.state.settings,
        assistant_policy_source_registry=json.dumps({
            key: source,
        }),
    )

    return source


def test_policy_verified_source(
    client, owner, chat_id, provider,
):
    source = configure_policy_registry(client)

    provider.respond.return_value = verified_model_response(
        intent="POLICY_QUESTION",
        legal_answer_status=None,
        assistant_message="무조건 신청 자격을 충족합니다.",
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 200, response.text

    data = response.json()["data"]
    message = data["assistant_message"]

    assert data["answer_status"] == "ANSWERED"
    assert message["citations"] == [source]
    assert "legal_answer_status" not in data
    assert "무조건" not in message["content"]
    assert "확정할 수 없습니다" in message["content"]

    assert any(
        "UNKNOWN" in warning
        for warning in message["warnings"]
    )


def test_policy_unknown_source(
    client, owner, chat_id, provider,
):
    configure_policy_registry(client, key="other-chunk")

    provider.respond.return_value = verified_model_response(
        intent="POLICY_QUESTION",
        legal_answer_status=None,
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 502

    assert response.json()["error"]["code"] == (
        "INVALID_ASSISTANT_EVIDENCE"
    )

    assert_empty_chat(client, chat_id)


def test_contract_verified_source(
    client, owner, chat_id, provider,
):
    configure_registry(client)

    provider.respond.return_value = verified_model_response(
        intent="CONTRACT_QUESTION",
        legal_answer_status=None,
        assistant_message="안전한 계약이니 바로 체결하세요.",
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 200, response.text

    message = response.json()["data"]["assistant_message"]

    assert message["citations"] == [registered_source()]
    assert "바로 체결" not in message["content"]
    assert "risk_level" not in message

    assert any(
        "확정하지 않습니다" in warning
        for warning in message["warnings"]
    )


@pytest.mark.parametrize(
    "intent",
    ["POLICY_QUESTION", "CONTRACT_QUESTION"],
)
@pytest.mark.parametrize(
    "status",
    ["NO_EVIDENCE", "CLARIFICATION_REQUIRED"],
)
def test_assistant_non_answered_without_legal_status(
    client, owner, chat_id, provider, intent, status,
):
    provider.respond.return_value = verified_model_response(
        intent=intent,
        legal_answer_status=None,
        answer_status=status,
        needs_clarification=(
            status == "CLARIFICATION_REQUIRED"
        ),
        citations=[],
        claim_evidence=[],
        evidence=[],
        index_version=None,
    )

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=make_message(),
    )

    assert response.status_code == 200, response.text

    data = response.json()["data"]

    assert data["answer_status"] == status
    assert data["assistant_message"]["citations"] == []

    assert data["needs_clarification"] == (
        status == "CLARIFICATION_REQUIRED"
    )
