import pytest
from pydantic import ValidationError

from app.schemas.conditions import FinalConditions



@pytest.fixture
def conditions_data():
    return {
        "R_max": 700000,
        "D_max": 10000000,
        "housing_types": ["OFFICETEL", "ONE_ROOM"],
        "area_min": 15.0,
        "area_max": 30.0,
        "destination": {
            "latitude": 37.498,
            "longitude": 127.027,
        },
        "max_commute_minutes": 40.0,
        "departure_local": "08:30",
        "prioritize_affordability": True,
        "revision_id": "rev-001",
    }


def test_valid_conditions(conditions_data):
    result = FinalConditions(**conditions_data)

    assert result.R_max == 700000
    assert result.max_commute_minutes == 40.0


def test_nullable_area(conditions_data):
    conditions_data["area_min"] = None
    conditions_data["area_max"] = None

    result = FinalConditions(**conditions_data)

    assert result.area_min is None
    assert result.area_max is None


def test_invalid_area_range(conditions_data):
    conditions_data["area_min"] = 40.0
    conditions_data["area_max"] = 20.0

    with pytest.raises(ValidationError):
        FinalConditions(**conditions_data)


def test_invalid_commute_time(conditions_data):
    conditions_data["max_commute_minutes"] = 0

    with pytest.raises(ValidationError):
        FinalConditions(**conditions_data)




def test_desired_commute_range(conditions_data):
    conditions_data["desired_commute_minutes"] = 25
    assert FinalConditions(**conditions_data).desired_commute_minutes == 25
    conditions_data["desired_commute_minutes"] = 41
    with pytest.raises(ValidationError):
        FinalConditions(**conditions_data)
