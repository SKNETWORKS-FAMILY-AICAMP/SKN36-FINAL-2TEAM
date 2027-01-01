from typing import Annotated, Self

from pydantic import Field, model_validator

from app.schemas.common import BaseSchema


PositiveInteger = Annotated[
    int,
    Field(strict=True, gt=0),
]

PositiveNumber = Annotated[
    float,
    Field(strict=True, gt=0, allow_inf_nan=False),
]

CoverageRatio = Annotated[
    float,
    Field(strict=True, gt=0, le=1, allow_inf_nan=False),
]


class HousingSettings(BaseSchema):
    min_samples: PositiveInteger
    lookback_months: PositiveInteger

    expansion_radii_m: list[PositiveInteger] = Field(
        min_length=2,
        max_length=2,
    )

    min_within_dong_matches: PositiveInteger

    @model_validator(mode="after")
    def validate_expansion_radii(self) -> Self:
        if self.expansion_radii_m[0] >= self.expansion_radii_m[1]:
            raise ValueError(
                "Expansion radii must be increasing"
            )

        return self


class CommuteSettings(BaseSchema):
    penalty_coefficient: PositiveNumber
    min_route_coverage: CoverageRatio

    departure_local: str = Field(
        pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$"
    )


class InfrastructureSettings(BaseSchema):
    walking_speed_m_per_min: PositiveNumber

    full_score_minutes: PositiveNumber
    zero_score_minutes: PositiveNumber

    min_route_coverage: CoverageRatio

    @model_validator(mode="after")
    def validate_time_thresholds(self) -> Self:
        if self.full_score_minutes >= self.zero_score_minutes:
            raise ValueError(
                "Full-score time must be less than zero-score time"
            )

        return self


class MarketSettings(BaseSchema):
    lookback_months: PositiveInteger
    min_samples: PositiveInteger


class RankingSettings(BaseSchema):
    top_k: PositiveInteger


class ModelSettings(BaseSchema):
    formula_version: str

    housing: HousingSettings
    commute: CommuteSettings
    infrastructure: InfrastructureSettings
    market: MarketSettings
    ranking: RankingSettings