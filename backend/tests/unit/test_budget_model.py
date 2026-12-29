
import json

import httpx
import pytest

from backend.app.api.errors import ApiError

from backend.app.integrations.budget_model import (
    BudgetLimitModelClient,
)

from backend.app.modules.designs.budget_limit_schemas import (
    BudgetLimitInput,
    BudgetLimitResult,
)


ENDPOINT = "https://model.example.test/budget"
TOKEN = "test-service-token"


@pytest.fixture
def payload():
    return BudgetLimitInput(
        monthly_income_won=3_000_000,
        monthly_expenses_won=1_400_000,
        monthly_savings_won=600_000,
        expense_breakdown={},
        living_expense_source="DIRECT",
        assets_won=15_000_000,
        initial_cost_won=2_000_000,
        emergency_reserve_won=3_000_000,
    )


@pytest.fixture
def model_response():
    return {
        "status": "OK",
        "data": {
            "calculated_rent_limit_won": 1_000_000,
            "calculated_deposit_limit_won": 10_000_000,
            "raw_monthly_surplus_won": 1_000_000,
            "effective_monthly_living_expenses_won": (
                1_400_000
            ),
            "living_expense_source": "DIRECT",
            "monthly_shortfall_won": 0,
            "initial_funding_shortfall_won": 0,
            "missing_fields": [],
            "formula_version": "2.6",
        },
        "warnings": [],
        "error": None,
    }


def calculate_with_response(
    payload,
    response_body,
):
    """합성 모델 응답을 사용하여 Adapter를 호출한다."""

    def handler(request):
        return httpx.Response(
            200,
            json=response_body,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = BudgetLimitModelClient(
            http,
            ENDPOINT,
            TOKEN,
        )

        return client.calculate(payload)


def test_budget_model_request_and_response(
    payload,
    model_response,
):
    def handler(request):

        assert request.method == "POST"
        assert str(request.url) == ENDPOINT

        assert request.headers["Authorization"] == (
            f"Bearer {TOKEN}"
        )

        assert json.loads(request.content) == (
            payload.model_dump(mode="json")
        )

        return httpx.Response(
            200,
            json=model_response,
        )

    with httpx.Client(
        transport=httpx.MockTransport(handler),
    ) as http:

        client = BudgetLimitModelClient(
            http,
            ENDPOINT,
            TOKEN,
        )

        result = client.calculate(payload)

    assert isinstance(result, BudgetLimitResult)

    assert result.calculated_rent_limit_won == (
        1_000_000
    )

    assert result.calculated_deposit_limit_won == (
        10_000_000
    )

    assert result.formula_version == "2.6"


def test_partial_budget_preserves_unknown_deposit(
    payload,
    model_response,
):
    payload = payload.model_copy(
        update={
            "assets_won": None,
            "emergency_reserve_won": None,
        }
    )

    model_response["status"] = "PARTIAL"

    model_response["data"].update({
        "calculated_deposit_limit_won": None,
        "initial_funding_shortfall_won": None,
        "missing_fields": [
            "assets_won",
            "emergency_reserve_won",
        ],
    })

    result = calculate_with_response(
        payload,
        model_response,
    )

    assert result.calculated_deposit_limit_won is None

    assert result.calculated_rent_limit_won == (
        1_000_000
    )

    assert "assets_won" in result.missing_fields


def test_zero_monthly_savings_is_valid(
    payload,
    model_response,
):
    payload = payload.model_copy(
        update={
            "monthly_savings_won": 0,
        }
    )

    model_response["data"].update({
        "calculated_rent_limit_won": 1_600_000,
        "raw_monthly_surplus_won": 1_600_000,
    })

    result = calculate_with_response(
        payload,
        model_response,
    )

    assert result.calculated_rent_limit_won == (
        1_600_000
    )


@pytest.mark.parametrize(
    "status, expected_status, expected_code",
    [
        (
            "NEEDS_INPUT",
            422,
            "BUDGET_INPUT_REQUIRED",
        ),
        (
            "REJECTED",
            422,
            "BUDGET_CALCULATION_REJECTED",
        ),
        (
            "NO_DATA",
            503,
            "BUDGET_DATA_UNAVAILABLE",
        ),
        (
            "ERROR",
            502,
            "BUDGET_MODEL_ERROR",
        ),
    ],
)
def test_budget_tool_failure_status(
    payload,
    model_response,
    status,
    expected_status,
    expected_code,
):
    model_response.update({
        "status": status,
        "data": None,
        "error": {
            "code": "INTERNAL_TEST_ERROR",
            "message": "Internal model error",
            "retryable": False,
        },
    })

    with pytest.raises(ApiError) as error:
        calculate_with_response(
            payload,
            model_response,
        )

    assert error.value.status == expected_status
    assert error.value.code == expected_code


@pytest.mark.parametrize(
    "status",
    ["OK", "PARTIAL"],
)
def test_success_status_requires_result(
    payload,
    model_response,
    status,
):
    model_response["status"] = status
    model_response["data"] = None

    with pytest.raises(ApiError) as error:
        calculate_with_response(
            payload,
            model_response,
        )

    assert error.value.status == 502
    assert error.value.code == (
        "INVALID_BUDGET_RESPONSE"
    )


def test_success_status_cannot_include_error(
    payload,
    model_response,
):
    model_response["error"] = {
        "code": "INVALID_RESULT",
        "message": "Internal model error",
        "retryable": False,
    }

    with pytest.raises(ApiError) as error:
        calculate_with_response(
            payload,
            model_response,
        )

    assert error.value.code == (
        "INVALID_BUDGET_RESPONSE"
    )


@pytest.mark.parametrize(
    "missing_field",
    [
        "monthly_expenses_won",
        "monthly_savings_won",
    ],
)
def test_cannot_fabricate_rent_limit(
    payload,
    model_response,
    missing_field,
):
    payload = payload.model_copy(
        update={
            missing_field: None,
        }
    )

    with pytest.raises(ApiError) as error:
        calculate_with_response(
            payload,
            model_response,
        )

    assert error.value.code == (
        "INVALID_BUDGET_RESPONSE"
    )


@pytest.mark.parametrize(
    "missing_field",
    [
        "assets_won",
        "initial_cost_won",
        "emergency_reserve_won",
    ],
)
def test_cannot_fabricate_deposit_limit(
    payload,
    model_response,
    missing_field,
):
    payload = payload.model_copy(
        update={
            missing_field: None,
        }
    )

    with pytest.raises(ApiError) as error:
        calculate_with_response(
            payload,
            model_response,
        )

    assert error.value.code == (
        "INVALID_BUDGET_RESPONSE"
    )


def test_model_cannot_change_confirmed_expenses(
    payload,
    model_response,
):
    model_response["data"][
        "effective_monthly_living_expenses_won"
    ] = 500_000

    with pytest.raises(ApiError) as error:
        calculate_with_response(
            payload,
            model_response,
        )

    assert error.value.code == (
        "INVALID_BUDGET_RESPONSE"
    )


def test_formula_version_is_required(
    payload,
    model_response,
):
    model_response["data"][
        "formula_version"
    ] = "   "

    with pytest.raises(ApiError) as error:
        calculate_with_response(
            payload,
            model_response,
        )

    assert error.value.code == (
        "INVALID_BUDGET_RESPONSE"
    )


@pytest.mark.parametrize(
    "invalid_amount",
    [-1, True, "1000000"],
)
def test_budget_response_rejects_invalid_amount(
    payload,
    model_response,
    invalid_amount,
):
    model_response["data"][
        "calculated_rent_limit_won"
    ] = invalid_amount

    with pytest.raises(ApiError) as error:
        calculate_with_response(
            payload,
            model_response,
        )

    assert error.value.status == 502
    assert error.value.code == (
        "INVALID_MODEL_RESPONSE"
    )
