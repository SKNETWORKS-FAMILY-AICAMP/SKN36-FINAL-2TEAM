"""Issue #235: algorithm-independent spatial DTOs; no IO or clustering."""
from math import isclose
from typing import Annotated, Self

from pydantic import AfterValidator, Field, JsonValue, model_validator
from app.core.types import AdminDongId, AreaSquareMeters, Count, Latitude, Longitude, Minutes, Weight, Won
from app.schemas.common import BaseSchema
from app.schemas.conditions import Coordinate
from app.schemas.settings import CommuteSettings
from .contexts import HousingContext, CommuteContext
from .shared import (
    DataStatus, JsonObject, NonnegativeNumber, PointStatus, PositiveInt,
    ScopeStatus, SpatialExecutionMode, Text, check_area,
)

# 대표점
class Point(BaseSchema):
    point_id: Text #대표점 ID
    point_no: PositiveInt # 1부터 부여되는 대표점 번호
    latitude: Latitude
    longitude: Longitude
    weight: Weight # , 각 대표점이 행정동 내 유효 거래 분포에서 차지하는 비중 + 거래 중요도 반영
    source_trade_count: Count | None


def check_points(points: list[Point]) -> list[Point]:
    if len({p.point_id for p in points}) != len(points):
        raise ValueError("Point ids must be unique")
    if {p.point_no for p in points} != set(range(1, len(points) + 1)):
        raise ValueError("Point numbers must be unique and consecutive from 1")
    if points and not isclose(sum(p.weight for p in points), 1, rel_tol=0, abs_tol=1e-6):
        raise ValueError("Point weights must sum to 1")
    return points


Points = Annotated[list[Point], AfterValidator(check_points)]
NonemptyPoints = Annotated[list[Point], Field(min_length=1), AfterValidator(check_points)]


class SelectCandidateRegionsInput(BaseSchema):
    target_scope: Text # MVP: SEOUL
    execution_mode: SpatialExecutionMode # Market Comparison or Recommendation
    data_version: Text


class ExcludedRegion(BaseSchema):
    """Internal exclusion record; reason codes can be refined with Backend."""
    region_id: AdminDongId
    reason: Text

# S-T01 Tool의 실행 결과 정릐
class SelectCandidateRegionsOutput(BaseSchema):
    candidate_region_ids: list[AdminDongId]
    candidate_count: Count
    excluded_regions: list[ExcludedRegion]
    scope_status: ScopeStatus

    @model_validator(mode="after")
    def validate_count(self) -> Self:
        if self.candidate_count != len(self.candidate_region_ids):
            raise ValueError("Candidate count must equal list length")
        if len(self.candidate_region_ids) != len(set(self.candidate_region_ids)):
            raise ValueError("Candidate regions must be unique")
        excluded = [r.region_id for r in self.excluded_regions]
        if len(excluded) != len(set(excluded)):
            raise ValueError("Excluded regions must be unique")
        if set(excluded) & set(self.candidate_region_ids):
            raise ValueError("Candidate and excluded regions must be disjoint")
        return self


# Defensive guard for known rent-cap field names. Only server-approved algorithm
# settings may be passed; the engine must still enforce market sampling policy.
_MARKET_FORBIDDEN_CONFIG_KEYS = {
    "desired_rent_won", "calculated_rent_limit_won", "max_monthly_rent",
    "max_monthly_rent_won", "R_max", "desired_monthly_rent",
}


def _contains_rent_limit(value: JsonValue) -> bool:
    if isinstance(value, dict):
        return bool(_MARKET_FORBIDDEN_CONFIG_KEYS.intersection(value)) or any(
            _contains_rent_limit(item) for item in value.values()
        )
    if isinstance(value, list):
        return any(_contains_rent_limit(item) for item in value)
    return False


class GenerateRepresentativePointsInput(BaseSchema):
    region_id: AdminDongId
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
        if len(set(self.housing_types)) != len(self.housing_types):
            raise ValueError("Housing types must be unique")
        if self.execution_mode == SpatialExecutionMode.MARKET_COMPARISON:
            if self.desired_rent_won is not None or _contains_rent_limit(self.method_config):
                raise ValueError("Market comparison representative points must not use rent limits")
        return self

    @classmethod
    def from_context(
        cls, *, region_id: AdminDongId, housing: HousingContext,
        execution_mode: SpatialExecutionMode, method_config: JsonObject,
        data_version: Text,
    ) -> Self:
        """Project only permitted housing fields; market requests never include rent."""
        mode = SpatialExecutionMode(execution_mode)
        return cls(
            region_id=region_id, housing_types=housing.housing_types,
            max_deposit_won=housing.max_deposit_won,
            min_area_sqm=housing.min_area_sqm, max_area_sqm=housing.max_area_sqm,
            desired_rent_won=(housing.desired_rent_won
                              if mode == SpatialExecutionMode.RECOMMENDATION else None),
            execution_mode=mode, method_config=method_config, data_version=data_version,
        )

    def check_against_candidates(self, candidates: SelectCandidateRegionsOutput) -> None:
        if self.region_id not in candidates.candidate_region_ids:
            raise ValueError("Representative region must belong to the candidate list")


class GenerateRepresentativePointsOutput(BaseSchema):
    region_id: AdminDongId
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
        if self.point_status == PointStatus.UNKNOWN and self.points:
            raise ValueError("Unknown representative result must not contain points")
        if any(p.source_trade_count is not None and
               p.source_trade_count > self.matching_trade_count for p in self.points):
            raise ValueError("Point source count exceeds matching trade count")
        return self

    def check_against(self, request: GenerateRepresentativePointsInput) -> None:
        if self.region_id != request.region_id:
            raise ValueError("Representative response region does not match request")


# S-T03 Input Schema
class CalculateCommuteMetricsInput(BaseSchema):
    region_id: AdminDongId # 통근 분석을 수행할 행정동의 식별 코드
    points: NonemptyPoints # 개인화된 대표점 목록
    destination: Coordinate
    # 출발 시각: Supplied by internal CommuteSettings; never collected from the user.
    departure_local: Annotated[Text, Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")] 
    routing_mode: Text # transit
    network_version: Text # 교통 네트워크 버전
    fare_rule_version: Text | None = None

    @classmethod
    def from_settings(
        cls, *, region_id: AdminDongId, points: NonemptyPoints, destination: Coordinate,
        settings: CommuteSettings, routing_mode: Text, network_version: Text,
        fare_rule_version: Text | None = None,
    ) -> Self:
        """Build the internal routing request using the configured departure."""
        return cls(
            region_id=region_id, points=points, destination=destination,
            departure_local=settings.departure_local, routing_mode=routing_mode,
            network_version=network_version, fare_rule_version=fare_rule_version,
        )

    @classmethod
    def from_representative_points(
        cls, *, representative: GenerateRepresentativePointsOutput,
        commute: CommuteContext, settings: CommuteSettings,
        routing_mode: Text, network_version: Text, fare_rule_version: Text | None = None,
    ) -> Self:
        """Reuse exactly the returned points; do not use commute limits as route inputs."""
        if not representative.points:
            raise ValueError("No representative points available for routing")
        if commute.destination_latitude is None or commute.destination_longitude is None:
            raise ValueError("Destination coordinates are required for routing")
        return cls.from_settings(
            region_id=representative.region_id, points=representative.points,
            destination=Coordinate(latitude=commute.destination_latitude,
                                   longitude=commute.destination_longitude),
            settings=settings, routing_mode=routing_mode,
            network_version=network_version, fare_rule_version=fare_rule_version,
        )


# commute point별 통근 시간
class CommutePointResult(BaseSchema):
    point_id: Text
    duration_minutes: Minutes | None
    fare_won: Won | None
    transfer_count: Count | None
    route_status: Text

    @model_validator(mode="after")
    def validate_route(self) -> Self:
        # OK is the current internal success code; provider codes are mapped by adapters.
        if self.route_status == "OK":
            if self.duration_minutes is None:
                raise ValueError("Successful route requires duration")
        elif any(x is not None for x in (self.duration_minutes, self.fare_won, self.transfer_count)):
            raise ValueError("Failed or unevaluated route metrics must be null")
        return self

# 대표점별 결과와 행정동 전체의 특성을 통합
class CommuteMetrics(BaseSchema):
    region_id: AdminDongId
    point_results: list[CommutePointResult]
    average_minutes: Minutes | None # 통근시간 (가중) 평균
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
        valid = [r for r in self.point_results if r.route_status == "OK"]
        if not valid:
            if self.coverage_ratio != 0 or self.commute_data_status != DataStatus.UNKNOWN:
                raise ValueError("No valid routes require zero coverage and UNKNOWN status")
            if any(x is not None for x in (
                self.average_minutes, self.min_minutes, self.max_minutes,
                self.average_fare_won, self.average_transfers,
            )):
                raise ValueError("No valid routes require null aggregates")
        if self.commute_data_status == DataStatus.OK and not isclose(
            self.coverage_ratio, 1, rel_tol=0, abs_tol=1e-6
        ):
            raise ValueError("OK commute status requires complete route coverage")
        if self.coverage_ratio == 0:
            if self.commute_data_status != DataStatus.UNKNOWN:
                raise ValueError("Zero route coverage requires UNKNOWN status")
            if any(x is not None for x in (
                self.average_minutes, self.min_minutes, self.max_minutes,
                self.average_fare_won, self.average_transfers,
            )):
                raise ValueError("Zero route coverage requires null aggregates")
        if self.coverage_ratio > 0 and self.commute_data_status == DataStatus.UNKNOWN:
            raise ValueError("Positive route coverage cannot be UNKNOWN")
        if self.coverage_ratio > 0 and any(x is None for x in (
                self.average_minutes, self.min_minutes, self.max_minutes)):
            raise ValueError("Positive route coverage requires time aggregates")
        return self

    def check_against(self, request: CalculateCommuteMetricsInput) -> None:
        """Validate the request/response reference contract, not the scoring formula."""
        if self.region_id != request.region_id:
            raise ValueError("Commute response region does not match request")
        if self.network_version != request.network_version:
            raise ValueError("Commute network version does not match request")
        weights = {p.point_id: p.weight for p in request.points}
        if set(weights) != {r.point_id for r in self.point_results}:
            raise ValueError("Commute response must account for every requested point exactly once")
        covered = sum(weights[r.point_id] for r in self.point_results if r.route_status == "OK")
        if not isclose(self.coverage_ratio, covered, rel_tol=0, abs_tol=1e-6):
            raise ValueError("Commute coverage must equal successful point weights")


# Only these three public contracts belong to Issue #235.
SPATIAL_TOOL_CONTRACTS = {
    "S-T01": (SelectCandidateRegionsInput, SelectCandidateRegionsOutput),
    "S-T02": (GenerateRepresentativePointsInput, GenerateRepresentativePointsOutput),
    "S-T03": (CalculateCommuteMetricsInput, CommuteMetrics),
}
