"""회원 도우미 챗봇 세션 및 처리 경계 통합 테스트."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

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
    """테스트용 회원 인증 정보를 생성한다."""

    return bearer(login(client, "123")["tokens"])


@pytest.fixture
def assistant_chat(client, owner):
    """도우미 대화 세션을 생성한다."""

    response = client.post(
        CHATS,
        headers=owner,
        json={"chat_type": "ASSISTANT"},
    )

    assert response.status_code == 201, response.text

    return response.json()["data"]["chat"]


def test_create_assistant_chat(
    client,
    assistant_chat,
):
    """도우미 세션이 올바른 유형으로 저장되는지 확인한다."""

    assert assistant_chat["chat_type"] == "ASSISTANT"

    assert assistant_chat["title"] == "독립생활 도우미"

    chat_id = UUID(assistant_chat["chat_id"])

    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, chat_id)

        assert chat is not None
        assert chat.chat_type == "ASSISTANT"
        assert chat.design_id is None
        assert chat.context_entries == {}
        assert chat.context_version == 1


def test_assistant_chat_requires_authentication(client):
    """비회원의 회원 도우미 세션 생성을 차단한다."""

    response = client.post(
        CHATS,
        json={"chat_type": "ASSISTANT"},
    )

    assert response.status_code == 401


def test_chat_type_filter(
    client,
    owner,
    assistant_chat,
):
    """추천 대화와 도우미 대화의 목록을 구분한다."""

    recommendation = client.post(
        CHATS,
        headers=owner,
        json={"chat_type": "RECOMMENDATION"},
    )

    assert recommendation.status_code == 201

    for chat_type in ("ASSISTANT", "RECOMMENDATION"):
        response = client.get(
            CHATS,
            headers=owner,
            params={"chat_type": chat_type},
        )

        assert response.status_code == 200

        items = response.json()["data"]["items"]

        assert len(items) == 1
        assert items[0]["chat_type"] == chat_type


@pytest.mark.parametrize(
    "extra",
    [
        {"design_id": str(uuid4())},
        {"contract_id": str(uuid4())},
    ],
)
def test_assistant_rejects_unsupported_resource_links(
    client,
    owner,
    extra,
):
    """아직 지원하지 않는 설계·계약 연결을 차단한다."""

    response = client.post(
        CHATS,
        headers=owner,
        json={
            "chat_type": "ASSISTANT",
            **extra,
        },
    )

    assert response.status_code == 422

    assert (
        response.json()["error"]["code"]
        == "INVALID_CHAT_CONTEXT"
    )


def test_assistant_rejects_recommendation_context(
    client,
    owner,
    assistant_chat,
):
    """도우미에서 추천 설계 컨텍스트 사용을 차단한다."""

    chat_id = assistant_chat["chat_id"]
    endpoint = f"{CHATS}/{chat_id}/context"

    response = client.get(
        endpoint,
        headers=owner,
    )

    assert response.status_code == 422

    response = client.patch(
        endpoint,
        headers=owner,
        json={
            "version": 1,
            "values": {
                "monthly_income": 3_000_000,
            },
        },
    )

    assert response.status_code == 422

    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        assert chat.context_entries == {}
        assert chat.context_version == 1


def test_assistant_message_requires_model(
    client,
    owner,
    assistant_chat,
):
    """모델 미연동 상태에서 추천 로직 실행과 저장을 방지한다."""

    chat_id = assistant_chat["chat_id"]

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json={
            "client_message_id": str(uuid4()),
            "content": "전세 계약 시 무엇을 확인해야 하나요?",
            "context_version": 1,
        },
    )

    assert response.status_code == 503

    assert (
        response.json()["error"]["code"]
        == "MODEL_PROVIDER_UNAVAILABLE"
    )

    # 실패한 요청의 대화 및 추천 조건이 저장되지 않아야 한다.
    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        assert chat.last_turn == 0
        assert chat.context_entries == {}
        assert chat.context_version == 1

        turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        )

        assert turn is None


def test_assistant_chat_ownership(
    client,
    assistant_chat,
):
    """다른 회원의 도우미 세션 접근을 차단한다."""

    other = bearer(login(client, "456")["tokens"])

    chat_id = assistant_chat["chat_id"]
    endpoint = f"{CHATS}/{chat_id}"

    requests = [
        ("GET", f"{endpoint}/messages", {}),
        ("GET", f"{endpoint}/context", {}),
        ("DELETE", endpoint, {}),
        (
            "POST",
            f"{endpoint}/messages",
            {
                "json": {
                    "client_message_id": str(uuid4()),
                    "content": "계약서 질문입니다.",
                }
            },
        ),
        (
            "PATCH",
            f"{endpoint}/context",
            {
                "json": {
                    "version": 1,
                    "values": {},
                }
            },
        ),
    ]

    for method, url, kwargs in requests:
        response = client.request(
            method,
            url,
            headers=other,
            **kwargs,
        )

        assert response.status_code == 404

        assert (
            response.json()["error"]["code"]
            == "CHAT_NOT_FOUND"
        )


def test_delete_assistant_chat(
    client,
    owner,
    assistant_chat,
):
    """도우미 세션을 삭제하고 이후 접근을 차단한다."""

    chat_id = assistant_chat["chat_id"]
    endpoint = f"{CHATS}/{chat_id}"

    messages = client.get(
        f"{endpoint}/messages",
        headers=owner,
    )

    assert messages.status_code == 200
    assert messages.json()["data"]["items"] == []

    response = client.delete(
        endpoint,
        headers=owner,
    )

    assert response.status_code == 204
    assert response.content == b""

    deleted = client.get(
        f"{endpoint}/messages",
        headers=owner,
    )

    assert deleted.status_code == 404

    with client.app.state.session_factory() as db:
        assert db.get(
            ChatSession,
            UUID(chat_id),
        ) is None