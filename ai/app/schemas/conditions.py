from typing import Self

from pydantic import Field, model_validator

from app.core.types import (
    Won,
    Latitude,
    Longitude,
    AreaSquareMeters,
    Minutes,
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
    desired_commute_minutes: Minutes | None = None
    # Internal routing time from CommuteSettings, not a user-entered condition.
    departure_local: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")

    prioritize_affordability: bool
    revision_id: str

    @model_validator(mode="after")
    def validate_area_range(self) -> Self:
        if self.area_min is not None and self.area_max is not None:
            if self.area_min > self.area_max:
                raise ValueError(
                    "area_min must not exceed area_max"
                )

        if (self.desired_commute_minutes is not None
                and self.desired_commute_minutes > self.max_commute_minutes):
            raise ValueError("Desired commute must not exceed maximum commute")
        return self
