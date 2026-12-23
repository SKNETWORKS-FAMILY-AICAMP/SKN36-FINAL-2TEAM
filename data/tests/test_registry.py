import copy
import json

import pytest

from data.common.registry import (
    DatasetRegistry,
    RegistryError,
    CONFIG_PATH,
)


@pytest.fixture
def config():
    return json.loads(
        CONFIG_PATH.read_text(encoding="utf-8")
    )


def load_registry(tmp_path, config):
    path = tmp_path / "datasets.json"

    path.write_text(
        json.dumps(config),
        encoding="utf-8",
    )

    return DatasetRegistry(path)


def test_valid_registry(tmp_path, config):
    registry = load_registry(tmp_path, config)

    assert "bok_base_rate" in registry.list_datasets()
    assert registry.resolve_dependencies(
        "bok_base_rate"
    ) == ["bok_base_rate"]


def test_unknown_dataset(tmp_path, config):
    registry = load_registry(tmp_path, config)

    with pytest.raises(RegistryError, match="Unknown dataset"):
        registry.get("unknown_dataset")


def test_disabled_dataset(tmp_path, config):
    config["datasets"]["bok_base_rate"]["enabled"] = False

    registry = load_registry(tmp_path, config)

    with pytest.raises(RegistryError, match="Disabled dataset"):
        registry.get("bok_base_rate")

    assert registry.list_datasets(enabled_only=True) == []


def test_invalid_stage_order(tmp_path, config):
    stages = config["datasets"]["bok_base_rate"]["stages"]
    stages.reverse()

    with pytest.raises(RegistryError, match="Invalid stage order"):
        load_registry(tmp_path, config)


def test_duplicate_stage(tmp_path, config):
    stages = config["datasets"]["bok_base_rate"]["stages"]
    stages.append(copy.deepcopy(stages[-1]))

    with pytest.raises(RegistryError, match="Invalid stage order"):
        load_registry(tmp_path, config)


def test_unknown_dependency(tmp_path, config):
    config["datasets"]["bok_base_rate"]["dependencies"] = [
        "unknown_dataset"
    ]

    with pytest.raises(RegistryError, match="Unknown dependency"):
        load_registry(tmp_path, config)


def test_circular_dependency(tmp_path, config):
    config["datasets"]["bok_base_rate"]["dependencies"] = [
        "bok_base_rate"
    ]

    with pytest.raises(RegistryError, match="Circular dependency"):
        load_registry(tmp_path, config)


def test_dependency_order(tmp_path, config):
    datasets = config["datasets"]

    datasets["second_dataset"] = copy.deepcopy(
        datasets["bok_base_rate"]
    )

    datasets["second_dataset"]["dependencies"] = [
        "bok_base_rate"
    ]

    registry = load_registry(tmp_path, config)

    assert registry.resolve_dependencies(
        "second_dataset"
    ) == ["bok_base_rate", "second_dataset"]


def test_disabled_dependency(tmp_path, config):
    datasets = config["datasets"]

    datasets["second_dataset"] = copy.deepcopy(
        datasets["bok_base_rate"]
    )

    datasets["second_dataset"]["dependencies"] = [
        "bok_base_rate"
    ]

    datasets["bok_base_rate"]["enabled"] = False

    registry = load_registry(tmp_path, config)

    with pytest.raises(RegistryError, match="Disabled dataset"):
        registry.resolve_dependencies("second_dataset")


def test_invalid_module(tmp_path, config):
    config["datasets"]["bok_base_rate"]["stages"][0][
        "module"
    ] = "os"

    with pytest.raises(RegistryError, match="Invalid module"):
        load_registry(tmp_path, config)