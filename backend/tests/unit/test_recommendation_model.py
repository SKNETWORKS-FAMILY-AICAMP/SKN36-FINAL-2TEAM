
import json

import httpx
import pytest

from backend.app.api.errors import ApiError

from backend.app.integrations.recommendation_model import (
    RecommendationModelClient,
)

from backend.app.modules.chats.model_contract import (
    SupervisorRequest,
    SupervisorResponse,
)


MODEL_ENDPOINT = "https://model.example.test/recommend"
MODEL_TOKEN = "test-internal-service-token"


@pytest.fixture
def payload():
    return SupervisorRequest(
        message={
            "id": "message-1",
            "role": "user",
            "text": "월 실수령액은 300만 원이에요.",
        },
        chat_type="RECOMMEND",
        current_question_key="monthly_income",
        structured_context={
            "values": {},
            "field_states": {},
        },
        available_actions=[
            "monthly_income",
            "monthly_expenses_won",
        ],
    )


@pytest.fixture
def model_response():
    return {
        "intent": "COLLECT_CONDITION",
        "answer_status": "NEEDS_INPUT",
        "assistant_message": (
            "월 실수령액 300만 원을 확인해 주세요. "
            "월 생활비는 얼마인가요?"
        ),
        "extracted_values": {
            "monthly_income": 3_000_000,
        },
        "field_states": {
            "monthly_income": "PRESENT",
        },
        "next_question_key": "monthly_expenses_won",
        "target_question_key": None,
        "handoff_target": None,
        "legal_answer_status": None,
        "tool_results": [],
    }


def test_model_request_and_response(
    payload,
    model_response,
):
    def handler(request):
        assert request.method == "POST"
        assert str(request.url) == MODEL_ENDPOINT

        assert request.headers["Authorization"] == (
            f"Bearer {MODEL_TOKEN}"
        )

        body = json.loads(request.content)

        assert body["chat_type"] == "RECOMMEND"

        assert body["message"] == {
            "id": "message-1",
            "role": "user",
            "text": "월 실수령액은 300만 원이에요.",
        }

        assert body["structured_context"] == {
            "values": {},
            "field_states": {},
        }

        assert body["current_question_key"] == (
            "monthly_income"
        )

        return httpx.Response(
            200,
            json=model_response,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = RecommendationModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        result = client.respond(payload)

    assert isinstance(
        result,
        SupervisorResponse,
    )

    assert result.extracted_values.monthly_income == (
        3_000_000
    )

    assert result.next_question_key == (
        "monthly_expenses_won"
    )


@pytest.mark.parametrize(
    "endpoint, token",
    [
        ("", MODEL_TOKEN),
        (MODEL_ENDPOINT, ""),
    ],
)
def test_missing_model_configuration(
    payload,
    endpoint,
    token,
):
    def handler(request):
        pytest.fail("모델 서버를 호출하면 안 됩니다.")

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = RecommendationModelClient(
            http,
            endpoint,
            token,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 503
    assert error.value.code == (
        "MODEL_PROVIDER_UNAVAILABLE"
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://model.example.test/recommend",
        "http://model.example.test/recommend",
        "https://user:password@model.example.test",
        "https://model.example.test?token=secret",
        "https://model.example.test#fragment",
        "/relative/path",
    ],
)
def test_invalid_model_endpoint(
    payload,
    endpoint,
):
    def handler(request):
        pytest.fail("잘못된 주소로 요청하면 안 됩니다.")

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = RecommendationModelClient(
            http,
            endpoint,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 503
    assert error.value.code == "MODEL_CONFIG_INVALID"


@pytest.mark.parametrize(
    "status, expected_status, expected_code",
    [
        (401, 502, "MODEL_UPSTREAM_ERROR"),
        (500, 502, "MODEL_UPSTREAM_ERROR"),
        (429, 503, "MODEL_PROVIDER_UNAVAILABLE"),
        (503, 503, "MODEL_PROVIDER_UNAVAILABLE"),
    ],
)
def test_model_http_errors(
    payload,
    status,
    expected_status,
    expected_code,
):
    def handler(request):
        return httpx.Response(
            status,
            json={
                "detail": "Internal upstream error",
            },
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = RecommendationModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == expected_status
    assert error.value.code == expected_code


def test_model_timeout(payload):
    def handler(request):
        raise httpx.ReadTimeout(
            "Timeout",
            request=request,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = RecommendationModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 504
    assert error.value.code == "MODEL_TIMEOUT"


def test_model_connection_failure(payload):
    def handler(request):
        raise httpx.ConnectError(
            "Connection failed",
            request=request,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = RecommendationModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 503
    assert error.value.code == (
        "MODEL_PROVIDER_UNAVAILABLE"
    )


@pytest.mark.parametrize(
    "invalid_fields",
    [
        {"assistant_message": ""},
        {"extracted_values": {"monthly_income": -1}},
        {"extracted_values": {"monthly_income": True}},
        {"extracted_values": {"monthly_income": "3000000"}},
        {"extracted_values": {"user_id": "invalid"}},
        {"handoff_target": "UNKNOWN"},
    ],
)
def test_invalid_model_response(
    payload,
    model_response,
    invalid_fields,
):
    model_response.update(invalid_fields)

    def handler(request):
        return httpx.Response(
            200,
            json=model_response,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = RecommendationModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 502
    assert error.value.code == (
        "INVALID_MODEL_RESPONSE"
    )


def test_non_json_model_response(payload):
    def handler(request):
        return httpx.Response(
            200,
            text="<html>Invalid response</html>",
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = RecommendationModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 502
    assert error.value.code == (
        "INVALID_MODEL_RESPONSE"
    )


def test_model_does_not_follow_redirects(payload):
    calls = []

    def handler(request):
        calls.append(str(request.url))

        return httpx.Response(
            302,
            headers={
                "Location": "https://other.example.test",
            },
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    ) as http:

        client = RecommendationModelClient(
            http,
            MODEL_ENDPOINT,
            MODEL_TOKEN,
        )

        with pytest.raises(ApiError) as error:
            client.respond(payload)

    assert error.value.status == 502
    assert error.value.code == "MODEL_UPSTREAM_ERROR"
    assert calls == [MODEL_ENDPOINT]
