"""도우미 모델 Client의 내부 REST 통신 테스트."""

import json

import httpx
import pytest

from backend.app.api.errors import ApiError

from backend.app.integrations.assistant_model import (
    AssistantModelClient,
)

from backend.app.modules.chats.assistant_contract import (
    AssistantRequest,
    AssistantResponse,
)


MODEL_ENDPOINT = (
    "https://model.example.test/internal/v1/chats/assist"
)

MODEL_TOKEN = "test-internal-service-token"


@pytest.fixture
def payload():
    """테스트용 도우미 모델 요청."""

    return AssistantRequest(
        request_id="request-1",
        trace_id="trace-1",
        context_version=1,

        message={
            "id": "message-1",
            "role": "user",
            "text": "전세 계약 시 무엇을 확인해야 하나요?",
        },

        structured_context={},
    )


@pytest.fixture
def model_response():
    """테스트용 근거 부족 모델 응답."""

    return {
        "assistant_message": (
            "확인 가능한 법률 근거가 부족합니다."
        ),
        "intent": "LEGAL_QUESTION",
        "answer_status": "NO_EVIDENCE",
        "needs_clarification": False,
        "legal_answer_status": "NO_EVIDENCE",
        "citations": [],
    }


def test_assistant_model_request(
    payload,
    model_response,
):
    """도우미 전용 Endpoint와 인증 정보 및 요청을 검증한다."""

    def handler(request):
        assert request.method == "POST"

        assert str(request.url) == MODEL_ENDPOINT

        assert request.headers["Authorization"] == (
            f"Bearer {MODEL_TOKEN}"
        )

        body = json.loads(request.content)

        assert body["chat_type"] == "ASSIST"
        assert body["actor_type"] == "MEMBER"

        assert body["request_id"] == "request-1"
        assert body["trace_id"] == "trace-1"

        assert body["context_version"] == 1

        assert body["structured_context"] == {
            "values": {},
            "field_states": {},
        }

        return httpx.Response(
            200,
            json=model_response,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = AssistantModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        result = client.respond(payload)

    assert isinstance(result, AssistantResponse)

    assert result.legal_answer_status == "NO_EVIDENCE"
    assert result.citations == []


def test_invalid_assistant_model_response(
    payload,
    model_response,
):
    """허용되지 않은 법률 답변 상태를 거부한다."""

    def handler(request):
        return httpx.Response(
            200,
            json={
                **model_response,
                "legal_answer_status": "UNKNOWN_STATUS",
            },
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = AssistantModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 502
    assert error.value.code == "INVALID_MODEL_RESPONSE"


def test_assistant_model_timeout(payload):
    """모델 응답 시간 초과를 504로 처리한다."""

    def handler(request):
        raise httpx.ReadTimeout(
            "Model timeout",
            request=request,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = AssistantModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 504
    assert error.value.code == "MODEL_TIMEOUT"


@pytest.mark.parametrize(
    "status_code, expected_status, expected_code",
    [
        (401, 502, "MODEL_UPSTREAM_ERROR"),
        (503, 503, "MODEL_PROVIDER_UNAVAILABLE"),
    ],
)
def test_assistant_model_upstream_error(
    payload,
    status_code,
    expected_status,
    expected_code,
):
    """외부 모델 서버 오류를 공통 오류로 변환한다."""

    def handler(request):
        return httpx.Response(status_code)

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = AssistantModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == expected_status
    assert error.value.code == expected_code


def test_assistant_model_missing_configuration(
    payload,
):
    """Endpoint 미설정 시 외부 요청을 차단한다."""

    def handler(request):
        pytest.fail(
            "모델 서버를 호출하면 안 됩니다."
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = AssistantModelClient(
            http,
            "",
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 503
    assert error.value.code == "MODEL_PROVIDER_UNAVAILABLE"