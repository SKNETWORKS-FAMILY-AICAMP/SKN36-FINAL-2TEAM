"""데이터셋 등록 정보 및 실행 순서 관리."""

import json
import re
from pathlib import Path
from typing import Any

CONFIG_PATH = (
    Path(__file__).resolve().parents[1]
    / "configs"
    / "datasets.json"
)

STAGE_ORDER = {
    "collect": 0,
    "preprocess": 1,
    "handle": 2,
    "validate": 3,
}

DATASET_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
MODULE_PATTERN = re.compile(r"^data(?:\.[a-zA-Z_]\w*)+$")


class RegistryError(ValueError):
    """데이터셋 등록 및 설정 오류."""


class DatasetRegistry:

    def __init__(self, config_path: Path = CONFIG_PATH):
        self.config_path = Path(config_path)
        self.datasets = self._load()
        self._validate()

    def _load(self) -> dict[str, Any]:
        if not self.config_path.is_file():
            raise FileNotFoundError(self.config_path)

        with self.config_path.open(encoding="utf-8") as file:
            config = json.load(file)

        if config.get("version") != 1:
            raise RegistryError("Unsupported registry version")

        datasets = config.get("datasets")

        if not isinstance(datasets, dict) or not datasets:
            raise RegistryError("Invalid dataset registry")

        return datasets

    def _validate(self) -> None:
        for dataset_id, config in self.datasets.items():
            if not DATASET_PATTERN.fullmatch(dataset_id):
                raise RegistryError(
                    f"Invalid dataset ID: {dataset_id}"
                )

            if not isinstance(config.get("enabled"), bool):
                raise RegistryError(
                    f"Invalid enabled flag: {dataset_id}"
                )

            stages = config.get("stages", [])

            if not stages:
                raise RegistryError(
                    f"No stages configured: {dataset_id}"
                )

            order = []

            for stage in stages:
                name = stage.get("name")
                module = stage.get("module", "")
                timeout = stage.get("timeout_seconds", 0)

                if name not in STAGE_ORDER:
                    raise RegistryError(
                        f"Invalid stage: {name}"
                    )

                if not MODULE_PATTERN.fullmatch(module):
                    raise RegistryError(
                        f"Invalid module: {module}"
                    )

                if type(timeout) is not int or timeout <= 0:
                    raise RegistryError(
                        f"Invalid timeout: {name}"
                    )

                order.append(STAGE_ORDER[name])

            if order != sorted(set(order)):
                raise RegistryError(
                    f"Invalid stage order: {dataset_id}"
                )

            for dependency in config.get("dependencies", []):
                if dependency not in self.datasets:
                    raise RegistryError(
                        f"Unknown dependency: {dependency}"
                    )

        # 순환 의존성 검증
        for dataset_id in self.datasets:
            self._resolve(dataset_id, set(), set(), [])

    def get(
        self,
        dataset_id: str,
        require_enabled: bool = True,
    ) -> dict[str, Any]:
        if dataset_id not in self.datasets:
            raise RegistryError(
                f"Unknown dataset: {dataset_id}"
            )

        config = self.datasets[dataset_id]

        if require_enabled and not config["enabled"]:
            raise RegistryError(
                f"Disabled dataset: {dataset_id}"
            )

        return config

    def list_datasets(
        self,
        enabled_only: bool = False,
    ) -> list[str]:
        return sorted(
            dataset_id
            for dataset_id, config in self.datasets.items()
            if not enabled_only or config["enabled"]
        )

    def _resolve(
        self,
        dataset_id: str,
        visiting: set[str],
        visited: set[str],
        result: list[str],
    ) -> None:
        if dataset_id in visiting:
            raise RegistryError(
                f"Circular dependency: {dataset_id}"
            )

        if dataset_id in visited:
            return

        visiting.add(dataset_id)

        config = self.get(
            dataset_id,
            require_enabled=False,
        )

        for dependency in config.get("dependencies", []):
            self._resolve(
                dependency,
                visiting,
                visited,
                result,
            )

        visiting.remove(dataset_id)
        visited.add(dataset_id)
        result.append(dataset_id)

    def resolve_dependencies(
        self,
        dataset_id: str,
    ) -> list[str]:
        result = []

        self._resolve(
            dataset_id,
            set(),
            set(),
            result,
        )

        for item in result:
            self.get(item)

        return result