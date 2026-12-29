
from datetime import date

import pytest
from pydantic import ValidationError

from backend.app.api.errors import ApiError

from backend.app.modules.recommendations.data_contract import (
    HousingCandidate,
    HousingCandidateBatch,
    HousingSample,
    RecommendationDataRequest,
)

from backend.app.modules.recommendations.data_provider import (
    validate_housing_batch,
)


@pytest.fixture
def request_payload():
    """실제 운영 데이터와 무관한 테스트 조건."""

    return {
        "housing": {
            "min_deposit": 0,
            "max_deposit": 10_000_000,
            "housing_types": ["OFFICETEL"],
            "min_area_m2": 15.0,
            "max_area_m2": 30.0,
            "rent_limit_won": 700_000,
        },
        "data_version": "test-data-v1",
        "period_start": date(2025, 12, 1),
        "period_end": date(2026, 11, 30),
    }


@pytest.fixture
def sample_payload():
    return {
        "sample_scope": "DONG",
        "sample_count": 40,
        "matching_count": 30,
        "dong_sample_count": 40,
        "dong_matching_count": 30,
        "housing_type_counts": {
            "OFFICETEL": 40,
        },
    }


def test_valid_data_request(request_payload):
    request = RecommendationDataRequest.model_validate(
        request_payload
    )

    assert request.housing.rent_limit_won == 700_000
    assert request.data_version == "test-data-v1"


@pytest.mark.parametrize(
    "changes",
    [
        {
            "period_start": date(2027, 1, 1),
        },
        {
            "data_version": "",
        },
    ],
)
def test_invalid_request_metadata(
    request_payload,
    changes,
):
    request_payload.update(changes)

    with pytest.raises(ValidationError):
        RecommendationDataRequest.model_validate(
            request_payload
        )


@pytest.mark.parametrize(
    "changes",
    [
        {"max_deposit": -1},
        {"min_deposit": 20_000_000},
        {"min_area_m2": 40.0},
        {"max_area_m2": 0.0},
        {"rent_limit_won": None},
    ],
)
def test_invalid_housing_conditions(
    request_payload,
    changes,
):
    request_payload["housing"].update(changes)

    with pytest.raises(ValidationError):
        RecommendationDataRequest.model_validate(
            request_payload
        )


def test_valid_housing_sample(sample_payload):
    sample = HousingSample.model_validate(
        sample_payload
    )

    assert sample.sample_count == 40
    assert sample.matching_count == 30


@pytest.mark.parametrize(
    "changes",
    [
        {"matching_count": 41},
        {"dong_sample_count": 41},
        {"dong_matching_count": 41},
        {"dong_matching_count": 31},
        {"housing_type_counts": {"OFFICETEL": 39}},
        {"sample_count": -1},
        {"dong_matching_count": 29},
    ],
)
def test_invalid_housing_sample(
    sample_payload,
    changes,
):
    sample_payload.update(changes)

    with pytest.raises(ValidationError):
        HousingSample.model_validate(
            sample_payload
        )


def test_valid_expanded_sample(sample_payload):
    sample_payload.update({
        "sample_scope": "R500",
        "dong_sample_count": 20,
        "dong_matching_count": 15,
    })

    sample = HousingSample.model_validate(
        sample_payload
    )

    assert sample.sample_count == 40
    assert sample.dong_sample_count == 20


def test_expanded_sample_must_include_local_unmatched(
    sample_payload,
):
    sample_payload.update({
        "sample_scope": "R500",
        "sample_count": 40,
        "matching_count": 35,
        "dong_sample_count": 30,
        "dong_matching_count": 20,
    })

    with pytest.raises(ValidationError):
        HousingSample.model_validate(
            sample_payload
        )


def test_verified_zero_and_missing_are_different():
    zero_sample = HousingSample(
        sample_scope="DONG",
        sample_count=0,
        matching_count=0,
        dong_sample_count=0,
        dong_matching_count=0,
        housing_type_counts={},
    )

    available = HousingCandidate(
        admin_dong_id="1168051000",
        dong_name="테스트 행정동",
        data_status="AVAILABLE",
        housing_sample=zero_sample,
    )

    missing = HousingCandidate(
        admin_dong_id="1168051000",
        dong_name="테스트 행정동",
        data_status="MISSING_DATA",
        housing_sample=None,
    )

    assert available.housing_sample.sample_count == 0
    assert missing.housing_sample is None


@pytest.mark.parametrize(
    "status",
    [
        "AVAILABLE",
        "INSUFFICIENT_SAMPLE",
    ],
)
def test_available_status_requires_sample(status):
    with pytest.raises(ValidationError):
        HousingCandidate(
            admin_dong_id="1168051000",
            dong_name="테스트 행정동",
            data_status=status,
            housing_sample=None,
        )


@pytest.mark.parametrize(
    "status",
    [
        "MISSING_DATA",
        "NOT_VERIFIED",
    ],
)
def test_unverified_status_rejects_ranking_sample(
    sample_payload,
    status,
):
    with pytest.raises(ValidationError):
        HousingCandidate(
            admin_dong_id="1168051000",
            dong_name="테스트 행정동",
            data_status=status,
            housing_sample=sample_payload,
        )


def test_rejects_non_seoul_region(sample_payload):
    with pytest.raises(ValidationError):
        HousingCandidate(
            admin_dong_id="2611051000",
            dong_name="테스트 행정동",
            data_status="AVAILABLE",
            housing_sample=sample_payload,
        )


@pytest.fixture
def batch_payload(sample_payload):
    return {
        "data_version": "test-data-v1",
        "period_start": date(2025, 12, 1),
        "period_end": date(2026, 11, 30),
        "candidates": [
            {
                "admin_dong_id": "1168051000",
                "dong_name": "테스트 행정동",
                "data_status": "AVAILABLE",
                "housing_sample": sample_payload,
            },
        ],
    }


def test_duplicate_dong_rejected(batch_payload):
    batch_payload["candidates"].append(
        batch_payload["candidates"][0]
    )

    with pytest.raises(ValidationError):
        HousingCandidateBatch.model_validate(
            batch_payload
        )


def test_valid_provider_batch(
    request_payload,
    batch_payload,
):
    request = RecommendationDataRequest.model_validate(
        request_payload
    )

    batch = HousingCandidateBatch.model_validate(
        batch_payload
    )

    assert validate_housing_batch(
        request,
        batch,
    ) == batch


def test_provider_version_mismatch(
    request_payload,
    batch_payload,
):
    request = RecommendationDataRequest.model_validate(
        request_payload
    )

    batch_payload["data_version"] = "test-data-v2"

    batch = HousingCandidateBatch.model_validate(
        batch_payload
    )

    with pytest.raises(ApiError) as exc:
        validate_housing_batch(request, batch)

    assert exc.value.code == (
        "RECOMMENDATION_DATA_VERSION_MISMATCH"
    )


def test_provider_period_mismatch(
    request_payload,
    batch_payload,
):
    request = RecommendationDataRequest.model_validate(
        request_payload
    )

    batch_payload["period_end"] = date(
        2026, 11, 29
    )

    batch = HousingCandidateBatch.model_validate(
        batch_payload
    )

    with pytest.raises(ApiError) as exc:
        validate_housing_batch(request, batch)

    assert exc.value.code == (
        "RECOMMENDATION_DATA_PERIOD_MISMATCH"
    )


def test_provider_unrequested_housing_type(
    request_payload,
    batch_payload,
):
    request = RecommendationDataRequest.model_validate(
        request_payload
    )

    sample = batch_payload["candidates"][0][
        "housing_sample"
    ]

    sample["housing_type_counts"] = {
        "APARTMENT": 40,
    }

    batch = HousingCandidateBatch.model_validate(
        batch_payload
    )

    with pytest.raises(ApiError) as exc:
        validate_housing_batch(request, batch)

    assert exc.value.code == (
        "INVALID_RECOMMENDATION_DATA"
    )


def test_empty_candidate_batch(
    request_payload,
    batch_payload,
):
    request = RecommendationDataRequest.model_validate(
        request_payload
    )

    batch_payload["candidates"] = []

    batch = HousingCandidateBatch.model_validate(
        batch_payload
    )

    result = validate_housing_batch(
        request,
        batch,
    )

    assert result.candidates == []
