import pytest
from pydantic import TypeAdapter, ValidationError

from app.core.enums import (
    AmenityGroup,
    BudgetStatus,
    LifestyleType,
    PriorityDimension,
    ToolStatus,
)
from app.core.types import (
    AdminDongId,
    Score,
    SignedWon,
    Weight,
    Won,
)


def test_tool_status_count():
    assert len(ToolStatus) == 6


def test_budget_status_count():
    assert len(BudgetStatus) == 3


def test_amenity_group_count():
    assert len(AmenityGroup) == 7


def test_lifestyle_type_count():
    assert len(LifestyleType) == 10


def test_priority_dimension_count():
    assert len(PriorityDimension) == 3


def test_valid_budget_status():
    assert (
        BudgetStatus("SUFFICIENT")
        == BudgetStatus.SUFFICIENT
    )


def test_invalid_budget_status():
    with pytest.raises(ValueError):
        BudgetStatus("UNKNOWN")


def test_valid_won():
    assert TypeAdapter(Won).validate_python(500000) == 500000


@pytest.mark.parametrize("value", [-1, "500000", True])
def test_invalid_won(value):
    with pytest.raises(ValidationError):
        TypeAdapter(Won).validate_python(value)


def test_signed_won():
    assert TypeAdapter(SignedWon).validate_python(-200000) == -200000


@pytest.mark.parametrize("value", [0, 50, 100])
def test_valid_score(value):
    assert TypeAdapter(Score).validate_python(value) == value


@pytest.mark.parametrize("value", [-1, 101, float("nan"), float("inf")])
def test_invalid_score(value):
    with pytest.raises(ValidationError):
        TypeAdapter(Score).validate_python(value)


@pytest.mark.parametrize("value", [0, 0.5, 1])
def test_valid_weight(value):
    assert TypeAdapter(Weight).validate_python(value) == value


@pytest.mark.parametrize("value", [-0.1, 1.1, float("nan")])
def test_invalid_weight(value):
    with pytest.raises(ValidationError):
        TypeAdapter(Weight).validate_python(value)


def test_valid_admin_dong_id():
    code = "1111051500"
    assert TypeAdapter(AdminDongId).validate_python(code) == code


def test_invalid_admin_dong_id():
    with pytest.raises(ValidationError):
        TypeAdapter(AdminDongId).validate_python(1111051500)