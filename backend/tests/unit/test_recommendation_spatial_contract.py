
from copy import deepcopy
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from backend.app.api.errors import ApiError

from backend.app.modules.recommendations.spatial_contract import (
    SpatialEvaluationBatch,
    SpatialEvaluationRequest,
)

from backend.app.modules.recommendations.spatial_provider import (
    request_spatial_evaluation,
    validate_spatial_batch,
)


DONG = "1168051000"


@pytest.fixture
def request_data():
    return SpatialEvaluationRequest(
        data_version="test-trade-v1",
        candidate_dong_ids=[DONG],
        destination={
            "longitude": 127.0,
            "latitude": 37.5,
        },
        max_commute_minutes=40,
        facility_codes=["hospital"],
    )


@pytest.fixture
def batch_payload():
    """운영 데이터와 무관한 합성 공간 평가 표본."""

    return {
        "data_version": "test-trade-v1",
        "representative_source": {
            "data_version": "test-building-v1",
            "method_version": "test-point-v1",
        },
        "commute_source": {
            "data_version": "test-transport-v1",
            "method_version": "test-route-v1",
        },
        "facility_source": {
            "data_version": "test-facility-v1",
            "method_version": "test-walk-v1",
        },
        "regions": [
            {
                "admin_dong_id": DONG,
                "data_status": "AVAILABLE",
                "representative_points": [
                    {
                        "point_no": 1,
                        "coordinate": {
                            "longitude": 127.01,
                            "latitude": 37.51,
                        },
                        "trade_count": 30,
                        "data_status": "AVAILABLE",
                        "commute": {
                            "data_status": "AVAILABLE",
                            "minutes": 35.0,
                            "access_mode": "WALK",
                            "station_name": "테스트역",
                        },
                        "facilities": {
                            "hospital": {
                                "data_status": "AVAILABLE",
                                "walking_distance_m": 500.0,
                                "coverage_verified": True,
                            },
                        },
                    },
                ],
            },
        ],
    }


def point(payload):
    return payload["regions"][0][
        "representative_points"
    ][0]


def test_valid_spatial_batch(
    request_data,
    batch_payload,
):
    batch = SpatialEvaluationBatch.model_validate(
        batch_payload
    )

    assert validate_spatial_batch(
        request_data,
        batch,
    ) == batch


@pytest.mark.parametrize(
    "changes",
    [
        {"candidate_dong_ids": [DONG, DONG]},
        {"candidate_dong_ids": ["2611051000"]},
        {"facility_codes": ["hospital", "hospital"]},
        {"facility_codes": ["unknown"]},
        {"max_commute_minutes": 0},
        {
            "destination": {
                "longitude": 200.0,
                "latitude": 37.5,
            },
        },
    ],
)
def test_invalid_request(
    request_data,
    changes,
):
    payload = request_data.model_dump()
    payload.update(changes)

    with pytest.raises(ValidationError):
        SpatialEvaluationRequest.model_validate(
            payload
        )


@pytest.mark.parametrize(
    ("status", "minutes"),
    [
        ("AVAILABLE", None),
        ("ROUTE_UNAVAILABLE", 0.0),
        ("MISSING_DATA", 30.0),
        ("AVAILABLE", -1.0),
        ("AVAILABLE", float("nan")),
    ],
)
def test_invalid_commute_measurement(
    batch_payload,
    status,
    minutes,
):
    point(batch_payload)["commute"].update({
        "data_status": status,
        "minutes": minutes,
    })

    with pytest.raises(ValidationError):
        SpatialEvaluationBatch.model_validate(
            batch_payload
        )


def test_unknown_commute_has_no_duration(
    batch_payload,
):
    point(batch_payload)["commute"].update({
        "data_status": "ROUTE_UNAVAILABLE",
        "minutes": None,
        "access_mode": "UNKNOWN",
    })

    batch = SpatialEvaluationBatch.model_validate(
        batch_payload
    )

    observation = (
        batch.regions[0]
        .representative_points[0]
        .commute
    )

    assert observation.minutes is None


def test_verified_facility_absence(
    batch_payload,
):
    point(batch_payload)["facilities"]["hospital"] = {
        "data_status": "NO_FACILITY",
        "walking_distance_m": None,
        "coverage_verified": True,
        "search_limit_m": 1000.0,
    }

    batch = SpatialEvaluationBatch.model_validate(
        batch_payload
    )

    facility = (
        batch.regions[0]
        .representative_points[0]
        .facilities["hospital"]
    )

    assert facility.data_status == "NO_FACILITY"
    assert facility.walking_distance_m is None


@pytest.mark.parametrize(
    "facility",
    [
        {
            "data_status": "NO_FACILITY",
            "walking_distance_m": None,
            "coverage_verified": False,
            "search_limit_m": 1000.0,
        },
        {
            "data_status": "NO_FACILITY",
            "walking_distance_m": None,
            "coverage_verified": True,
        },
        {
            "data_status": "AVAILABLE",
            "walking_distance_m": 500.0,
            "coverage_verified": False,
        },
        {
            "data_status": "MISSING_DATA",
            "walking_distance_m": 0.0,
            "coverage_verified": False,
        },
    ],
)
def test_invalid_facility_measurement(
    batch_payload,
    facility,
):
    point(batch_payload)["facilities"]["hospital"] = (
        facility
    )

    with pytest.raises(ValidationError):
        SpatialEvaluationBatch.model_validate(
            batch_payload
        )


def test_missing_facility_is_not_zero(
    batch_payload,
):
    point(batch_payload)["facilities"]["hospital"] = {
        "data_status": "MISSING_DATA",
        "walking_distance_m": None,
        "coverage_verified": False,
    }

    batch = SpatialEvaluationBatch.model_validate(
        batch_payload
    )

    facility = (
        batch.regions[0]
        .representative_points[0]
        .facilities["hospital"]
    )

    assert facility.walking_distance_m is None


@pytest.mark.parametrize(
    "source",
    [
        "representative_source",
        "commute_source",
        "facility_source",
    ],
)
def test_measurement_requires_source_version(
    batch_payload,
    source,
):
    batch_payload[source] = None

    with pytest.raises(ValidationError):
        SpatialEvaluationBatch.model_validate(
            batch_payload
        )


def test_duplicate_representative_point(
    batch_payload,
):
    points = batch_payload["regions"][0][
        "representative_points"
    ]

    points.append(
        deepcopy(points[0])
    )

    with pytest.raises(ValidationError):
        SpatialEvaluationBatch.model_validate(
            batch_payload
        )


def test_duplicate_region(
    batch_payload,
):
    batch_payload["regions"].append(
        deepcopy(batch_payload["regions"][0])
    )

    with pytest.raises(ValidationError):
        SpatialEvaluationBatch.model_validate(
            batch_payload
        )


def test_missing_representative_points(
    request_data,
    batch_payload,
):
    batch_payload["regions"][0].update({
        "data_status": "MISSING_DATA",
        "representative_points": [],
    })

    batch = SpatialEvaluationBatch.model_validate(
        batch_payload
    )

    assert validate_spatial_batch(
        request_data,
        batch,
    ) == batch


def test_available_region_requires_points(
    batch_payload,
):
    batch_payload["regions"][0][
        "representative_points"
    ] = []

    with pytest.raises(ValidationError):
        SpatialEvaluationBatch.model_validate(
            batch_payload
        )


def test_data_version_mismatch(
    request_data,
    batch_payload,
):
    batch_payload["data_version"] = "test-trade-v2"

    batch = SpatialEvaluationBatch.model_validate(
        batch_payload
    )

    with pytest.raises(ApiError) as exc:
        validate_spatial_batch(
            request_data,
            batch,
        )

    assert exc.value.code == (
        "SPATIAL_VERSION_MISMATCH"
    )


def test_missing_requested_region(
    request_data,
    batch_payload,
):
    batch_payload["regions"] = []

    batch = SpatialEvaluationBatch.model_validate(
        batch_payload
    )

    with pytest.raises(ApiError) as exc:
        validate_spatial_batch(
            request_data,
            batch,
        )

    assert exc.value.code == (
        "INVALID_SPATIAL_RESPONSE"
    )


def test_missing_requested_facility(
    request_data,
    batch_payload,
):
    point(batch_payload)["facilities"] = {}

    batch = SpatialEvaluationBatch.model_validate(
        batch_payload
    )

    with pytest.raises(ApiError) as exc:
        validate_spatial_batch(
            request_data,
            batch,
        )

    assert exc.value.code == (
        "INVALID_SPATIAL_RESPONSE"
    )


def test_provider_success(
    request_data,
    batch_payload,
):
    provider = Mock()

    provider.evaluate.return_value = batch_payload

    result = request_spatial_evaluation(
        provider,
        request_data,
    )

    assert result.data_version == (
        request_data.data_version
    )

    provider.evaluate.assert_called_once_with(
        request_data
    )


def test_unconfigured_provider(
    request_data,
):
    with pytest.raises(ApiError) as exc:
        request_spatial_evaluation(
            None,
            request_data,
        )

    assert exc.value.status == 503


@pytest.mark.parametrize(
    ("error", "expected_status", "expected_code"),
    [
        (
            TimeoutError(),
            504,
            "SPATIAL_TIMEOUT",
        ),
        (
            ConnectionError(),
            503,
            "SPATIAL_PROVIDER_UNAVAILABLE",
        ),
    ],
)
def test_provider_error_handling(
    request_data,
    error,
    expected_status,
    expected_code,
):
    provider = Mock()
    provider.evaluate.side_effect = error

    with pytest.raises(ApiError) as exc:
        request_spatial_evaluation(
            provider,
            request_data,
        )

    assert exc.value.status == expected_status
    assert exc.value.code == expected_code


def test_invalid_provider_response(
    request_data,
):
    provider = Mock()
    provider.evaluate.return_value = {}

    with pytest.raises(ApiError) as exc:
        request_spatial_evaluation(
            provider,
            request_data,
        )

    assert exc.value.status == 502

    assert exc.value.code == (
        "INVALID_SPATIAL_RESPONSE"
    )
