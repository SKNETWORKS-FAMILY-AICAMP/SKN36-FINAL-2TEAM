from math import isclose
from typing import Self

from pydantic import Field, StrictBool, model_validator

from app.core.enums import AmenityGroup, LifestyleType
from app.core.types import Weight
from app.schemas.common import BaseSchema


# 현재 추천 실행 시 적용하는 고정 순위 규칙. 과거 스냅샷에는 소급 적용하지 않는다.
FIXED_RANK_WEIGHTS = (0.50, 0.30, 0.20)
WEIGHT_SUM_TOLERANCE = 1e-6


class Upper(BaseSchema):
    housing: Weight
    commute: Weight
    life: Weight

    @model_validator(mode="after")
    def validate_upper(self) -> Self:
        """세 항목에 고정 비중이 각각 한 번씩 배정되어야 한다."""
        if sorted((self.housing, self.commute, self.life), reverse=True) != list(
            FIXED_RANK_WEIGHTS
        ):
            raise ValueError("Upper weights must be a permutation of 0.50/0.30/0.20")
        return self


class WeightPresets(BaseSchema):
    preset_version: str
    weight_rule_version: str

    rank_weights: list[Weight] = Field(
        min_length=3,
        max_length=3,
    )

    group_presets: dict[
        LifestyleType,
        dict[AmenityGroup, Weight],
    ]

    @model_validator(mode="after")
    def validate_presets(self) -> Self:
        if tuple(self.rank_weights) != FIXED_RANK_WEIGHTS:
            raise ValueError("Rank weights must be exactly 0.50/0.30/0.20")

        if set(self.group_presets) != set(LifestyleType):
            raise ValueError(
                "All lifestyle types must be included"
            )

        for lifestyle, weights in self.group_presets.items():
            if set(weights) != set(AmenityGroup):
                raise ValueError(
                    f"{lifestyle}: missing amenity groups"
                )

            if not isclose(
                sum(weights.values()),
                1.0,
                rel_tol=0,
                abs_tol=WEIGHT_SUM_TOLERANCE,
            ):
                raise ValueError(
                    f"{lifestyle}: weights must sum to 1"
                )

        return self


class WeightSnapshot(BaseSchema):
    upper: Upper | None

    group_weights: dict[AmenityGroup, Weight] | None

    active_group_codes: list[AmenityGroup]

    ready: StrictBool

    weight_version: str
    catalog_version: str
    preset_version: str
    weight_rule_version: str
    revision_id: str

    @model_validator(mode="after")
    def validate_snapshot(self) -> Self:
        """현재 추천에 사용할 가중치 스냅샷의 구조를 확인한다."""
        groups = set(self.active_group_codes)
        if len(groups) != len(self.active_group_codes):
            raise ValueError("Active group codes must be unique")

        if self.ready:
            if self.upper is None or self.group_weights is None:
                raise ValueError("Ready weights require upper and group weights")
            if groups != set(AmenityGroup):
                raise ValueError("Ready weights require all seven amenity groups")

        if self.group_weights is not None:
            if set(self.group_weights) != set(AmenityGroup) or groups != set(
                self.group_weights
            ):
                raise ValueError("Group weights must match all seven active groups")
            if not isclose(
                sum(self.group_weights.values()),
                1.0,
                rel_tol=0,
                abs_tol=WEIGHT_SUM_TOLERANCE,
            ):
                raise ValueError("Group weights must sum to 1")

        # 실제 순위, 최종 유형, 카탈로그 및 프리셋 판본 대조는
        # 이후 가중치 생성/검증 함수에서 수행한다.
        return self
