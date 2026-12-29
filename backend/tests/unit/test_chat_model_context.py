
import pytest

from pydantic import ValidationError

from backend.app.api.errors import ApiError

from backend.app.modules.chats.context import (
    context_data,
    merge_model_suggestions,
    patch_entries,
)

from backend.app.modules.chats.schemas import (
    ContextPatch,
    DraftInput,
)


def test_collect_financial_suggestions():
    result = merge_model_suggestions(
        {},
        DraftInput(
            monthly_income=3_000_000,
            monthly_expenses_won=1_400_000,
            savings_goal_won=600_000,
            emergency_reserve_won=0,
        ),
    )

    assert result == {
        "monthly_income": {
            "status": "SUGGESTED",
            "value": 3_000_000,
        },
        "monthly_expenses_won": {
            "status": "SUGGESTED",
            "value": 1_400_000,
        },
        "savings_goal_won": {
            "status": "SUGGESTED",
            "value": 600_000,
        },
        "emergency_reserve_won": {
            "status": "SUGGESTED",
            "value": 0,
        },
    }


def test_model_cannot_overwrite_confirmed_values():
    current = {
        "monthly_income": {
            "status": "CONFIRMED",
            "value": 3_000_000,
        },
    }

    result = merge_model_suggestions(
        current,
        DraftInput(monthly_income=4_000_000),
    )

    assert result == current


def test_model_cannot_restore_deleted_values():
    current = {
        "assets": {
            "status": "DELETED",
            "value": None,
        },
    }

    result = merge_model_suggestions(
        current,
        DraftInput(assets=10_000_000),
    )

    assert result == current


def test_model_can_update_unconfirmed_suggestions():
    current = {
        "monthly_income": {
            "status": "SUGGESTED",
            "value": 2_500_000,
        },
    }

    result = merge_model_suggestions(
        current,
        DraftInput(monthly_income=3_000_000),
    )

    assert result["monthly_income"] == {
        "status": "SUGGESTED",
        "value": 3_000_000,
    }

    # 원본 컨텍스트는 변경하지 않는다.
    assert current["monthly_income"]["value"] == 2_500_000


def test_null_suggestion_does_not_remove_saved_value():
    current = {
        "savings_goal_won": {
            "status": "SUGGESTED",
            "value": 600_000,
        },
    }

    result = merge_model_suggestions(
        current,
        DraftInput(savings_goal_won=None),
    )

    assert result == current


def test_user_can_confirm_financial_suggestions():
    current = merge_model_suggestions(
        {},
        DraftInput(
            monthly_income=3_000_000,
            savings_goal_won=0,
        ),
    )

    result = patch_entries(
        current,
        ContextPatch(
            version=1,
            values=DraftInput(),
            item_statuses={
                "monthly_income": "CONFIRMED",
                "savings_goal_won": "CONFIRMED",
            },
        ),
    )

    context = context_data(result, 2)

    assert context.version == 2
    assert context.values.monthly_income == 3_000_000
    assert context.values.savings_goal_won == 0

    assert context.item_statuses == {
        "monthly_income": "CONFIRMED",
        "savings_goal_won": "CONFIRMED",
    }


@pytest.mark.parametrize(
    "invalid_amount",
    [-1, True, "600000"],
)
def test_invalid_financial_suggestions(invalid_amount):
    with pytest.raises(ValidationError):
        DraftInput(
            monthly_expenses_won=invalid_amount,
        )


def test_rejects_conflicting_expense_sources():
    suggestions = DraftInput(
        monthly_expenses_won=1_000_000,
        expenses=[
            {
                "category": "FOOD",
                "monthly_amount": 400_000,
            },
        ],
    )

    with pytest.raises(ApiError) as error:
        merge_model_suggestions({}, suggestions)

    assert error.value.status == 422
    assert error.value.code == "INVALID_INPUT"


def test_rejects_duplicate_expense_categories():
    suggestions = DraftInput(
        expenses=[
            {
                "category": "FOOD",
                "monthly_amount": 300_000,
            },
            {
                "category": "FOOD",
                "monthly_amount": 400_000,
            },
        ],
    )

    with pytest.raises(ApiError) as error:
        merge_model_suggestions({}, suggestions)

    assert error.value.status == 422
    assert error.value.code == "INVALID_INPUT"


def test_rejects_invalid_housing_range():
    suggestions = DraftInput(
        housing={
            "min_deposit": 20_000_000,
            "max_deposit": 10_000_000,
        },
    )

    with pytest.raises(ApiError) as error:
        merge_model_suggestions({}, suggestions)

    assert error.value.status == 422
    assert error.value.code == "INVALID_INPUT"


def test_rejects_invalid_commute_time():
    suggestions = DraftInput(
        location={
            "max_commute_minutes": 181,
        },
    )

    with pytest.raises(ApiError) as error:
        merge_model_suggestions({}, suggestions)

    assert error.value.status == 422
    assert error.value.code == "INVALID_INPUT"
