
from typing import Protocol

import httpx

from ..api.errors import ApiError

from ..modules.designs.lifestyle_contract import (
    LifestyleClassificationInput,
    LifestyleClassificationResult,
    LifestyleWeightInput,
    LifestyleWeightResult,
)

from ..modules.designs.lifestyle_evidence import (
    validate_classification_result,
)

from ..modules.designs.schemas import DesignInput

from .model_http import ModelHttpClient
from .model_tool import ToolResult


class ClassificationToolResponse(
    ToolResult[LifestyleClassificationResult]
):
    """R2-T01 모델 응답."""


class WeightToolResponse(
    ToolResult[LifestyleWeightResult]
):
    """R2-T02 모델 응답."""


class LifestyleModelProvider(Protocol):

    def classify(
        self,
        payload: LifestyleClassificationInput,
    ) -> ClassificationToolResponse:
        ...

    def suggest_weights(
        self,
        payload: LifestyleWeightInput,
    ) -> WeightToolResponse:
        ...


def invalid_lifestyle_response() -> ApiError:
    return ApiError(
        502,
        "INVALID_LIFESTYLE_RESPONSE",
        "생활 유형 분석 결과를 확인할 수 없습니다.",
    )


def validate_tool_response[T: DesignInput](
    response: ToolResult[T],
) -> None:
    """모델의 실행 상태 및 결과 정합성을 검증한다."""

    if response.status in {"OK", "PARTIAL"}:

        if (
            response.data is None
            or response.error is not None
        ):
            raise invalid_lifestyle_response()

        return

    if response.status == "NO_DATA":

        if (
            response.data is not None
            or response.error is not None
        ):
            raise invalid_lifestyle_response()

        return

    if response.status == "NEEDS_INPUT":
        return

    if response.status == "REJECTED":
        raise ApiError(
            422,
            "LIFESTYLE_ANALYSIS_REJECTED",
            "현재 조건으로 생활 유형을 분석할 수 없습니다.",
        )

    raise ApiError(
        502,
        "LIFESTYLE_MODEL_ERROR",
        "생활 유형 모델에서 오류가 발생했습니다.",
    )


def validate_weight_suggestion(
    payload: LifestyleWeightInput,
    result: LifestyleWeightResult,
) -> None:
    """활성 시설 카탈로그에 없는 시설을 차단한다."""

    weights = result.facility_weights or {}

    unknown_codes = (
        set(weights)
        - set(payload.active_facility_codes)
    )

    if unknown_codes:
        raise ApiError(
            502,
            "INVALID_WEIGHT_SUGGESTION",
            "지원하지 않는 생활시설 가중치가 반환되었습니다.",
        )


class LifestyleModelClient:
    """생활 유형 및 가중치 모델 서버 Adapter."""

    def __init__(
        self,
        client: httpx.Client,
        classification_endpoint: str,
        weight_endpoint: str,
        service_token: str,
        *,
        timeout_seconds: float = 15.0,
    ) -> None:

        self._classification_http = ModelHttpClient(
            client,
            classification_endpoint,
            service_token,
            timeout_seconds=timeout_seconds,
        )

        self._weight_http = ModelHttpClient(
            client,
            weight_endpoint,
            service_token,
            timeout_seconds=timeout_seconds,
        )

    def classify(
        self,
        payload: LifestyleClassificationInput,
    ) -> ClassificationToolResponse:

        response = self._classification_http.post(
            payload,
            ClassificationToolResponse,
        )

        validate_tool_response(response)

        if response.data is not None:
            response.data = (
                validate_classification_result(
                    payload,
                    response.data,
                )
            )

        return response

    def suggest_weights(
        self,
        payload: LifestyleWeightInput,
    ) -> WeightToolResponse:

        response = self._weight_http.post(
            payload,
            WeightToolResponse,
        )

        validate_tool_response(response)

        if response.data is not None:
            validate_weight_suggestion(
                payload,
                response.data,
            )

        return response
