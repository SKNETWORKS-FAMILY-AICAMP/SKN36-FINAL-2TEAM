from typing import Self

from pydantic import Field, model_validator

from app.core.types import (
    Won,
    Latitude,
    Longitude,
    AreaSquareMeters,
    PositiveMinutes,
)
from app.schemas.common import BaseSchema


class Coordinate(BaseSchema):
    latitude: Latitude
    longitude: Longitude


class FinalConditions(BaseSchema):
    R_max: Won
    D_max: Won

    housing_types: list[str] = Field(min_length=1)

    area_min: AreaSquareMeters | None
    area_max: AreaSquareMeters | None

    destination: Coordinate
    max_commute_minutes: PositiveMinutes
    departure_local: str

    prioritize_affordability: bool
    revision_id: str

    @model_validator(mode="after")
    def validate_area_range(self) -> Self:
        if self.area_min is not None and self.area_max is not None:
            if self.area_min > self.area_max:
                raise ValueError(
                    "area_min must not exceed area_max"
                )

        return self