"""Validated database load configuration. Python 3.12+."""

import json
import re

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping


CONFIG_PATH = (
    Path(__file__).resolve().parents[1]
    / "configs"
    / "db_load_registry.json"
)

IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def valid_identifier(value):
    return (
        isinstance(value, str)
        and IDENTIFIER.fullmatch(value) is not None
    )


@dataclass(frozen=True, slots=True)
class LoadSpec:
    dataset_id: str
    domain: str
    source_format: str
    target_schema: str
    target_table: str
    primary_keys: tuple[str, ...]
    column_mapping: Mapping[str, str]
    load_strategy: str
    status: str
    service_enabled: bool

    @property
    def source_columns(self):
        return tuple(self.column_mapping.keys())

    @property
    def target_columns(self):
        return tuple(self.column_mapping.values())

    @property
    def target(self):
        return f"{self.target_schema}.{self.target_table}"


class DBLoadRegistry:

    def __init__(self, path=CONFIG_PATH):

        self._specs = {}

        with Path(path).open(encoding="utf-8") as f:
            config = json.load(f)

        require(
            type(config.get("version")) is int
            and config["version"] == 1,
            "UNSUPPORTED_REGISTRY_VERSION",
        )

        datasets = config.get("datasets")

        require(
            isinstance(datasets, list) and bool(datasets),
            "INVALID_DATASET_LIST",
        )

        targets = set()

        for row in datasets:

            spec = self._parse(row)

            require(
                spec.dataset_id not in self._specs,
                "DUPLICATE_DATASET_ID",
            )

            require(
                spec.target not in targets,
                "DUPLICATE_TARGET_TABLE",
            )

            self._specs[spec.dataset_id] = spec
            targets.add(spec.target)

    @staticmethod
    def _parse(row):

        for field in (
            "dataset_id",
            "domain",
            "target_schema",
            "target_table",
        ):
            require(
                valid_identifier(row[field]),
                f"INVALID_IDENTIFIER: {field}",
            )

        require(
            row["source_format"] == "parquet",
            "UNSUPPORTED_SOURCE_FORMAT",
        )

        require(
            row["load_strategy"] == "upsert",
            "UNSUPPORTED_LOAD_STRATEGY",
        )

        mapping = row["column_mapping"]

        require(
            isinstance(mapping, dict) and bool(mapping),
            "INVALID_COLUMN_MAPPING",
        )

        require(
            all(
                isinstance(src, str)
                and bool(src.strip())
                and valid_identifier(dst)
                for src, dst in mapping.items()
            ),
            "INVALID_COLUMN_NAME",
        )

        require(
            len(set(mapping.values())) == len(mapping),
            "DUPLICATE_TARGET_COLUMN",
        )

        primary_keys = row["primary_keys"]

        require(
            isinstance(primary_keys, list)
            and bool(primary_keys)
            and all(valid_identifier(pk) for pk in primary_keys)
            and len(set(primary_keys)) == len(primary_keys)
            and set(primary_keys).issubset(mapping.values()),
            "INVALID_PRIMARY_KEYS",
        )

        # Service mappings remain disabled until final approval.
        require(
            row["status"] == "PILOT_ONLY",
            "UNSUPPORTED_DATASET_STATUS",
        )

        require(
            row["service_enabled"] is False,
            "SERVICE_ACTIVATION_BLOCKED",
        )

        require(
            row["target_schema"] == "dev_ingest",
            "UNAPPROVED_TARGET_SCHEMA",
        )

        return LoadSpec(
            **{
                **row,
                "primary_keys": tuple(primary_keys),
                "column_mapping": MappingProxyType(
                    dict(mapping)
                ),
            }
        )

    def get(self, dataset_id):

        if dataset_id not in self._specs:
            raise KeyError(
                f"UNKNOWN_DATASET: {dataset_id}"
            )

        return self._specs[dataset_id]

    def list(self):
        return tuple(sorted(self._specs))
