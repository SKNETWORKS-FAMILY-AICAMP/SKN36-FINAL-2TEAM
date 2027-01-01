from math import ceil
from typing import Annotated, Literal

from pydantic import Field, model_validator

from ...api.errors import ApiError
from ...integrations.model_http import ModelHttpClient
from ...integrations.model_tool import RecommendationToolResult
from ..designs.schemas import DesignInput, Won
from ..market_comparison.commute_provider import CommuteEvaluation
from ..market_comparison.schemas import MarketCoordinate, MarketScope
from .spatial_contract import WGS84Coordinate


Mode = Literal["MARKET_COMPARISON", "RECOMMENDATION"]
Metric = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Ratio = Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
Code = Annotated[str, Field(min_length=1, max_length=160)]


class SpatialContext(DesignInput):
    target_scope: Literal["SEOUL"] = "SEOUL"
    preferred_region_ids: list[str] = Field(default_factory=list)
    eligible_region_ids: list[str] = Field(max_length=500)
    execution_mode: Mode
    data_version: Code


class SpatialRegionSet(DesignInput):
    candidate_region_ids: list[str] = Field(max_length=500)
    candidate_count: int
    excluded_regions: list[dict]
    scope_status: Literal["COMPLETE", "PARTIAL", "UNKNOWN"]


class RepresentativeRequest(DesignInput):
    region_id: Code
    housing_types: list[str]
    max_deposit_won: Won
    min_area_sqm: float | None
    max_area_sqm: float | None
    desired_rent_won: Won | None = None
    execution_mode: Mode
    data_version: Code
    method_config: dict[str, str]

    @model_validator(mode="after")
    def market_sample(self):
        if self.execution_mode == "MARKET_COMPARISON" and self.desired_rent_won is not None:
            raise ValueError("Market samples must not be limited by rent")
        return self


class Point(DesignInput):
    point_id: Code
    point_no: Annotated[int, Field(ge=1)]
    latitude: Annotated[float, Field(ge=-90, le=90)]
    longitude: Annotated[float, Field(ge=-180, le=180)]
    weight: Ratio
    source_trade_count: Annotated[int, Field(ge=0)] | None


class Representatives(DesignInput):
    region_id: Code
    points: list[Point] = Field(max_length=30)
    matching_trade_count: Annotated[int, Field(ge=0)]
    point_status: Literal["OK", "INSUFFICIENT", "UNKNOWN"]
    condition_key: Code
    method_version: Code
    warnings: list[str]


class CommuteRequest(DesignInput):
    region_id: Code
    points: list[Point]
    destination: WGS84Coordinate
    departure_local: Code
    routing_mode: Code
    network_version: Code
    fare_rule_version: Code | None = None


class PointMetrics(DesignInput):
    point_id: Code
    duration_minutes: Metric | None
    fare_won: Won | None
    transfer_count: Annotated[int, Field(ge=0)] | None
    route_status: Code


class CommuteMetrics(DesignInput):
    region_id: Code
    point_results: list[PointMetrics] = Field(max_length=30)
    average_minutes: Metric | None
    min_minutes: Metric | None
    max_minutes: Metric | None
    average_fare_won: Metric | None
    average_transfers: Metric | None
    coverage_ratio: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
    commute_data_status: Literal["OK", "PARTIAL", "UNKNOWN"]
    network_version: Code


class SharedSpatialTools:
    def __init__(self, candidates: ModelHttpClient, representatives: ModelHttpClient, commute: ModelHttpClient):
        self.candidates = candidates
        self.representatives = representatives
        self.commute = commute

    @staticmethod
    def _request(client, payload, result_type):
        result = client.post(payload, RecommendationToolResult[result_type], exclude_unset=True,
                             contract_headers={"X-Contract-Version": "3.0"})
        version = getattr(payload, "data_version", None)
        returned_version = (result.meta or {}).get("data_version")
        if version is not None and returned_version is not None and returned_version != version:
            raise ApiError(502, "SPATIAL_VERSION_MISMATCH", "공간 Tool의 데이터 판본이 요청과 다릅니다.")
        if result.status in {"OK", "PARTIAL"} and result.data is not None and result.error is None:
            return result.data
        if result.status == "NO_DATA" and result.error is None and result.data is None:
            return None
        raise ApiError(502, "INVALID_SPATIAL_RESPONSE", "공용 공간 Tool 응답을 확인할 수 없습니다.")

    def evaluate(self, context: SpatialContext, scope: MarketScope, *, departure_local: str, routing_mode: str,
                 network_version: str, representative_method_version: str, fare_rule_version: str | None = None,
                 desired_rent_won: int | None = None) -> dict[str, tuple[Representatives, CommuteMetrics] | None]:
        if scope.destination is None:
            raise ApiError(422, "DESTINATION_REQUIRED", "통근 목적지 좌표를 확인해 주세요.")
        eligible = dict.fromkeys(context.eligible_region_ids)
        for region_id in self._candidate_ids(context):
            request = RepresentativeRequest(
                region_id=region_id, housing_types=scope.housing_types, max_deposit_won=scope.max_deposit_won,
                min_area_sqm=scope.min_area_m2, max_area_sqm=scope.max_area_m2,
                execution_mode=context.execution_mode, data_version=context.data_version,
                method_config={"method_version": representative_method_version},
                **({"desired_rent_won": desired_rent_won} if context.execution_mode == "RECOMMENDATION" else {}),
            )
            eligible[region_id] = self._evaluate_region(request, scope.destination, departure_local=departure_local,
                                                       routing_mode=routing_mode, network_version=network_version,
                                                       fare_rule_version=fare_rule_version)
        return eligible

    def _candidate_ids(self, context: SpatialContext) -> list[str]:
        candidates = self._request(self.candidates, context, SpatialRegionSet)
        if candidates is None:
            return []
        ids = candidates.candidate_region_ids
        if (len(set(ids)) != len(ids) or len(ids) != candidates.candidate_count
                or set(ids).difference(context.eligible_region_ids)):
            raise ApiError(502, "INVALID_SPATIAL_RESPONSE", "공용 Tool 후보 지역이 검색 범위를 벗어났습니다.")
        return ids

    def _evaluate_region(self, request: RepresentativeRequest, destination: MarketCoordinate, *, departure_local: str,
                         routing_mode: str, network_version: str, fare_rule_version: str | None
                         ) -> tuple[Representatives, CommuteMetrics] | None:
        points = self._request(self.representatives, request, Representatives)
        if points is None or points.point_status != "OK":
            return None
        self._validate_points(points, request.region_id, request.method_config["method_version"])
        routes = self._request(self.commute, CommuteRequest(
            region_id=request.region_id, points=points.points,
            destination=WGS84Coordinate(latitude=destination.lat, longitude=destination.lon),
            departure_local=departure_local, routing_mode=routing_mode, network_version=network_version,
            fare_rule_version=fare_rule_version,
        ), CommuteMetrics)
        if routes is None:
            return None
        self._validate_metrics(points, routes, network_version)
        return points, routes

    @staticmethod
    def _validate_points(points, region_id, method_version):
        if (points.region_id != region_id or points.method_version != method_version or not points.points
                or {point.point_no for point in points.points} != set(range(1, len(points.points)+1))
                or len({point.point_id for point in points.points}) != len(points.points)
                or abs(sum(point.weight for point in points.points)-1) > 0.000002):
            raise ApiError(502, "INVALID_SPATIAL_RESPONSE", "대표점 식별자, 가중치 또는 판본을 확인할 수 없습니다.")

    @staticmethod
    def _validate_metrics(points, routes, network_version):
        weights = {point.point_id: point.weight for point in points.points}
        metrics = {row.point_id: row for row in routes.point_results}
        if (routes.region_id != points.region_id or routes.network_version != network_version
                or weights.keys() != metrics.keys() or len(metrics) != len(routes.point_results)):
            raise ApiError(502, "INVALID_SPATIAL_RESPONSE", "통근 지표가 대표점 또는 판본과 일치하지 않습니다.")
        available = [row for row in metrics.values() if row.duration_minutes is not None]
        coverage = sum(weights[row.point_id] for row in available)
        average = sum(weights[row.point_id]*row.duration_minutes for row in available)/coverage if coverage else None
        limit = 0.000002
        if (abs(coverage-routes.coverage_ratio) > limit
                or (routes.commute_data_status == "OK" and len(available) != len(weights))
                or (average is None) != (routes.average_minutes is None)
                or (average is not None and abs(average-routes.average_minutes) > 0.01)):
            raise ApiError(502, "INVALID_SPATIAL_RESPONSE", "통근시간 집계와 경로 커버리지를 확인할 수 없습니다.")


class MarketSpatialProvider:
    def __init__(self, tools: SharedSpatialTools, *, departure_local: str, routing_mode: str,
                 network_version: str, representative_method_version: str):
        self.tools = tools
        self.departure_local = departure_local
        self.routing_mode = routing_mode
        self.network_version = network_version
        self.representative_method_version = representative_method_version

    def evaluate_scope(self, scope: MarketScope, dong_codes: tuple[str, ...], *, data_version: str) -> CommuteEvaluation:
        results = self.tools.evaluate(SpatialContext(eligible_region_ids=list(dong_codes), execution_mode="MARKET_COMPARISON",
                                                     data_version=data_version), scope, departure_local=self.departure_local,
                                      routing_mode=self.routing_mode, network_version=self.network_version,
                                      representative_method_version=self.representative_method_version)
        return CommuteEvaluation(minutes_by_dong={
            dong: ceil(result[1].average_minutes)
            if result and result[1].commute_data_status == "OK" and result[1].average_minutes is not None else None
            for dong, result in results.items()
        }, method_version=self.network_version, data_version=data_version)

    def recommendation_evidence(self, work: dict) -> dict:
        run, revision = work["run"], work["revision"]
        if run["representative_method_version"] != self.representative_method_version:
            raise ApiError(503, "SPATIAL_VERSION_MISMATCH", "대표점 산정 판본이 추천 판본과 다릅니다.")
        context = SpatialContext(eligible_region_ids=work["candidate_region_ids"], execution_mode="RECOMMENDATION",
                                 preferred_region_ids=revision.get("selected_dong_codes") or [],
                                 data_version=f"release:{run['release_id']}")
        scope = MarketScope(housing_types=revision["housing_types"], max_deposit_won=revision["max_deposit_won"],
                            min_area_m2=revision["area_min_m2"], max_area_m2=revision["area_max_m2"],
                            destination=MarketCoordinate(lat=revision["latitude"], lon=revision["longitude"]),
                            max_commute_minutes=revision["commute_limit_min"])
        results = self.tools.evaluate(context, scope, departure_local=run["commute_reference_time"],
                                      routing_mode=self.routing_mode, network_version=self.network_version,
                                      representative_method_version=self.representative_method_version)
        return {key: {"representatives": value[0].model_dump(mode="json"), "commute": value[1].model_dump(mode="json")}
                if value else None for key, value in results.items()}


def configured_spatial_provider(client, settings) -> MarketSpatialProvider | None:
    endpoints = (settings.spatial_candidates_endpoint, settings.spatial_points_endpoint, settings.spatial_commute_endpoint)
    versions = (settings.spatial_departure_local, settings.spatial_routing_mode, settings.spatial_network_version,
                settings.spatial_representative_method_version)
    if not all((*endpoints, *versions, settings.model_service_token)):
        return None
    tools = SharedSpatialTools(*(ModelHttpClient(client, url, settings.model_service_token,
                                                 timeout_seconds=settings.model_timeout_seconds) for url in endpoints))
    return MarketSpatialProvider(tools, departure_local=versions[0], routing_mode=versions[1],
                                 network_version=versions[2], representative_method_version=versions[3])
