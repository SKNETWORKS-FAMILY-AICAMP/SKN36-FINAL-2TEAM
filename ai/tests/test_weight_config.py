import pytest
from pydantic import ValidationError

from app.core.config import load_weight_presets
from app.core.enums import AmenityGroup, LifestyleType
from app.schemas.weights import WeightPresets


def test_load_weight_presets():
    presets = load_weight_presets()

    assert len(presets.group_presets) == 10


def test_rank_weights():
    presets = load_weight_presets()

    assert presets.rank_weights == [0.5, 0.3, 0.2]


def test_all_lifestyle_presets():
    presets = load_weight_presets()

    assert set(presets.group_presets) == set(LifestyleType)

    for weights in presets.group_presets.values():
        assert set(weights) == set(AmenityGroup)
        assert sum(weights.values()) == pytest.approx(
            1.0, abs=1e-6
        )


def test_balanced_weights():
    presets = load_weight_presets()

    weights = presets.group_presets[LifestyleType.BALANCED]

    for weight in weights.values():
        assert weight == pytest.approx(1 / 7)


def test_invalid_weight_sum():
    presets = load_weight_presets()

    data = presets.model_dump(mode="json")
    data["group_presets"]["growth"]["education"] = 0.4

    with pytest.raises(ValidationError):
        WeightPresets.model_validate(data)


def test_missing_group():
    presets = load_weight_presets()

    data = presets.model_dump(mode="json")
    data["group_presets"]["growth"].pop("education")

    with pytest.raises(ValidationError):
        WeightPresets.model_validate(data)