"""시장 비교와 추천이 함께 사용하는 공간 분석 DTO."""
from math import isclose
from typing import Annotated, Self

from pydantic import AfterValidator, Field, model_validator
from app.core.types import AreaSquareMeters, Count, Latitude, Longitude, Minutes, Weight, Won
from app.schemas.common import BaseSchema
from app.schemas.conditions import Coordinate
from app.schemas.settings import CommuteSettings
from .shared import (
    DataStatus, JsonObject, NonnegativeNumber, PointStatus, PositiveInt, RegionId,
    ScopeStatus, SpatialExecutionMode, Text, check_area,
)


class Point(BaseSchema):
    point_id: Text
    point_no: PositiveInt
    latitude: Latitude
    longitude: Longitude
    weight: Weight
    source_trade_count: Count | None


def check_points(points: list[Point]) -> list[Point]:
    if len({p.point_id for p in points}) != len(points):
        raise ValueError("Point ids must be unique")
    if len({p.point_no for p in points}) != len(points):
        raise ValueError("Point numbers must be unique")
    if points and not isclose(sum(p.weight for p in points), 1, rel_tol=0, abs_tol=1e-6):
        raise ValueError("Point weights must sum to 1")
    return points


Points = Annotated[list[Point], AfterValidator(check_points)]
NonemptyPoints = Annotated[list[Point], Field(min_length=1), AfterValidator(check_points)]


class SelectCandidateRegionsInput(BaseSchema):
    target_scope: Text
    execution_mode: SpatialExecutionMode
    data_version: Text


class SelectCandidateRegionsOutput(BaseSchema):
    candidate_region_ids: list[RegionId]
    candidate_count: Count
    excluded_regions: list[JsonObject]
    scope_status: ScopeStatus

    @model_validator(mode="after")
    def validate_count(self) -> Self:
        if self.candidate_count != len(self.candidate_region_ids):
            raise ValueError("Candidate count must equal list length")
        if len(self.candidate_region_ids) != len(set(self.candidate_region_ids)):
            raise ValueError("Candidate regions must be unique")
        return self


class GenerateRepresentativePointsInput(BaseSchema):
    region_id: RegionId
    housing_types: Annotated[list[Text], Field(min_length=1)]
    max_deposit_won: Won | None = None
    min_area_sqm: AreaSquareMeters | None
    max_area_sqm: AreaSquareMeters | None
    desired_rent_won: Won | None = None
    execution_mode: SpatialExecutionMode
    method_config: JsonObject
    data_version: Text

    @model_validator(mode="after")
    def validate_mode(self) -> Self:
        check_area(self.min_area_sqm, self.max_area_sqm)
        if self.execution_mode == SpatialExecutionMode.MARKET_COMPARISON and self.desired_rent_won is not None:
            raise ValueError("Market comparison representative points must not use rent limits")
        return self


class GenerateRepresentativePointsOutput(BaseSchema):
    region_id: RegionId
    points: Points
    matching_trade_count: Count
    point_status: PointStatus
    condition_key: Text
    method_version: Text
    warnings: list[Text]

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        if self.point_status == PointStatus.OK and not self.points:
            raise ValueError("OK representative points require a nonempty list")
        return self


class CalculateCommuteMetricsInput(BaseSchema):
    region_id: RegionId
    points: NonemptyPoints
    destination: Coordinate
    # Supplied by internal CommuteSettings; never collected from the user.
    departure_local: Annotated[Text, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")]
    routing_mode: Text
    network_version: Text
    fare_rule_version: Text | None = None

    @classmethod
    def from_settings(
        cls, *, region_id: RegionId, points: NonemptyPoints, destination: Coordinate,
        settings: CommuteSettings, routing_mode: Text, network_version: Text,
        fare_rule_version: Text | None = None,
    ) -> Self:
        """Build the internal routing request using the configured departure."""
        return cls(
            region_id=region_id, points=points, destination=destination,
            departure_local=settings.departure_local, routing_mode=routing_mode,
            network_version=network_version, fare_rule_version=fare_rule_version,
        )


class CommutePointResult(BaseSchema):
    point_id: Text
    duration_minutes: Minutes | None
    fare_won: Won | None
    transfer_count: Count | None
    route_status: Text


class CommuteMetrics(BaseSchema):
    region_id: RegionId
    point_results: list[CommutePointResult]
    average_minutes: Minutes | None
    min_minutes: Minutes | None
    max_minutes: Minutes | None
    average_fare_won: NonnegativeNumber | None
    average_transfers: NonnegativeNumber | None
    coverage_ratio: Weight
    commute_data_status: DataStatus
    network_version: Text

    @model_validator(mode="after")
    def validate_metrics(self) -> Self:
        ids = [r.point_id for r in self.point_results]
        if len(ids) != len(set(ids)):
            raise ValueError("Commute point ids must be unique")
        values = [x for x in (self.min_minutes, self.average_minutes, self.max_minutes) if x is not None]
        if values != sorted(values):
            raise ValueError("Commute min, average, max must be ordered")
        return self
