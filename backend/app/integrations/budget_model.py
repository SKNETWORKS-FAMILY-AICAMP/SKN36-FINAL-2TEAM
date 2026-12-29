
from typing import Literal

import httpx

from ..api.errors import ApiError

from ..modules.designs.budget_limit_schemas import (
    BudgetLimitInput,
    BudgetLimitResult,
)

from ..modules.designs.schemas import DesignInput

from .model_http import ModelHttpClient


ToolStatus = Literal[
    "OK",
    "PARTIAL",
    "NO_DATA",
    "NEEDS_INPUT",
    "REJECTED",
    "ERROR",
]


class ToolWarning(DesignInput):
    code: str
    message: str


class ToolError(DesignInput):
    code: str
    message: str
    retryable: bool


class BudgetToolResponse(DesignInput):
    """R1-T01 내부 ToolResult 응답 계약."""

    status: ToolStatus
    data: BudgetLimitResult | None
    warnings: list[ToolWarning]
    error: ToolError | None


def invalid_budget_response() -> ApiError:
    return ApiError(
        502,
        "INVALID_BUDGET_RESPONSE",
        "예산 계산 결과를 확인할 수 없습니다.",
    )


def validate_budget_result(
    payload: BudgetLimitInput,
    result: BudgetLimitResult,
) -> None:
    """미입력값이 임의의 계산 결과로 바뀌지 않도록 검증한다."""

    if not result.formula_version.strip():
        raise invalid_budget_response()

    # 생활비 또는 저축액 미확인 시 월세 상한 확정 금지
    if (
        payload.monthly_expenses_won is None
        or payload.monthly_savings_won is None
    ):
        if result.calculated_rent_limit_won is not None:
            raise invalid_budget_response()

    # 보증금 산출에 필요한 값이 없으면 null 유지
    if any(
        value is None
        for value in (
            payload.assets_won,
            payload.initial_cost_won,
            payload.emergency_reserve_won,
        )
    ):
        if result.calculated_deposit_limit_won is not None:
            raise invalid_budget_response()

    # 확정된 생활비를 모델이 임의로 변경하지 못하게 한다.
    if payload.monthly_expenses_won is not None:
        if (
            result.effective_monthly_living_expenses_won
            != payload.monthly_expenses_won
        ):
            raise invalid_budget_response()


def unwrap_budget_result(
    payload: BudgetLimitInput,
    response: BudgetToolResponse,
) -> BudgetLimitResult:
    """모델 내부 상태를 백엔드 계산 결과로 변환한다."""

    if response.status in {"OK", "PARTIAL"}:

        if (
            response.error is not None
            or response.data is None
        ):
            raise invalid_budget_response()

        validate_budget_result(
            payload,
            response.data,
        )

        return response.data

    if response.status == "NEEDS_INPUT":
        raise ApiError(
            422,
            "BUDGET_INPUT_REQUIRED",
            "예산 계산에 필요한 정보를 확인해 주세요.",
        )

    if response.status == "REJECTED":
        raise ApiError(
            422,
            "BUDGET_CALCULATION_REJECTED",
            "현재 입력 조건으로 예산을 계산할 수 없습니다.",
        )

    if response.status == "NO_DATA":
        raise ApiError(
            503,
            "BUDGET_DATA_UNAVAILABLE",
            "예산 계산에 필요한 결과가 준비되지 않았습니다.",
        )

    raise ApiError(
        502,
        "BUDGET_MODEL_ERROR",
        "예산 계산 모델에서 오류가 발생했습니다.",
    )


class BudgetLimitModelClient:
    """기존 BudgetLimitProvider를 구현하는 모델 서버 Adapter."""

    def __init__(
        self,
        client: httpx.Client,
        endpoint: str,
        service_token: str,
        *,
        timeout_seconds: float = 15.0,
    ) -> None:

        self._http = ModelHttpClient(
            client,
            endpoint,
            service_token,
            timeout_seconds=timeout_seconds,
        )

    def calculate(
        self,
        payload: BudgetLimitInput,
    ) -> BudgetLimitResult:

        response = self._http.post(
            payload,
            BudgetToolResponse,
        )

        return unwrap_budget_result(
            payload,
            response,
        )
