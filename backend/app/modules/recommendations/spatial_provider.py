
from typing import Protocol

from pydantic import ValidationError

from ...api.errors import ApiError

from .spatial_contract import (
    SpatialEvaluationBatch,
    SpatialEvaluationRequest,
)


class SpatialEvaluationProvider(Protocol):
    """실제 공간 평가 구현체의 공통 인터페이스."""

    def evaluate(
        self,
        request: SpatialEvaluationRequest,
    ) -> SpatialEvaluationBatch:
        ...


def validate_spatial_batch(
    request: SpatialEvaluationRequest,
    batch: SpatialEvaluationBatch,
) -> SpatialEvaluationBatch:
    """요청한 지역·시설 및 데이터 판본을 검증한다."""

    if batch.data_version != request.data_version:
        raise ApiError(
            502,
            "SPATIAL_VERSION_MISMATCH",
            "공간 평가 데이터 판본이 일치하지 않습니다.",
        )

    requested_dongs = set(
        request.candidate_dong_ids
    )

    returned_dongs = {
        region.admin_dong_id
        for region in batch.regions
    }

    # 실패한 행정동도 명시적으로 반환해야 한다.
    if requested_dongs != returned_dongs:
        raise ApiError(
            502,
            "INVALID_SPATIAL_RESPONSE",
            "공간 평가 대상 행정동이 일치하지 않습니다.",
        )

    requested_facilities = set(
        request.facility_codes
    )

    for region in batch.regions:
        for point in region.representative_points:
            if (
                set(point.facilities)
                != requested_facilities
            ):
                raise ApiError(
                    502,
                    "INVALID_SPATIAL_RESPONSE",
                    "생활시설 평가 항목이 일치하지 않습니다.",
                )

    return batch


def request_spatial_evaluation(
    provider: SpatialEvaluationProvider | None,
    request: SpatialEvaluationRequest,
) -> SpatialEvaluationBatch:
    """Provider 호출 및 오류 변환."""

    if provider is None:
        raise ApiError(
            503,
            "SPATIAL_PROVIDER_UNAVAILABLE",
            "공간 평가 서비스가 준비되지 않았습니다.",
        )

    try:
        raw = provider.evaluate(
            request
        )

        batch = SpatialEvaluationBatch.model_validate(
            raw
        )

    except ValidationError as exc:
        raise ApiError(
            502,
            "INVALID_SPATIAL_RESPONSE",
            "공간 평가 결과 형식이 올바르지 않습니다.",
        ) from exc

    except TimeoutError as exc:
        raise ApiError(
            504,
            "SPATIAL_TIMEOUT",
            "공간 평가 시간이 초과되었습니다.",
        ) from exc

    except ConnectionError as exc:
        raise ApiError(
            503,
            "SPATIAL_PROVIDER_UNAVAILABLE",
            "공간 평가 서비스에 연결할 수 없습니다.",
        ) from exc

    return validate_spatial_batch(
        request,
        batch,
    )
