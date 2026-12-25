import json

import pytest

from data.common.db_load_registry import (
    CONFIG_PATH,
    DBLoadRegistry,
)


def test_registered_dataset():

    registry = DBLoadRegistry()
    spec = registry.get("base_rate_history")

    assert registry.list() == ("base_rate_history",)
    assert spec.target == "dev_ingest.base_rate_history"
    assert spec.source_columns == ("base_date", "base_rate")
    assert spec.target_columns == ("base_date", "base_rate")
    assert spec.primary_keys == ("base_date",)
    assert spec.service_enabled is False


def test_unknown_dataset():

    registry = DBLoadRegistry()

    with pytest.raises(KeyError, match="UNKNOWN_DATASET"):
        registry.get("unknown_dataset")


def test_immutable_mapping():

    spec = DBLoadRegistry().get("base_rate_history")

    with pytest.raises(TypeError):
        spec.column_mapping["bad"] = "bad"


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        (
            "target_table",
            "invalid;DROP TABLE",
            "INVALID_IDENTIFIER",
        ),
        (
            "primary_keys",
            ["unknown_column"],
            "INVALID_PRIMARY_KEYS",
        ),
        (
            "column_mapping",
            {"a": "base_date", "b": "base_date"},
            "DUPLICATE_TARGET_COLUMN",
        ),
        (
            "service_enabled",
            True,
            "SERVICE_ACTIVATION_BLOCKED",
        ),
        (
            "target_schema",
            "public",
            "UNAPPROVED_TARGET_SCHEMA",
        ),
        (
            "load_strategy",
            "truncate",
            "UNSUPPORTED_LOAD_STRATEGY",
        ),
    ],
)
def test_invalid_configuration(
    tmp_path, field, value, error
):

    config = json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )

    config["datasets"][0][field] = value

    path = tmp_path / "registry.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match=error):
        DBLoadRegistry(path)


def test_duplicate_dataset(tmp_path):

    config = json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )

    config["datasets"].append(
        config["datasets"][0].copy()
    )

    path = tmp_path / "registry.json"
    path.write_text(json.dumps(config), encoding="utf-8")

    with pytest.raises(ValueError, match="DUPLICATE_DATASET_ID"):
        DBLoadRegistry(path)
