import pytest
from pydantic import ValidationError

from app.core.enums import AmenityGroup
from app.schemas.weights import WeightSnapshot


@pytest.fixture
def weight_data():
    return {
        "upper": {
            "housing": 0.5,
            "commute": 0.3,
            "life": 0.2,
        },
        "group_weights": {
            group: 1 / 7
            for group in AmenityGroup
        },
        "active_group_codes": list(AmenityGroup),
        "ready": True,
        "weight_version": "test-1.0",
        "catalog_version": "test-1.0",
        "preset_version": "test-1.0",
        "weight_rule_version": "test-1.0",
        "revision_id": "rev-001",
    }


def test_valid_weights(weight_data):
    result = WeightSnapshot(**weight_data)

    assert result.ready is True
    assert result.upper.housing == 0.5


def test_not_ready_weights(weight_data):
    weight_data["upper"] = None
    weight_data["group_weights"] = None
    weight_data["ready"] = False

    result = WeightSnapshot(**weight_data)

    assert result.ready is False
    assert result.upper is None
    assert result.group_weights is None


def test_invalid_upper_weight(weight_data):
    weight_data["upper"]["housing"] = 1.5

    with pytest.raises(ValidationError):
        WeightSnapshot(**weight_data)


def test_invalid_group_code(weight_data):
    weight_data["group_weights"]["invalid"] = 0.1

    with pytest.raises(ValidationError):
        WeightSnapshot(**weight_data)


def test_missing_required_field(weight_data):
    weight_data.pop("group_weights")

    with pytest.raises(ValidationError):
        WeightSnapshot(**weight_data)