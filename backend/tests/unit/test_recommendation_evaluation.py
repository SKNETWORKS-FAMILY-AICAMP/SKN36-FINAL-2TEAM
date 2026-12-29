import json
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from backend.app.api.errors import ApiError
from backend.app.integrations.recommendation_evaluation import (
    RecommendationEvaluationClient,
)
from backend.app.modules.recommendations.model_contract import (
    RecommendationEvaluationRequest,
)

DONG = "1168051000"
VERSION = "test-data-v1"
FORMULA = "test-formula-v1"
ENDPOINT = "https://model.example.test/internal/v1/recommendations/evaluate"
TOKEN = "test-service-token"


@pytest.fixture
def payload():
    return RecommendationEvaluationRequest(
        evaluation_id=uuid4(),
        mode="MOCK",
        formula_version=FORMULA,
        housing={
            "housing": {
                "max_deposit": 10_000_000,
                "housing_types": ["OFFICETEL"],
                "rent_limit_won": 700_000,
            },
            "data_version": VERSION,
            "period_start": "2025-12-01",
            "period_end": "2026-11-30",
        },
        spatial={
            "data_version": VERSION,
            "candidate_dong_ids": [DONG],
            "destination": {"longitude": 127.0, "latitude": 37.5},
            "max_commute_minutes": 40,
            "facility_codes": ["hospital"],
        },
        weights={
            "housing_cost_weight": 0.45,
            "commute_weight": 0.35,
            "facility_weight": 0.20,
            "facility_weights": {"hospital": 1.0},
        },
    )


@pytest.fixture
def response_data(payload):
    """실제 모델 결과와 무관한 합성 HTTP 응답."""
    source = {
        "data_version": "test-source-v1",
        "method_version": "test-method-v1",
    }
    return {
        "status": "OK",
        "data": {
            "evaluation_id": str(payload.evaluation_id),
            "mode": "MOCK",
            "spatial": {
                "data_version": VERSION,
                "representative_source": source.copy(),
                "commute_source": source.copy(),
                "facility_source": source.copy(),
                "regions": [{
                    "admin_dong_id": DONG,
                    "data_status": "AVAILABLE",
                    "representative_points": [{
                        "point_no": 1,
                        "coordinate": {"longitude": 127.01, "latitude": 37.51},
                        "trade_count": 30,
                        "data_status": "AVAILABLE",
                        "commute": {
                            "data_status": "AVAILABLE",
                            "minutes": 40.0,
                            "access_mode": "WALK",
                        },
                        "facilities": {
                            "hospital": {
                                "data_status": "AVAILABLE",
                                "walking_distance_m": 500.0,
                                "coverage_verified": True,
                            },
                        },
                    }],
                }],
            },
            "components": {
                "data_version": VERSION,
                "formula_version": FORMULA,
                "regions": [{
                    "admin_dong_id": DONG,
                    "commute_status": "WITHIN",
                    "average_commute_minutes": 40.0,
                    "commute_score": 50.0,
                    "facility_score": 80.0,
                }],
            },
        },
        "warnings": [],
        "error": None,
    }


def evaluate(payload, response_data, *, status=200, mode="MOCK"):
    def handler(request):
        assert request.method == "POST"
        assert str(request.url) == ENDPOINT
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert json.loads(request.content) == payload.model_dump(mode="json")
        return httpx.Response(status, json=response_data)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = RecommendationEvaluationClient(
            client, ENDPOINT, TOKEN, mode=mode,
        )
        return adapter.evaluate(payload)


def test_evaluation_success(payload, response_data):
    result = evaluate(payload, response_data)
    assert result.status == "OK"
    assert result.data.evaluation_id == payload.evaluation_id
    assert result.data.components.regions[0].commute_score == 50.0


def test_partial_response(payload, response_data):
    response_data["status"] = "PARTIAL"
    assert evaluate(payload, response_data).status == "PARTIAL"


@pytest.mark.parametrize(
    "field,value",
    [
        ("evaluation_id", str(uuid4())),
        ("mode", "LIVE"),
    ],
)
def test_response_identity_mismatch(payload, response_data, field, value):
    response_data["data"][field] = value
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.code == "INVALID_RECOMMENDATION_RESPONSE"


def test_formula_version_mismatch(payload, response_data):
    response_data["data"]["components"]["formula_version"] = "wrong-version"
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.status == 502


def test_data_version_mismatch(payload, response_data):
    response_data["data"]["spatial"]["data_version"] = "wrong-version"
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.status == 502


def test_commute_limit_mismatch(payload, response_data):
    component = response_data["data"]["components"]["regions"][0]
    component["average_commute_minutes"] = 41.0
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.code == "INVALID_RECOMMENDATION_RESPONSE"


def test_missing_regions(payload, response_data):
    response_data["data"]["spatial"]["regions"] = []
    response_data["data"]["components"]["regions"] = []
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.status == 502


def test_duplicate_region(payload, response_data):
    regions = response_data["data"]["spatial"]["regions"]
    regions.append(deepcopy(regions[0]))
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.code == "INVALID_MODEL_RESPONSE"


def test_commute_score_without_measurement(payload, response_data):
    point = response_data["data"]["spatial"]["regions"][0]["representative_points"][0]
    point["commute"].update({
        "data_status": "MISSING_DATA",
        "minutes": None,
        "access_mode": "UNKNOWN",
    })
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.code == "INVALID_RECOMMENDATION_RESPONSE"


def test_facility_score_without_evidence(payload, response_data):
    point = response_data["data"]["spatial"]["regions"][0]["representative_points"][0]
    point["facilities"]["hospital"] = {
        "data_status": "MISSING_DATA",
        "walking_distance_m": None,
        "coverage_verified": False,
    }
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.code == "INVALID_RECOMMENDATION_RESPONSE"


def test_no_data_response(payload, response_data):
    response_data.update(status="NO_DATA", data=None)
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.status == 503
    assert exc.value.code == "RECOMMENDATION_DATA_UNAVAILABLE"


def test_success_without_data(payload, response_data):
    response_data["data"] = None
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.status == 502


def test_model_error(payload, response_data):
    response_data.update(
        status="ERROR",
        data=None,
        error={
            "code": "TEST_ERROR",
            "message": "Test model failure",
            "retryable": True,
        },
    )
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data)
    assert exc.value.code == "RECOMMENDATION_MODEL_ERROR"


@pytest.mark.parametrize("status,expected", [(503, 503), (429, 503), (500, 502)])
def test_http_error(payload, response_data, status, expected):
    with pytest.raises(ApiError) as exc:
        evaluate(payload, response_data, status=status)
    assert exc.value.status == expected


def test_timeout(payload):
    def handler(request):
        raise httpx.ReadTimeout("test timeout", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = RecommendationEvaluationClient(
            client, ENDPOINT, TOKEN, mode="MOCK",
        )
        with pytest.raises(ApiError) as exc:
            adapter.evaluate(payload)

    assert exc.value.status == 504
    assert exc.value.code == "MODEL_TIMEOUT"


def test_live_mode_cannot_use_mock_request(payload):
    def handler(request):
        pytest.fail("HTTP request must not be sent")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        adapter = RecommendationEvaluationClient(
            client, ENDPOINT, TOKEN, mode="LIVE",
        )
        with pytest.raises(ApiError) as exc:
            adapter.evaluate(payload)

    assert exc.value.code == "RECOMMENDATION_MODE_MISMATCH"


def test_active_facility_mismatch(payload):
    raw = payload.model_dump()
    raw["spatial"]["facility_codes"] = ["pharmacy"]

    with pytest.raises(ValidationError):
        RecommendationEvaluationRequest.model_validate(raw)


def test_request_version_mismatch(payload):
    raw = payload.model_dump()
    raw["housing"]["data_version"] = "wrong-version"

    with pytest.raises(ValidationError):
        RecommendationEvaluationRequest.model_validate(raw)