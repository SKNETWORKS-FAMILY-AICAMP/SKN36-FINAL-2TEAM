
import pytest

from backend.app.modules.chats.dialogue_state import (
    DialoguePlan,
    has_value,
    is_confirmed,
    plan_next_step,
)


def entry(value, status="CONFIRMED"):
    return {
        "status": status,
        "value": value,
    }


@pytest.fixture
def financial_entries():
    return {
        "monthly_income": entry(3_000_000),
        "monthly_expenses_won": entry(1_400_000),
        "savings_goal_won": entry(600_000),
    }


@pytest.fixture
def housing_entries(financial_entries):
    return {
        **financial_entries,
        "housing.max_deposit": entry(10_000_000),
        "housing.housing_types": entry(
            ["OFFICETEL", "APARTMENT"]
        ),
        "location.destination": entry({
            "latitude": 37.5,
            "longitude": 127.03,
        }),
        "location.max_commute_minutes": entry(40),
    }


def test_initial_dialogue_requests_income():
    assert plan_next_step({}) == DialoguePlan(
        phase="FINANCIAL_INPUT",
        action="COLLECT",
        question_key="monthly_income",
    )


def test_suggested_income_requires_confirmation():
    entries = {
        "monthly_income": entry(
            3_000_000,
            "SUGGESTED",
        ),
    }

    assert plan_next_step(entries) == DialoguePlan(
        phase="FINANCIAL_INPUT",
        action="CONFIRM",
        question_key="monthly_income",
    )


def test_confirmed_income_is_not_requested_again():
    entries = {
        "monthly_income": entry(3_000_000),
    }

    assert plan_next_step(entries) == DialoguePlan(
        phase="FINANCIAL_INPUT",
        action="COLLECT",
        question_key="monthly_expenses_won",
    )


def test_zero_amount_is_valid():
    entries = {
        "monthly_income": entry(0),
        "monthly_expenses_won": entry(0),
        "savings_goal_won": entry(0),
    }

    assert has_value(entries, "monthly_income")

    assert is_confirmed(
        entries,
        "savings_goal_won",
    )

    assert plan_next_step(entries) == DialoguePlan(
        phase="BUDGET_CALCULATION",
        action="CALCULATE_LIMITS",
    )


def test_deleted_required_field_is_requested_again():
    entries = {
        "monthly_income": entry(
            None,
            "DELETED",
        ),
    }

    plan = plan_next_step(entries)

    assert plan.action == "COLLECT"
    assert plan.question_key == "monthly_income"


def test_confirmed_expense_breakdown_is_accepted():
    entries = {
        "monthly_income": entry(3_000_000),
        "expenses": entry([
            {
                "category": "FOOD",
                "monthly_amount": 500_000,
            },
            {
                "category": "ETC",
                "monthly_amount": 500_000,
            },
        ]),
        "savings_goal_won": entry(500_000),
    }

    assert plan_next_step(entries) == DialoguePlan(
        phase="BUDGET_CALCULATION",
        action="CALCULATE_LIMITS",
    )


def test_empty_expenses_are_not_treated_as_zero():
    entries = {
        "monthly_income": entry(3_000_000),
        "expenses": entry([]),
    }

    plan = plan_next_step(entries)

    assert plan.question_key == (
        "monthly_expenses_won"
    )

    assert plan.action == "COLLECT"


def test_optional_financial_fields_do_not_block(
    financial_entries,
):
    entries = {
        **financial_entries,
        "assets": entry(None, "DELETED"),
        "emergency_reserve_won": entry(
            None,
            "DELETED",
        ),
    }

    assert plan_next_step(entries) == DialoguePlan(
        phase="BUDGET_CALCULATION",
        action="CALCULATE_LIMITS",
    )


def test_budget_calculation_precedes_housing(
    housing_entries,
):
    assert plan_next_step(
        housing_entries,
        budget_limits_ready=False,
        market_comparison_ready=True,
    ) == DialoguePlan(
        phase="BUDGET_CALCULATION",
        action="CALCULATE_LIMITS",
    )


@pytest.mark.parametrize(
    "missing_field",
    [
        "housing.max_deposit",
        "housing.housing_types",
        "location.destination",
        "location.max_commute_minutes",
    ],
)
def test_required_housing_fields(
    housing_entries,
    missing_field,
):
    entries = housing_entries.copy()
    del entries[missing_field]

    plan = plan_next_step(
        entries,
        budget_limits_ready=True,
    )

    assert plan.phase == "HOUSING_INPUT"
    assert plan.action == "COLLECT"
    assert plan.question_key == missing_field


def test_unconfirmed_housing_requires_confirmation(
    housing_entries,
):
    housing_entries["housing.max_deposit"] = (
        entry(10_000_000, "SUGGESTED")
    )

    plan = plan_next_step(
        housing_entries,
        budget_limits_ready=True,
    )

    assert plan.phase == "HOUSING_INPUT"
    assert plan.action == "CONFIRM"

    assert plan.question_key == (
        "housing.max_deposit"
    )


def test_market_comparison_precedes_desired_rent(
    housing_entries,
):
    housing_entries["housing.rent_limit_won"] = (
        entry(500_000)
    )

    assert plan_next_step(
        housing_entries,
        budget_limits_ready=True,
    ) == DialoguePlan(
        phase="MARKET_COMPARISON",
        action="COMPARE_MARKET",
    )


def test_desired_rent_requested_after_market_comparison(
    housing_entries,
):
    assert plan_next_step(
        housing_entries,
        budget_limits_ready=True,
        market_comparison_ready=True,
    ) == DialoguePlan(
        phase="DESIRED_RENT",
        action="COLLECT",
        question_key="housing.rent_limit_won",
    )


def test_suggested_rent_requires_confirmation(
    housing_entries,
):
    housing_entries["housing.rent_limit_won"] = (
        entry(500_000, "SUGGESTED")
    )

    plan = plan_next_step(
        housing_entries,
        budget_limits_ready=True,
        market_comparison_ready=True,
    )

    assert plan.phase == "DESIRED_RENT"
    assert plan.action == "CONFIRM"


def test_confirmed_conditions_lead_to_final_design(
    housing_entries,
):
    housing_entries["housing.rent_limit_won"] = (
        entry(500_000)
    )

    assert plan_next_step(
        housing_entries,
        budget_limits_ready=True,
        market_comparison_ready=True,
    ) == DialoguePlan(
        phase="DESIGN_CONFIRMATION",
        action="FINALIZE_DESIGN",
    )


def test_missing_financial_field_cannot_be_bypassed(
    housing_entries,
):
    del housing_entries["savings_goal_won"]

    assert plan_next_step(
        housing_entries,
        budget_limits_ready=True,
        market_comparison_ready=True,
    ) == DialoguePlan(
        phase="FINANCIAL_INPUT",
        action="COLLECT",
        question_key="savings_goal_won",
    )
