
from typing import Protocol

from ...api.errors import ApiError

from .data_contract import (
    HousingCandidateBatch,
    RecommendationDataRequest,
)


class RecommendationDataProvider(Protocol):
    """추천 데이터 조회 구현체의 공통 계약."""

    def load_housing_candidates(
        self,
        request: RecommendationDataRequest,
    ) -> HousingCandidateBatch:
        ...


def validate_housing_batch(
    request: RecommendationDataRequest,
    batch: HousingCandidateBatch,
) -> HousingCandidateBatch:
    """조회 조건과 반환 데이터의 정합성을 검증한다."""

    if batch.data_version != request.data_version:
        raise ApiError(
            502,
            "RECOMMENDATION_DATA_VERSION_MISMATCH",
            "추천 데이터 판본이 일치하지 않습니다.",
        )

    if (
        batch.period_start != request.period_start
        or batch.period_end != request.period_end
    ):
        raise ApiError(
            502,
            "RECOMMENDATION_DATA_PERIOD_MISMATCH",
            "추천 데이터의 조회 기간이 일치하지 않습니다.",
        )

    requested_types = set(
        request.housing.housing_types
    )

    for candidate in batch.candidates:
        sample = candidate.housing_sample

        if sample is None:
            continue

        returned_types = set(
            sample.housing_type_counts
        )

        if returned_types - requested_types:
            raise ApiError(
                502,
                "INVALID_RECOMMENDATION_DATA",
                "요청하지 않은 주택 유형이 포함되었습니다.",
            )

    return batch
