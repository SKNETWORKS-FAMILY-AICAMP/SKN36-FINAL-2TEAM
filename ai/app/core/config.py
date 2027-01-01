from pathlib import Path

import yaml

from app.schemas.catalog import AmenityGroupCatalog
from app.schemas.weights import WeightPresets
from app.schemas.settings import ModelSettings


AI_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = AI_ROOT / "configs"


def load_amenity_catalog() -> AmenityGroupCatalog:
    config_path = CONFIG_DIR / "amenity_catalog.yaml"

    with config_path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)

    return AmenityGroupCatalog.model_validate(data)


def load_weight_presets() -> WeightPresets:
    config_path = CONFIG_DIR / "weight_presets.yaml"

    with config_path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)

    return WeightPresets.model_validate(data)


def load_model_settings() -> ModelSettings:
    config_path = CONFIG_DIR / "model_settings.yaml"

    with config_path.open("r", encoding="utf-8") as file:
        data = yaml.safe_load(file)

    return ModelSettings.model_validate(data)