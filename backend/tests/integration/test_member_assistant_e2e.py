"""회원 도우미 전체 API 및 모델 HTTP 통신 E2E 검증."""

import json
from dataclasses import replace
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from backend.app.integrations.assistant_model import AssistantModelClient
from backend.app.modules.chats.models import ChatSession, ChatTurn
from backend.tests.integration._support import bearer, login


CHATS = "/api/v1/chats"

MODEL_ENDPOINT = "https://model.example.test/internal/v1/chats/assist"

SERVICE_TOKEN = "test-internal-service-token"

# 100자를 초과하는 인용 ID로 DTO 중복 선언 재발을 검증한다.
CHUNK_ID = "chunk-" + "x" * 120

LEGAL_SOURCE = {
    "source_id": "law-test-1",
    "title": "테스트 법령",
    "reference": "제1조",
    "url": "https://law.example.test/article/1",
    "effective_date": "2025-01-01",
    "data_status": "AVAILABLE",
}

POLICY_SOURCE = {
    **LEGAL_SOURCE,
    "source_id": "policy-test-1",
    "title": "테스트 청년 주거정책",
    "reference": "신청 조건",
    "url": "https://policy.example.test/notice/1",
}


def create_chat(client, headers, chat_type="ASSISTANT"):
    response = client.post(
        CHATS,
        headers=headers,
        json={"chat_type": chat_type},
    )

    assert response.status_code == 201, response.text

    return response.json()["data"]["chat"]["chat_id"]


def message_body(content):
    return {
        "client_message_id": str(uuid4()),
        "content": content,
        "context_version": 1,
    }


def model_answer(
    intent="LEGAL_QUESTION",
    status="ANSWERED",
    **overrides,
):
    answered = status == "ANSWERED"

    data = {
        "assistant_message": "테스트 모델 응답",
        "intent": intent,
        "answer_status": status,
        "legal_answer_status": (
            status if intent == "LEGAL_QUESTION" else None
        ),
        "needs_clarification": (
            status == "CLARIFICATION_REQUIRED"
        ),
        "citations": [CHUNK_ID] if answered else [],
        "evidence": [
            {
                "evidence_id": CHUNK_ID,
                "effective_date": "2025-01-01",
            }
        ] if answered else [],
        "claim_evidence": [
            {"evidence_ids": [CHUNK_ID]}
        ] if answered else [],
        "index_version": "test-index-v1" if answered else None,
    }

    data.update(overrides)

    return data


@pytest.fixture
def http_model(client, monkeypatch):
    """실제 HTTP Client를 사용하되 외부 네트워크는 호출하지 않는다."""

    calls = []

    state = {
        "answer": model_answer(),
        "failure": None,
    }

    def handle(request):
        assert request.method == "POST"
        assert str(request.url) == MODEL_ENDPOINT

        # 회원 JWT가 아닌 내부 서비스 토큰만 전달되어야 한다.
        assert request.headers["Authorization"] == (
            f"Bearer {SERVICE_TOKEN}"
        )

        assert "Cookie" not in request.headers

        payload = json.loads(request.content)

        assert payload["chat_type"] == "ASSIST"
        assert payload["actor_type"] == "MEMBER"
        assert payload["request_id"] == payload["trace_id"]

        assert payload["structured_context"] == {
            "values": {},
            "field_states": {},
        }

        calls.append(payload)

        before_reply = state.pop("before_reply", None)

        if before_reply is not None:
            before_reply()

        failure = state["failure"]

        if failure == "timeout":
            raise httpx.ReadTimeout(
                "Test timeout",
                request=request,
            )

        if failure == "unavailable":
            return httpx.Response(503)

        if failure == "upstream":
            return httpx.Response(500)

        if failure == "invalid_json":
            return httpx.Response(200, content=b"invalid json")

        if failure == "redirect":
            return httpx.Response(
                307,
                headers={"Location": "https://other.example.test"},
            )

        return httpx.Response(
            200,
            json=state["answer"],
        )

    settings = replace(
        client.app.state.settings,
        assistant_source_registry=json.dumps({
            CHUNK_ID: LEGAL_SOURCE,
        }),
        assistant_policy_source_registry=json.dumps({
            CHUNK_ID: POLICY_SOURCE,
        }),
        recommendation_chat_mode="LEGACY",
    )

    monkeypatch.setattr(
        client.app.state,
        "settings",
        settings,
    )

    transport = httpx.MockTransport(handle)

    with httpx.Client(transport=transport) as http:
        monkeypatch.setattr(
            client.app.state,
            "assistant_model_provider",
            AssistantModelClient(
                http,
                MODEL_ENDPOINT,
                SERVICE_TOKEN,
            ),
        )

        yield calls, state


def test_member_assistant_full_lifecycle(client, http_model):
    """생성부터 연속 질의, 조회, 재전송 및 삭제까지 검증한다."""

    calls, state = http_model

    owner = bearer(login(client, "123")["tokens"])
    other = bearer(login(client, "456")["tokens"])

    assert client.post(
        CHATS,
        json={"chat_type": "ASSISTANT"},
    ).status_code == 401

    chat_id = create_chat(client, owner)

    recommendation_id = create_chat(
        client,
        owner,
        "RECOMMENDATION",
    )

    endpoint = f"{CHATS}/{chat_id}/messages"

    # 다른 회원에게 대화 접근을 허용하지 않는다.
    assert client.get(
        endpoint,
        headers=other,
    ).status_code == 404

    assert client.post(
        endpoint,
        headers=other,
        json=message_body("다른 회원의 질문"),
    ).status_code == 404

    assert not calls

    # 추천 챗봇과 도우미의 호출 경로 분리
    recommendation = client.post(
        f"{CHATS}/{recommendation_id}/messages",
        headers=owner,
        json=message_body("월 소득은 300만원입니다."),
    )

    assert recommendation.status_code == 200, recommendation.text
    assert not calls

    for chat_type, expected_id in (
        ("ASSISTANT", chat_id),
        ("RECOMMENDATION", recommendation_id),
    ):
        response = client.get(
            CHATS,
            headers=owner,
            params={"chat_type": chat_type},
        )

        assert response.status_code == 200

        assert [
            row["chat_id"]
            for row in response.json()["data"]["items"]
        ] == [expected_id]

    # 7턴 대화를 통해 최근 5턴 제한 및 전체 저장을 검증한다.
    scenarios = [
        (
            "LEGAL_QUESTION",
            "ANSWERED",
            "연락처 010-1234-5678, 전세 계약 질문",
        ),
        (
            "CONTRACT_QUESTION",
            "ANSWERED",
            "계약서에서 무엇을 확인해야 하나요?",
        ),
        (
            "POLICY_QUESTION",
            "ANSWERED",
            "청년 주거정책을 알려 주세요.",
        ),
        (
            "LEGAL_QUESTION",
            "CLARIFICATION_REQUIRED",
            "이 상황에 적용되나요?",
        ),
        (
            "LEGAL_QUESTION",
            "NO_EVIDENCE",
            "근거가 없으면 어떻게 하나요?",
        ),
        (
            "CONTRACT_QUESTION",
            "ANSWERED",
            "계약 조건을 다시 확인하고 싶어요.",
        ),
        (
            "LEGAL_QUESTION",
            "ANSWERED",
            "앞에서 설명한 내용을 정리해 주세요.",
        ),
    ]

    stored_messages = []

    for intent, status, question in scenarios:

        state["answer"] = model_answer(
            intent,
            status,
            assistant_message="테스트 응답 test@example.com",
            proposed_actions=[
                {"internal_action": "PRIVATE_TEST_VALUE"},
            ],
        )

        body = message_body(question)

        response = client.post(
            endpoint,
            headers=owner,
            json=body,
        )

        assert response.status_code == 200, response.text
        assert response.headers["Cache-Control"] == "no-store"

        data = response.json()["data"]

        assert data["chatbot_type"] == "ASSISTANT"
        assert data["answer_status"] == status

        assert data["needs_clarification"] == (
            status == "CLARIFICATION_REQUIRED"
        )

        payload = calls[-1]

        assert len(payload["recent_messages"]) == min(
            len(stored_messages),
            10,
        )

        assert [
            item["text"]
            for item in payload["recent_messages"]
        ] == [
            item["content"]
            for item in stored_messages[-10:]
        ]

        assistant = data["assistant_message"]

        if status == "ANSWERED":
            expected_source = (
                POLICY_SOURCE
                if intent == "POLICY_QUESTION"
                else LEGAL_SOURCE
            )

            assert assistant["citations"] == [expected_source]

        else:
            assert assistant["citations"] == []

        # 원본 개인정보와 내부 모델 정보가 노출되지 않아야 한다.
        assert "010-1234-5678" not in response.text
        assert "test@example.com" not in response.text
        assert "PRIVATE_TEST_VALUE" not in response.text
        assert CHUNK_ID not in response.text

        for field in (
            "evidence",
            "claim_evidence",
            "index_version",
            "proposed_actions",
            "extracted_values",
        ):
            assert field not in assistant

        stored_messages.extend([
            data["user_message"],
            assistant,
        ])

        # 동일 요청은 모델을 재호출하지 않고 기존 결과를 반환한다.
        call_count = len(calls)

        replay = client.post(
            endpoint,
            headers=owner,
            json=body,
        )

        assert replay.status_code == 200
        assert replay.json()["data"] == data
        assert len(calls) == call_count

    assert len(calls) == 7

    assert "010-1234-5678" not in calls[0]["message"]["text"]
    assert "[가림]" in calls[0]["message"]["text"]

    # 페이지 경계를 대화 턴 중간으로 나누어 누락 및 중복 검사
    collected = []
    cursor = None

    for _ in range(10):
        params = {"limit": 3}

        if cursor:
            params["cursor"] = cursor

        response = client.get(
            endpoint,
            headers=owner,
            params=params,
        )

        assert response.status_code == 200, response.text

        page = response.json()["data"]

        collected.extend(page["items"])

        cursor = page.get("next_cursor")

        if not cursor:
            break

    assert cursor is None
    assert collected == stored_messages

    assert len({
        item["message_id"]
        for item in collected
    }) == 14

    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        turns = list(db.scalars(
            select(ChatTurn)
            .where(ChatTurn.chat_id == UUID(chat_id))
            .order_by(ChatTurn.turn_no)
        ))

        assert chat.last_turn == 7
        assert chat.context_entries == {}
        assert len(turns) == 7
        assert all(turn.assistant_metadata for turn in turns)

        recommendation_turn = db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(recommendation_id)
            )
        )

        assert recommendation_turn.assistant_metadata is None

    # 삭제 시 대화 턴과 출처 정보도 함께 삭제되어야 한다.
    assert client.delete(
        f"{CHATS}/{chat_id}",
        headers=owner,
    ).status_code == 204

    assert client.get(
        endpoint,
        headers=owner,
    ).status_code == 404

    with client.app.state.session_factory() as db:
        assert db.get(ChatSession, UUID(chat_id)) is None

        assert db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        ) is None


@pytest.mark.parametrize(
    "failure, expected_status, expected_code",
    [
        ("timeout", 504, "MODEL_TIMEOUT"),
        ("unavailable", 503, "MODEL_PROVIDER_UNAVAILABLE"),
        ("upstream", 502, "MODEL_UPSTREAM_ERROR"),
        ("invalid_json", 502, "INVALID_MODEL_RESPONSE"),
        ("redirect", 502, "MODEL_UPSTREAM_ERROR"),
        ("unknown_source", 502, "INVALID_ASSISTANT_EVIDENCE"),
        ("future_date", 502, "INVALID_ASSISTANT_EVIDENCE"),
    ],
)
def test_assistant_http_failure_recovery(
    client,
    http_model,
    failure,
    expected_status,
    expected_code,
):
    """실패한 요청은 저장하지 않고 동일 ID 재시도를 허용한다."""

    calls, state = http_model

    owner = bearer(login(client, "123")["tokens"])
    chat_id = create_chat(client, owner)

    endpoint = f"{CHATS}/{chat_id}/messages"

    if failure == "unknown_source":
        state["answer"] = model_answer(
            citations=["unknown-chunk"],
            evidence=[{"evidence_id": "unknown-chunk"}],
            claim_evidence=[
                {"evidence_ids": ["unknown-chunk"]},
            ],
        )

    elif failure == "future_date":
        state["answer"] = model_answer(
            evidence=[
                {
                    "evidence_id": CHUNK_ID,
                    "effective_date": "2999-01-01",
                },
            ],
        )

    else:
        state["failure"] = failure

    body = message_body("계약 관련 법률 질문입니다.")

    response = client.post(
        endpoint,
        headers=owner,
        json=body,
    )

    assert response.status_code == expected_status, response.text
    assert response.json()["error"]["code"] == expected_code

    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        assert chat.last_turn == 0

        assert db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        ) is None

    state["failure"] = None
    state["answer"] = model_answer()

    retry = client.post(
        endpoint,
        headers=owner,
        json=body,
    )

    assert retry.status_code == 200, retry.text
    assert len(calls) == 2

    history = client.get(
        endpoint,
        headers=owner,
    )

    assert len(history.json()["data"]["items"]) == 2


def test_assistant_openapi_contract(client):
    """실제 Swagger에 노출되는 API 및 공개 스키마를 검증한다."""

    assert client.get("/docs").status_code == 200

    response = client.get("/openapi.json")

    assert response.status_code == 200

    schema = response.json()
    paths = schema["paths"]

    operations = [
        (CHATS, "post"),
        (CHATS, "get"),
        (f"{CHATS}/{{chat_id}}/messages", "post"),
        (f"{CHATS}/{{chat_id}}/messages", "get"),
        (f"{CHATS}/{{chat_id}}", "delete"),
    ]

    for path, method in operations:
        assert method in paths[path]
        assert {"HTTPBearer": []} in paths[path][method]["security"]

    message = schema["components"]["schemas"]["Message"]["properties"]

    assert {
        "answer_status",
        "legal_answer_status",
        "followup_question",
        "citations",
        "warnings",
    } <= set(message)

    assert not {
        "evidence",
        "claim_evidence",
        "index_version",
        "proposed_actions",
    } & set(message)


def test_assistant_cursor_scope(client, http_model):
    """다른 회원 및 세션의 Cursor 재사용을 차단한다."""

    owner = bearer(login(client, "123")["tokens"])
    other = bearer(login(client, "456")["tokens"])

    first_id = create_chat(client, owner)
    second_id = create_chat(client, owner)
    other_id = create_chat(client, other)

    endpoint = f"{CHATS}/{first_id}/messages"

    sent = client.post(
        endpoint,
        headers=owner,
        json=message_body("법률 질문입니다."),
    )

    assert sent.status_code == 200, sent.text

    first = client.get(
        endpoint,
        headers=owner,
        params={"limit": 1},
    )

    assert first.status_code == 200

    cursor = first.json()["data"]["next_cursor"]

    assert cursor

    # 다른 세션 및 회원에게 Cursor를 사용할 수 없다.
    for chat_id, headers in (
        (second_id, owner),
        (other_id, other),
    ):
        result = client.get(
            f"{CHATS}/{chat_id}/messages",
            headers=headers,
            params={"cursor": cursor},
        )

        assert result.status_code == 400
        assert result.json()["error"]["code"] == (
            "INVALID_CURSOR"
        )

    invalid = client.get(
        endpoint,
        headers=owner,
        params={"cursor": "invalid-cursor"},
    )

    assert invalid.status_code == 400

    # 정상 Cursor는 기존 세션에서 계속 사용할 수 있다.
    valid = client.get(
        endpoint,
        headers=owner,
        params={"cursor": cursor},
    )

    assert valid.status_code == 200

    assert valid.json()["data"]["items"][0]["role"] == (
        "ASSISTANT"
    )


def test_assistant_chat_list_cursor_scope(client):
    """대화 목록 Cursor를 다른 유형에 사용할 수 없다."""

    owner = bearer(login(client, "123")["tokens"])

    create_chat(client, owner)
    create_chat(client, owner)
    create_chat(client, owner, "RECOMMENDATION")

    response = client.get(
        CHATS,
        headers=owner,
        params={
            "chat_type": "ASSISTANT",
            "limit": 1,
        },
    )

    assert response.status_code == 200

    cursor = response.json()["data"]["next_cursor"]

    assert cursor

    invalid = client.get(
        CHATS,
        headers=owner,
        params={
            "chat_type": "RECOMMENDATION",
            "cursor": cursor,
        },
    )

    assert invalid.status_code == 400

    valid = client.get(
        CHATS,
        headers=owner,
        params={
            "chat_type": "ASSISTANT",
            "cursor": cursor,
        },
    )

    assert valid.status_code == 200

    assert len(valid.json()["data"]["items"]) == 1


def test_assistant_deleted_during_model_call(
    client, http_model,
):
    """모델 응답 대기 중 삭제된 대화를 다시 저장하지 않는다."""

    calls, state = http_model

    owner = bearer(login(client, "123")["tokens"])

    chat_id = create_chat(client, owner)

    def delete_chat():
        with client.app.state.session_factory() as db:
            chat = db.get(ChatSession, UUID(chat_id))

            assert chat is not None

            db.delete(chat)
            db.commit()

    state["before_reply"] = delete_chat

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=message_body("법률 질문입니다."),
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == (
        "CHAT_NOT_FOUND"
    )

    assert len(calls) == 1

    with client.app.state.session_factory() as db:
        assert db.get(ChatSession, UUID(chat_id)) is None

        assert db.scalar(
            select(ChatTurn).where(
                ChatTurn.chat_id == UUID(chat_id)
            )
        ) is None


def test_assistant_last_turn_conflict(client, http_model):
    """컨텍스트 버전이 같아도 대화 턴이 변경되면 충돌 처리한다."""

    from datetime import UTC, datetime

    calls, state = http_model

    owner = bearer(login(client, "123")["tokens"])

    chat_id = create_chat(client, owner)

    def insert_other_turn():
        # 모델 호출 중 별도 요청이 먼저 저장된 상황을 모의한다.
        with client.app.state.session_factory() as db:
            chat = db.get(ChatSession, UUID(chat_id))

            assert chat.context_version == 1
            assert chat.last_turn == 0

            chat.last_turn = 1
            chat.updated_at = datetime.now(UTC)

            db.add(
                ChatTurn(
                    chat_id=chat.chat_id,
                    turn_no=1,
                    client_message_id=uuid4(),
                    input_digest="a" * 64,
                    user_content="먼저 완료된 요청",
                    assistant_content="먼저 저장된 답변",
                    needs_clarification=False,
                    created_at=chat.updated_at,
                )
            )

            db.commit()

    state["before_reply"] = insert_other_turn

    response = client.post(
        f"{CHATS}/{chat_id}/messages",
        headers=owner,
        json=message_body("동시에 들어온 요청"),
    )

    assert response.status_code == 409

    assert response.json()["error"]["code"] == (
        "CONTEXT_CONFLICT"
    )

    assert len(calls) == 1

    with client.app.state.session_factory() as db:
        chat = db.get(ChatSession, UUID(chat_id))

        assert chat.context_version == 1
        assert chat.last_turn == 1

        turns = list(
            db.scalars(
                select(ChatTurn).where(
                    ChatTurn.chat_id == UUID(chat_id)
                )
            )
        )

        assert len(turns) == 1
        assert turns[0].user_content == "먼저 완료된 요청"
