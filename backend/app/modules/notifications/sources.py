from datetime import date
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, ValidationError

from ..designs.schemas import DesignInput


class PriceSnapshot(DesignInput):
    version: Annotated[str, Field(min_length=1, max_length=120)]
    admin_dong_id: str
    housing_types: list[str]
    period_days: Annotated[int, Field(gt=0)]
    previous: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    current: Annotated[float, Field(gt=0, allow_inf_nan=False)]
    previous_samples: Annotated[int, Field(ge=0)]
    current_samples: Annotated[int, Field(ge=0)]


class PolicySnapshot(DesignInput):
    policy_id: str
    version: Annotated[str, Field(min_length=1, max_length=120)]
    deadline: date
    status: Literal["OPEN", "UPCOMING", "CLOSED", "ALWAYS_OPEN", "UNKNOWN"]


class Sources(DesignInput):
    period_days: Annotated[int, Field(gt=0)] | None = None
    min_samples: Annotated[int, Field(gt=0)] | None = None
    direction: Literal["UP", "DOWN", "EITHER"] | None = None
    prices: list[PriceSnapshot] = Field(default_factory=list)
    policies: list[PolicySnapshot] = Field(default_factory=list)

    def price(self, source: dict) -> PriceSnapshot | None:
        if self.period_days is None or self.min_samples is None or self.direction is None:
            return None
        matches = [row for row in self.prices if row.admin_dong_id == source["admin_dong_id"]
                   and set(row.housing_types) == set(source["housing_types"])
                   and row.period_days == self.period_days
                   and min(row.previous_samples, row.current_samples) >= self.min_samples]
        return matches[0] if len(matches) == 1 else None

    def policy(self, policy_id: str) -> PolicySnapshot | None:
        matches = [row for row in self.policies if row.policy_id == policy_id]
        return matches[0] if len(matches) == 1 else None


def load_sources(path: str) -> Sources:
    if path:
        try:
            return Sources.model_validate_json(Path(path).read_bytes())
        except (OSError, ValidationError):
            pass
    return Sources()
