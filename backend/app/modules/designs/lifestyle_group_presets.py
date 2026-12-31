from csv import DictReader
from decimal import Decimal
from pathlib import Path

from .weights import _normalize_group


LIFESTYLE_TYPES = (
    "growth", "health", "convenience", "leisure", "food",
    "pet", "vehicle", "balanced", "home", "rest",
)


def _load_group_presets() -> dict[str, dict[str, float]]:
    path = Path(__file__).with_name("lifestyle_infra_weights.csv")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = {row.pop("lifestyle_type_code"): row for row in DictReader(stream)}
    return {
        kind: _normalize_group({group: Decimal(value) for group, value in rows[f"TYPE_{index:02}"].items()})
        for index, kind in enumerate(LIFESTYLE_TYPES, start=1)
    }


LIFESTYLE_GROUP_PRESETS = _load_group_presets()
