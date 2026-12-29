
from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import uuid4

import pytest

from backend.app.api.errors import ApiError

from backend.app.modules.chats import budget_evidence

from backend.app.modules.chats.budget_evidence import (
    confirmed_budget_input,
    load_verified_budget,
    verify_budget_snapshot,
)

from backend.app.modules.chats.models import ChatSession

from backend.app.modules.designs.models import (
    Design,
    DesignCalculation,
)


def entry(value, status="CONFIRMED"):
    return {
        "status": status,
        "value": value,
    }


@pytest.fixture
def entries():
    return {
        "monthly_income": entry(3_000_000),
        "monthly_expenses_won": entry(1_400_000),
        "savings_goal_won": entry(600_000),
    }


@pytest.fixture
def draft():
    return Design(
        design_id=uuid4(),
        user_id=uuid4(),
        title="독립생활 설계",
        monthly_income=3_000_000,
        savings_goal_won=600_000,
        assets=None,
        emergency_reserve_won=None,
        version=3,
        expenses=[
            {
                "category": "TOTAL",
                "monthly_amount": 1_400_000,
            }
        ],
    )


@pytest.fixture
def snapshot(draft, entries):
    payload = confirmed_budget_input(
        entries,
        initial_cost_won=None,
    )

    return DesignCalculation(
        design_id=draft.design_id,
        draft_version=3,
        calculation_id=uuid4(),
        input={
            "mode": "LIMITS",
            "budget_input": payload.model_dump(
                mode="json"
            ),
        },
        calculation={
            "calculated_rent_limit_won": (
                1_000_000
            ),
            "calculated_deposit_limit_won": None,
            "raw_monthly_surplus_won": 1_000_000,
            "effective_monthly_living_expenses_won": (
                1_400_000
            ),
            "living_expense_source": "DIRECT",
            "monthly_shortfall_won": 0,
            "initial_funding_shortfall_won": None,
            "missing_fields": [
                "assets_won",
                "initial_cost_won",
                "emergency_reserve_won",
            ],
            "formula_version": "2.6",
        },
        data_version="NO_EXTERNAL_DATA",
        formula_version="2.6",
        calculated_at=datetime.now(UTC),
    )


@pytest.fixture
def chat(draft, entries):
    return ChatSession(
        chat_id=uuid4(),
        user_id=draft.user_id,
        design_id=draft.design_id,
        chat_type="RECOMMENDATION",
        title="독립생활 추천",
        context_version=3,
        context_entries=entries,
        last_turn=2,
        updated_at=datetime.now(UTC),
    )


def test_current_budget_snapshot_is_valid(
    draft,
    snapshot,
    entries,
):
    result = verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    )

    assert result is not None
    assert result.is_current_version

    assert result.calculation_id == (
        snapshot.calculation_id
    )

    assert result.result.calculated_rent_limit_won == (
        1_000_000
    )


def test_housing_change_keeps_financial_evidence(
    draft,
    snapshot,
    entries,
):
    draft.version = 4

    draft.housing = {
        "max_deposit": 10_000_000,
        "housing_types": ["OFFICETEL"],
    }

    result = verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    )

    assert result is not None
    assert not result.is_current_version

    assert result.design_version == 4
    assert result.calculation_version == 3


@pytest.mark.parametrize(
    "field, value",
    [
        ("monthly_income", 4_000_000),
        ("monthly_expenses_won", 1_600_000),
        ("savings_goal_won", 700_000),
    ],
)
def test_changed_chat_values_invalidate_budget(
    draft,
    snapshot,
    entries,
    field,
    value,
):
    entries[field] = entry(value)

    assert verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    ) is None


def test_changed_design_invalidates_budget(
    draft,
    snapshot,
    entries,
):
    draft.monthly_income = 4_000_000
    draft.version = 4

    assert verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    ) is None


def test_unconfirmed_income_invalidates_budget(
    draft,
    snapshot,
    entries,
):
    entries["monthly_income"] = entry(
        3_000_000,
        "SUGGESTED",
    )

    assert verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    ) is None


def test_final_calculation_is_not_budget_evidence(
    draft,
    snapshot,
    entries,
):
    snapshot.input = {
        "mode": "FINAL",
    }

    assert verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    ) is None


def test_snapshot_from_other_design_is_rejected(
    draft,
    snapshot,
    entries,
):
    snapshot.design_id = uuid4()

    assert verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    ) is None


def test_future_snapshot_is_rejected(
    draft,
    snapshot,
    entries,
):
    snapshot.draft_version = (
        draft.version + 1
    )

    assert verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    ) is None


def test_missing_calculation_id_is_rejected(
    draft,
    snapshot,
    entries,
):
    snapshot.calculation_id = None

    assert verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    ) is None


def test_zero_rent_limit_is_valid(
    draft,
    snapshot,
    entries,
):
    # 소득과 지출 및 저축 합계가 같은 상황
    draft.monthly_income = 2_000_000

    entries["monthly_income"] = (
        entry(2_000_000)
    )

    payload = confirmed_budget_input(
        entries,
        initial_cost_won=None,
    )

    snapshot.input = {
        "mode": "LIMITS",
        "budget_input": payload.model_dump(
            mode="json"
        ),
    }

    snapshot.calculation = {
        **snapshot.calculation,
        "calculated_rent_limit_won": 0,
        "raw_monthly_surplus_won": 0,
    }

    result = verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    )

    assert result is not None

    assert (
        result.result.calculated_rent_limit_won
        == 0
    )


def test_unknown_rent_limit_is_not_ready(
    draft,
    snapshot,
    entries,
):
    snapshot.calculation = {
        **snapshot.calculation,
        "calculated_rent_limit_won": None,
    }

    assert verify_budget_snapshot(
        draft,
        snapshot,
        entries,
    ) is None


def test_formula_version_mismatch_is_rejected(
    draft,
    snapshot,
    entries,
):
    snapshot.formula_version = "unknown"

    with pytest.raises(ApiError) as error:
        verify_budget_snapshot(
            draft,
            snapshot,
            entries,
        )

    assert error.value.status == 500
    assert error.value.code == (
        "INVALID_BUDGET_SNAPSHOT"
    )


def test_invalid_snapshot_schema_is_rejected(
    draft,
    snapshot,
    entries,
):
    snapshot.calculation = {
        "calculated_rent_limit_won": -1,
    }

    with pytest.raises(ApiError) as error:
        verify_budget_snapshot(
            draft,
            snapshot,
            entries,
        )

    assert error.value.code == (
        "INVALID_BUDGET_SNAPSHOT"
    )


def test_load_verified_budget(
    monkeypatch,
    draft,
    snapshot,
    chat,
):
    db = Mock()
    db.scalar.return_value = snapshot

    find_design = Mock(return_value=draft)

    monkeypatch.setattr(
        budget_evidence,
        "find_owned_design",
        find_design,
    )

    result = load_verified_budget(
        db,
        chat.user_id,
        chat,
    )

    assert result is not None

    find_design.assert_called_once_with(
        db,
        chat.user_id,
        chat.design_id,
    )

    db.scalar.assert_called_once()


def test_unlinked_chat_has_no_budget(chat):
    chat.design_id = None

    db = Mock()

    assert load_verified_budget(
        db,
        chat.user_id,
        chat,
    ) is None

    db.scalar.assert_not_called()


def test_other_user_cannot_load_budget(chat):
    db = Mock()

    with pytest.raises(ApiError) as error:
        load_verified_budget(
            db,
            uuid4(),
            chat,
        )

    assert error.value.status == 404
    assert error.value.code == "CHAT_NOT_FOUND"

    db.scalar.assert_not_called()


def test_missing_owned_design_is_rejected(
    monkeypatch,
    chat,
):
    monkeypatch.setattr(
        budget_evidence,
        "find_owned_design",
        Mock(return_value=None),
    )

    db = Mock()

    with pytest.raises(ApiError) as error:
        load_verified_budget(
            db,
            chat.user_id,
            chat,
        )

    assert error.value.status == 404
    assert error.value.code == "DESIGN_NOT_FOUND"

    db.scalar.assert_not_called()


def test_missing_budget_snapshot(
    monkeypatch,
    draft,
    chat,
):
    monkeypatch.setattr(
        budget_evidence,
        "find_owned_design",
        Mock(return_value=draft),
    )

    db = Mock()
    db.scalar.return_value = None

    assert load_verified_budget(
        db,
        chat.user_id,
        chat,
    ) is None
