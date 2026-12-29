from typing import Protocol

import httpx

from ..api.errors import ApiError
from ..modules.recommendations.model_contract import (
    EvaluationMode, RecommendationEvaluationRequest,
    RecommendationEvaluationData,
)
from ..modules.recommendations.scoring import validate_commute_limit
from ..modules.recommendations.spatial_provider import validate_spatial_batch
from .model_http import ModelHttpClient
from .model_tool import ToolResult


class RecommendationEvaluationResponse(ToolResult[RecommendationEvaluationData]):
    """M-007 공통 모델 응답."""


class RecommendationEvaluationProvider(Protocol):
    def evaluate(
        self, payload: RecommendationEvaluationRequest
    ) -> RecommendationEvaluationResponse:
        ...


def invalid_response() -> ApiError:
    return ApiError(
        502,
        "INVALID_RECOMMENDATION_RESPONSE",
        "추천 모델의 평가 결과를 확인할 수 없습니다.",
    )


def validate_evaluation_result(
    payload: RecommendationEvaluationRequest,
    result: RecommendationEvaluationData,
) -> None:
    if result.evaluation_id != payload.evaluation_id:
        raise invalid_response()

    if result.mode != payload.mode:
        raise invalid_response()

    if result.components.formula_version != payload.formula_version:
        raise invalid_response()

    validate_spatial_batch(payload.spatial, result.spatial)

    components = {row.admin_dong_id: row for row in result.components.regions}

    for region in result.spatial.regions:
        component = components[region.admin_dong_id]

        try:
            validate_commute_limit(component, payload.spatial.max_commute_minutes)
        except ValueError:
            raise invalid_response() from None

        points = region.representative_points

        # 대표점 또는 통근 측정 근거가 없다면 통근시간을 확정하지 않는다.
        if not any(point.commute.minutes is not None for point in points):
            if component.commute_status != "UNKNOWN":
                raise invalid_response()

        # 활성 시설 전체에 최소한의 평가 근거가 있어야 점수를 허용한다.
        if component.facility_score is not None:
            for code in payload.spatial.facility_codes:
                has_evidence = any(
                    point.facilities[code].data_status
                    in {"AVAILABLE", "ESTIMATED", "NO_FACILITY"}
                    for point in points
                )
                if not has_evidence:
                    raise invalid_response()


def validate_evaluation_response(
    payload: RecommendationEvaluationRequest,
    response: RecommendationEvaluationResponse,
) -> RecommendationEvaluationResponse:
    if response.status in {"OK", "PARTIAL"}:
        if response.data is None or response.error is not None:
            raise invalid_response()

        validate_evaluation_result(payload, response.data)
        return response

    if response.data is not None:
        raise invalid_response()

    if response.status == "NO_DATA":
        if response.error is not None:
            raise invalid_response()
        raise ApiError(
            503, "RECOMMENDATION_DATA_UNAVAILABLE",
            "추천에 필요한 평가 데이터가 준비되지 않았습니다.",
        )

    if response.status in {"NEEDS_INPUT", "REJECTED"}:
        raise ApiError(
            422, "RECOMMENDATION_EVALUATION_REJECTED",
            "추천에 필요한 입력 조건을 확인해 주세요.",
        )

    if response.status == "ERROR" and response.error is None:
        raise invalid_response()

    raise ApiError(
        502, "RECOMMENDATION_MODEL_ERROR",
        "추천 모델에서 평가 오류가 발생했습니다.",
    )


class RecommendationEvaluationClient:
    """주거지역 추천 연산 전용 모델 서버 Adapter."""

    def __init__(
        self,
        client: httpx.Client,
        endpoint: str,
        service_token: str,
        *,
        mode: EvaluationMode,
        timeout_seconds: float = 15.0,
    ) -> None:
        if mode not in {"MOCK", "LIVE"}:
            raise ValueError("Invalid evaluation mode")

        self._mode = mode
        self._http = ModelHttpClient(
            client, endpoint, service_token,
            timeout_seconds=timeout_seconds,
        )

    def evaluate(
        self, payload: RecommendationEvaluationRequest
    ) -> RecommendationEvaluationResponse:
        if payload.mode != self._mode:
            raise ApiError(
                503, "RECOMMENDATION_MODE_MISMATCH",
                "추천 모델의 실행 모드가 일치하지 않습니다.",
            )

        response = self._http.post(payload, RecommendationEvaluationResponse)
        return validate_evaluation_response(payload, response)