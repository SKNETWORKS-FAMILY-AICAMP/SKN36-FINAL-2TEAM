"""실제 도우미 모델 서버 연동 검증.

명시적인 환경변수 설정이 있을 때만 외부 모델을 호출한다.
회원 및 대화 데이터는 격리된 SQLite 테스트 DB에 저장한다.
"""

from dataclasses import replace
from os import environ
from uuid import uuid4

import httpx
import pytest
from dotenv import load_dotenv

from backend.app.integrations.assistant_model import (
    AssistantModelClient,
)
from backend.app.modules.chats.assistant_sources import (
    load_source_registry,
)
from backend.tests.integration._support import bearer, login


pytestmark = pytest.mark.skipif(
    environ.get("RUN_ASSISTANT_LIVE_E2E") != "1",
    reason="Assistant LIVE E2E is opt-in",
)

CHATS = "/api/v1/chats"


def test_member_assistant_live_e2e(client, monkeypatch):
    """실제 HTTP 모델 응답과 공개 답변 및 저장 결과를 검증한다."""

    load_dotenv(".env", override=False)

    required = (
        "ASSISTANT_MODEL_ENDPOINT",
        "MODEL_SERVICE_TOKEN",
        "GUEST_LEGAL_SOURCE_REGISTRY",
        "ASSISTANT_POLICY_SOURCE_REGISTRY",
    )

    config = {
        key: environ.get(key, "").strip()
        for key in required
    }

    missing = [
        key for key, value in config.items()
        if not value
    ]

    if missing:
        pytest.fail(
            "Missing LIVE configuration: " + ", ".join(missing),
            pytrace=False,
        )

    legal_registry = config["GUEST_LEGAL_SOURCE_REGISTRY"]
    policy_registry = config["ASSISTANT_POLICY_SOURCE_REGISTRY"]

    # 운영 설정의 출처 형식을 사전 검증한다.
    load_source_registry(legal_registry)
    load_source_registry(policy_registry)

    settings = replace(
        client.app.state.settings,
        assistant_source_registry=legal_registry,
        assistant_policy_source_registry=policy_registry,
    )

    monkeypatch.setattr(
        client.app.state,
        "settings",
        settings,
    )

    owner = bearer(login(client, "123")["tokens"])

    created = client.post(
        CHATS,
        headers=owner,
        json={"chat_type": "ASSISTANT"},
    )

    assert created.status_code == 201

    chat_id = created.json()["data"]["chat"]["chat_id"]

    endpoint = f"{CHATS}/{chat_id}/messages"

    scenarios = [
        (
            "LEGAL_QUESTION",
            "주택임대차보호법에서 대항력의 요건은 무엇인가요?",
        ),
        (
            "CONTRACT_QUESTION",
            "전세 계약 체결 전에 어떤 서류를 확인해야 하나요?",
        ),
        (
            "POLICY_QUESTION",
            "청년 주거 지원 정책의 신청 조건을 알려 주세요.",
        ),
    ]

    recorded_intents = []

    with httpx.Client(
        trust_env=False,
        follow_redirects=False,
    ) as http:

        provider = AssistantModelClient(
            http,
            config["ASSISTANT_MODEL_ENDPOINT"],
            config["MODEL_SERVICE_TOKEN"],
            timeout_seconds=30.0,
        )

        class RecordingProvider:
            def respond(self, payload):
                result = provider.respond(payload)
                recorded_intents.append(result.intent)
                return result

        monkeypatch.setattr(
            client.app.state,
            "assistant_model_provider",
            RecordingProvider(),
        )

        stored = []

        for expected_intent, question in scenarios:
            body = {
                "client_message_id": str(uuid4()),
                "content": question,
                "context_version": 1,
            }

            response = client.post(
                endpoint,
                headers=owner,
                json=body,
            )

            if response.status_code != 200:
                error = response.json().get("error", {})

                pytest.fail(
                    f"{expected_intent}: "
                    f"HTTP {response.status_code}, "
                    f"code={error.get('code', 'UNKNOWN')}",
                    pytrace=False,
                )

            data = response.json()["data"]

            assert recorded_intents[-1] == expected_intent
            assert data["answer_status"] == "ANSWERED"
            assert data["needs_clarification"] is False

            message = data["assistant_message"]

            assert message["content"]
            assert message["citations"]

            assert not {
                "evidence",
                "claim_evidence",
                "index_version",
                "proposed_actions",
            } & set(message)

            stored.extend([
                data["user_message"],
                message,
            ])

            # 재전송 시 실제 모델 서버를 다시 호출하지 않는다.
            call_count = len(recorded_intents)

            replay = client.post(
                endpoint,
                headers=owner,
                json=body,
            )

            assert replay.status_code == 200
            assert replay.json()["data"] == data
            assert len(recorded_intents) == call_count

        history = client.get(
            endpoint,
            headers=owner,
        )

        assert history.status_code == 200
        assert history.json()["data"]["items"] == stored

        assert len(recorded_intents) == 3
        assert len(stored) == 6

        assert client.delete(
            f"{CHATS}/{chat_id}",
            headers=owner,
        ).status_code == 204
