import pytest
from pydantic import ValidationError

from app.core.config import load_model_settings
from app.schemas.settings import ModelSettings


def test_load_model_settings():
    settings = load_model_settings()

    assert settings.formula_version == "2.7"

    assert settings.housing.min_samples == 30
    assert settings.housing.lookback_months == 12
    assert settings.housing.expansion_radii_m == [500, 1000]

    assert "penalty_coefficient" not in settings.commute.model_dump()
    assert settings.commute.min_route_coverage == 0.8

    assert settings.infrastructure.walking_speed_m_per_min == 72
    assert settings.infrastructure.full_score_minutes == 3
    assert settings.infrastructure.zero_score_minutes == 15

    assert settings.market.min_samples == 30
    assert settings.ranking.top_k == 3


@pytest.mark.parametrize(
    "section, field, invalid_value",
    [
        ("housing", "min_samples", 0),
        ("housing", "expansion_radii_m", [1000, 500]),
        ("commute", "min_route_coverage", 1.2),
        ("commute", "departure_local", "25:00"),
        ("infrastructure", "walking_speed_m_per_min", 0),
        ("infrastructure", "full_score_minutes", 15.0),
    ],
)
def test_invalid_model_settings(
    section,
    field,
    invalid_value,
):
    settings = load_model_settings()
    data = settings.model_dump(mode="json")

    data[section][field] = invalid_value

    with pytest.raises(ValidationError):
        ModelSettings.model_validate(data)