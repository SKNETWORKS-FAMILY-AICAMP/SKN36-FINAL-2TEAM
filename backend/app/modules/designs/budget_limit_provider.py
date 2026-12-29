
from typing import Protocol

from pydantic import ValidationError

from ...api.errors import ApiError
from .budget_limit_schemas import (
    BudgetLimitInput,
    BudgetLimitResult,
)


class BudgetLimitProvider(Protocol):
    """가용 예산 계산 모듈의 공통 호출 계약."""

    def calculate(
        self,
        payload: BudgetLimitInput,
    ) -> BudgetLimitResult:
        ...


def request_budget_limits(
    provider: BudgetLimitProvider,
    payload: BudgetLimitInput,
) -> BudgetLimitResult:
    """계산 모듈을 호출하고 반환된 데이터를 검증한다."""

    try:
        result = provider.calculate(payload)

        return BudgetLimitResult.model_validate(result)

    except ValidationError as exc:
        raise ApiError(
            502,
            "INVALID_BUDGET_RESPONSE",
            "예산 계산 결과의 형식이 올바르지 않습니다.",
        ) from exc

    except TimeoutError as exc:
        raise ApiError(
            504,
            "BUDGET_CALCULATION_TIMEOUT",
            "예산 계산 시간이 초과되었습니다.",
        ) from exc

    except ConnectionError as exc:
        raise ApiError(
            503,
            "BUDGET_PROVIDER_UNAVAILABLE",
            "예산 계산 서비스에 연결할 수 없습니다.",
        ) from exc
