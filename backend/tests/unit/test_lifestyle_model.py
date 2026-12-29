
import json

import httpx
import pytest

from backend.app.api.errors import ApiError

from backend.app.integrations.lifestyle_model import (
    LifestyleModelClient,
)

from backend.app.modules.designs.lifestyle_contract import (
    LifestyleMessage,
    LifestyleWeightInput,
)

from backend.app.modules.designs.lifestyle_evidence import (
    build_classification_input,
)


CLASSIFICATION_URL = (
    "https://model.example.test/lifestyle/classify"
)

WEIGHT_URL = (
    "https://model.example.test/lifestyle/weights"
)

TOKEN = "test-service-token"


@pytest.fixture
def messages():
    return [
        LifestyleMessage(
            id="m1",
            role="user",
            text="퇴근 후 운동을 자주 합니다.",
        ),
        LifestyleMessage(
            id="m2",
            role="user",
            text="집에서 고양이를 키웁니다.",
        ),
    ]


@pytest.fixture
def classification_payload(messages):
    return build_classification_input(
        messages,
        "commute",
    )


@pytest.fixture
def classification_response():
    return {
        "status": "OK",
        "data": {
            "candidates": [
                {
                    "type": "health",
                    "evidence_message_ids": ["m1"],
                    "rationale": "운동 선호",
                },
                {
                    "type": "pet",
                    "evidence_message_ids": ["m2"],
                    "rationale": "반려동물 시설 선호",
                },
            ],
            "missing_categories": ["food"],
            "followup_question": (
                "외식을 자주 하시나요?"
            ),
        },
        "warnings": [],
        "error": None,
    }


@pytest.fixture
def weight_payload(messages):
    return LifestyleWeightInput(
        messages=messages,
        lifestyle_type="health",
        priority="commute",
        facility_catalog_version="test-catalog-v1",
        active_facility_codes=[
            "fitness",
            "animal_hospital",
            "hospital",
            "pharmacy",
            "mart",
        ],
    )


@pytest.fixture
def weight_response():
    return {
        "status": "OK",
        "data": {
            "upper": {
                "housing_cost": 0.25,
                "commute": 0.55,
                "facility": 0.20,
            },
            "facility_weights": {
                "fitness": 0.4,
                "animal_hospital": 0.3,
                "hospital": 0.1,
                "pharmacy": 0.1,
                "mart": 0.1,
            },
            "rationale": (
                "운동 및 반려동물 관련 시설 선호 반영"
            ),
            "requires_confirmation": True,
            "weight_rule_version": "test-v1",
        },
        "warnings": [],
        "error": None,
    }


def call_model(
    method,
    payload,
    response_body,
):
    """HTTP 요청 및 모델 응답 검증."""

    def handler(request):
        expected_url = (
            CLASSIFICATION_URL
            if method == "classify"
            else WEIGHT_URL
        )

        assert str(request.url) == expected_url
        assert request.method == "POST"

        assert request.headers["Authorization"] == (
            f"Bearer {TOKEN}"
        )

        assert json.loads(request.content) == (
            payload.model_dump(mode="json")
        )

        return httpx.Response(
            200,
            json=response_body,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        model = LifestyleModelClient(
            http,
            CLASSIFICATION_URL,
            WEIGHT_URL,
            TOKEN,
        )

        return getattr(model, method)(payload)


def test_classification_model_success(
    classification_payload,
    classification_response,
):
    result = call_model(
        "classify",
        classification_payload,
        classification_response,
    )

    assert result.status == "OK"

    assert [
        candidate.type
        for candidate in result.data.candidates
    ] == ["health", "pet"]


def test_classification_rejects_fabricated_evidence(
    classification_payload,
    classification_response,
):
    classification_response["data"]["candidates"][0][
        "evidence_message_ids"
    ] = ["fabricated-id"]

    with pytest.raises(ApiError) as error:

        call_model(
            "classify",
            classification_payload,
            classification_response,
        )

    assert error.value.status == 502

    assert error.value.code == (
        "INVALID_LIFESTYLE_EVIDENCE"
    )


@pytest.mark.parametrize(
    "status",
    ["OK", "PARTIAL"],
)
def test_success_requires_data(
    classification_payload,
    classification_response,
    status,
):
    classification_response["status"] = status
    classification_response["data"] = None

    with pytest.raises(ApiError) as error:

        call_model(
            "classify",
            classification_payload,
            classification_response,
        )

    assert error.value.code == (
        "INVALID_LIFESTYLE_RESPONSE"
    )


@pytest.mark.parametrize(
    "status",
    ["NO_DATA", "NEEDS_INPUT"],
)
def test_missing_analysis_is_preserved(
    classification_payload,
    classification_response,
    status,
):
    classification_response["status"] = status
    classification_response["data"] = None

    result = call_model(
        "classify",
        classification_payload,
        classification_response,
    )

    assert result.status == status
    assert result.data is None


def test_success_with_error_is_rejected(
    classification_payload,
    classification_response,
):
    classification_response["error"] = {
        "code": "INTERNAL_ERROR",
        "message": "Private error",
        "retryable": False,
    }

    with pytest.raises(ApiError) as error:

        call_model(
            "classify",
            classification_payload,
            classification_response,
        )

    assert error.value.code == (
        "INVALID_LIFESTYLE_RESPONSE"
    )


@pytest.mark.parametrize(
    "status, http_status, code",
    [
        (
            "REJECTED",
            422,
            "LIFESTYLE_ANALYSIS_REJECTED",
        ),
        (
            "ERROR",
            502,
            "LIFESTYLE_MODEL_ERROR",
        ),
    ],
)
def test_model_failure_status(
    classification_payload,
    classification_response,
    status,
    http_status,
    code,
):
    classification_response["status"] = status
    classification_response["data"] = None

    classification_response["error"] = {
        "code": "MODEL_ERROR",
        "message": "Private upstream error",
        "retryable": False,
    }

    with pytest.raises(ApiError) as error:

        call_model(
            "classify",
            classification_payload,
            classification_response,
        )

    assert error.value.status == http_status
    assert error.value.code == code


def test_weight_model_success(
    weight_payload,
    weight_response,
):
    result = call_model(
        "suggest_weights",
        weight_payload,
        weight_response,
    )

    assert result.status == "OK"
    assert result.data.upper.commute == 0.55

    assert result.data.facility_weights[
        "fitness"
    ] == 0.4

    assert result.data.facility_weights[
        "animal_hospital"
    ] == 0.3

    assert result.data.requires_confirmation is True

    assert sum(
        result.data.facility_weights.values()
    ) == pytest.approx(1.0)


@pytest.mark.parametrize(
    "invalid_type",
    [
        "negative_upper",
        "invalid_upper_sum",
        "negative_facility",
        "invalid_facility_sum",
        "missing_facilities",
        "automatic_confirmation",
        "boolean_weight",
        "boolean_confirmation",
        "string_weight",
        "above_one",
    ],
)
def test_invalid_weight_response(
    weight_payload,
    weight_response,
    invalid_type,
):
    data = weight_response["data"]

    if invalid_type == "negative_upper":
        data["upper"]["commute"] = -0.1

    elif invalid_type == "invalid_upper_sum":
        data["upper"]["commute"] = 0.2

    elif invalid_type == "negative_facility":
        data["facility_weights"]["fitness"] = -0.4

    elif invalid_type == "invalid_facility_sum":
        data["facility_weights"]["fitness"] = 0.1

    elif invalid_type == "missing_facilities":
        data["facility_weights"] = None

    elif invalid_type == "automatic_confirmation":
        data["requires_confirmation"] = False

    elif invalid_type == "boolean_weight":
        data["facility_weights"]["fitness"] = True

    elif invalid_type == "boolean_confirmation":
        data["requires_confirmation"] = 1

    elif invalid_type == "string_weight":
        data["facility_weights"]["fitness"] = "0.4"

    else:
        data["facility_weights"]["fitness"] = 1.5

    with pytest.raises(ApiError) as error:

        call_model(
            "suggest_weights",
            weight_payload,
            weight_response,
        )

    assert error.value.status == 502

    assert error.value.code == (
        "INVALID_MODEL_RESPONSE"
    )


def test_unknown_facility_code_is_rejected(
    weight_payload,
    weight_response,
):
    weights = weight_response["data"][
        "facility_weights"
    ]

    weights["unknown_facility"] = weights.pop(
        "fitness"
    )

    with pytest.raises(ApiError) as error:

        call_model(
            "suggest_weights",
            weight_payload,
            weight_response,
        )

    assert error.value.code == (
        "INVALID_WEIGHT_SUGGESTION"
    )


def test_disabled_facilities_accept_null(
    weight_payload,
    weight_response,
):
    data = weight_response["data"]

    data["upper"] = {
        "housing_cost": 0.4,
        "commute": 0.6,
        "facility": 0,
    }

    data["facility_weights"] = None

    result = call_model(
        "suggest_weights",
        weight_payload,
        weight_response,
    )

    assert result.data.upper.facility == 0
    assert result.data.facility_weights is None


def test_disabled_facilities_reject_weights(
    weight_payload,
    weight_response,
):
    weight_response["data"]["upper"] = {
        "housing_cost": 0.4,
        "commute": 0.6,
        "facility": 0,
    }

    with pytest.raises(ApiError) as error:

        call_model(
            "suggest_weights",
            weight_payload,
            weight_response,
        )

    assert error.value.code == (
        "INVALID_MODEL_RESPONSE"
    )


def test_lifestyle_model_timeout(
    classification_payload,
):
    def handler(request):
        raise httpx.ReadTimeout(
            "Model timeout",
            request=request,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        model = LifestyleModelClient(
            http,
            CLASSIFICATION_URL,
            WEIGHT_URL,
            TOKEN,
        )

        with pytest.raises(ApiError) as error:
            model.classify(
                classification_payload
            )

    assert error.value.status == 504
    assert error.value.code == "MODEL_TIMEOUT"


def test_unconfigured_lifestyle_model(
    classification_payload,
):
    with httpx.Client() as http:

        model = LifestyleModelClient(
            http,
            "",
            "",
            "",
        )

        with pytest.raises(ApiError) as error:
            model.classify(
                classification_payload
            )

    assert error.value.status == 503

    assert error.value.code == (
        "MODEL_PROVIDER_UNAVAILABLE"
    )
