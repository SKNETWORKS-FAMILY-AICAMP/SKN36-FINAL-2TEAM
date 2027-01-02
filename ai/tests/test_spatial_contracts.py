"""Issue #235: synthetic contracts only, no DB/route API calls."""
import pytest
from pydantic import ValidationError

from app.core.config import load_model_settings
from app.schemas.recommendation.contexts import HousingContext, CommuteContext
from app.schemas.recommendation.shared import RecommendationToolResult, SpatialExecutionMode
from app.schemas.recommendation.spatial import (
    SPATIAL_TOOL_CONTRACTS, SelectCandidateRegionsInput, SelectCandidateRegionsOutput,
    GenerateRepresentativePointsInput, GenerateRepresentativePointsOutput,
    CalculateCommuteMetricsInput, CommuteMetrics, CommutePointResult, Point,
)

REGION = "1111051500"
OTHER = "1111053000"
CANDIDATE_INPUT = dict(target_scope="SEOUL", execution_mode="MARKET_COMPARISON", data_version="d1")
CANDIDATES = dict(candidate_region_ids=[REGION], candidate_count=1,
                  excluded_regions=[dict(region_id=OTHER, reason="DATA_UNAVAILABLE")],
                  scope_status="PARTIAL")
HOUSING = dict(housing_types=["ONE_ROOM"], desired_rent_won=600_000,
               max_deposit_won=10_000_000, min_area_sqm=None, max_area_sqm=None,
               housing_confirmed=True)
COMMUTE = dict(destination_name="테스트 목적지", destination_latitude=37.5,
               destination_longitude=127.0, desired_commute_minutes=25,
               max_commute_minutes=40, commute_confirmed=True)
POINTS = [
    dict(point_id="p1", point_no=1, latitude=37.5, longitude=127.0,
         weight=.6, source_trade_count=6),
    dict(point_id="p2", point_no=2, latitude=37.6, longitude=127.0,
         weight=.4, source_trade_count=4),
]
POINT_REQUEST = dict(region_id=REGION, housing_types=["ONE_ROOM"],
                     max_deposit_won=10_000_000, min_area_sqm=None, max_area_sqm=None,
                     desired_rent_won=None, execution_mode="MARKET_COMPARISON",
                     method_config={}, data_version="d1")
REP = dict(region_id=REGION, points=POINTS, matching_trade_count=10,
           point_status="OK", condition_key="market-conditions-v1",
           method_version="experimental-v1", warnings=[])
ROUTE_REQUEST = dict(region_id=REGION, points=POINTS,
                     destination=dict(latitude=37.5, longitude=127.0),
                     departure_local="08:30", routing_mode="transit",
                     network_version="n1")
OK_ROUTE = dict(point_id="p1", duration_minutes=20, fare_won=1500,
                transfer_count=1, route_status="OK")
FAILED_ROUTE = dict(point_id="p2", duration_minutes=None, fare_won=None,
                    transfer_count=None, route_status="NO_ROUTE")
METRICS = dict(region_id=REGION, point_results=[OK_ROUTE, FAILED_ROUTE],
               average_minutes=20, min_minutes=20, max_minutes=20,
               average_fare_won=1500, average_transfers=1, coverage_ratio=.6,
               commute_data_status="PARTIAL", network_version="n1")
META = dict(request_id="req", trace_id="trace", contract_version="3.1",
            model_version="m1", data_version="d1", formula_version=None)


@pytest.mark.parametrize("code,request_data,response_data", [
    ("S-T01", CANDIDATE_INPUT, CANDIDATES),
    ("S-T02", POINT_REQUEST, REP),
    ("S-T03", ROUTE_REQUEST, METRICS),
])
def test_three_contracts_schema_and_json_roundtrip(code, request_data, response_data):
    request_cls, response_cls = SPATIAL_TOOL_CONTRACTS[code]
    request = request_cls.model_validate(request_data)
    result = response_cls.model_validate(response_data)
    wrapper = RecommendationToolResult[response_cls].model_validate(
        dict(status="OK", data=response_data, warnings=[], error=None, meta=META)
    )
    assert request_cls.model_validate_json(request.model_dump_json()) == request
    assert response_cls.model_validate_json(result.model_dump_json()) == result
    assert type(wrapper).model_validate_json(wrapper.model_dump_json()) == wrapper
    assert request_cls.model_json_schema()["type"] == "object"
    assert response_cls.model_json_schema()["type"] == "object"


def test_exactly_three_spatial_contracts():
    assert set(SPATIAL_TOOL_CONTRACTS) == {"S-T01", "S-T02", "S-T03"}


@pytest.mark.parametrize("field,value", [
    ("preferred_region_ids", [REGION]),
    ("max_commute_minutes", 40),
    ("desired_rent_won", 600000),
    ("prefilter_enabled", True),
])
def test_initial_candidate_request_is_not_personalized_filter(field, value):
    with pytest.raises(ValidationError):
        SelectCandidateRegionsInput(**(CANDIDATE_INPUT | {field: value}))


def test_full_scope_can_return_427_ids_without_hardcoded_count():
    # Synthetic, not the real Seoul DB catalog.
    ids = [f"{1100000000 + i:010d}" for i in range(427)]
    result = SelectCandidateRegionsOutput(candidate_region_ids=ids,
        candidate_count=len(ids), excluded_regions=[], scope_status="COMPLETE")
    assert result.candidate_count == 427
    assert SelectCandidateRegionsOutput(**CANDIDATES).candidate_count == 1


@pytest.mark.parametrize("changes", [
    {"candidate_count":2},
    {"candidate_region_ids":["x"]},
    {"candidate_region_ids":[1111051500]},
    {"candidate_region_ids":[REGION,REGION],"candidate_count":2},
    {"excluded_regions":[{"region_id":REGION,"reason":"DATA_UNAVAILABLE"}]},
    {"excluded_regions":[{"region_id":OTHER,"reason":"x"},{"region_id":OTHER,"reason":"y"}]},
    {"excluded_regions":[{"region_id":OTHER}]},
    {"candidate_count":True},
])
def test_candidate_validation(changes):
    with pytest.raises(ValidationError):
        SelectCandidateRegionsOutput(**(CANDIDATES | changes))


def test_market_projection_drops_rent_only():
    housing = HousingContext(**HOUSING)
    market = GenerateRepresentativePointsInput.from_context(
        region_id=REGION, housing=housing, execution_mode=SpatialExecutionMode.MARKET_COMPARISON,
        method_config={}, data_version="d1")
    other_rent = HousingContext(**(HOUSING | {"desired_rent_won":900000}))
    next_market = GenerateRepresentativePointsInput.from_context(
        region_id=REGION, housing=other_rent, execution_mode=SpatialExecutionMode.MARKET_COMPARISON,
        method_config={}, data_version="d1")
    assert market == next_market
    assert market.desired_rent_won is None
    assert market.max_deposit_won == HOUSING["max_deposit_won"]
    recommendation = GenerateRepresentativePointsInput.from_context(
        region_id=REGION, housing=housing, execution_mode=SpatialExecutionMode.RECOMMENDATION,
        method_config={}, data_version="d1")
    assert recommendation.desired_rent_won == 600000


@pytest.mark.parametrize("changes", [
    {"desired_rent_won":0}, {"desired_rent_won":600000},
    {"housing_types":[]}, {"housing_types":["ONE_ROOM","ONE_ROOM"]},
    {"min_area_sqm":30,"max_area_sqm":20}, {"max_deposit_won":-1},
    {"region_id":"x"}, {"method_config":[]}, {"execution_mode":"UNKNOWN"},
    {"calculated_rent_limit_won":600000},
])
def test_representative_input_validation(changes):
    with pytest.raises(ValidationError):
        GenerateRepresentativePointsInput(**(POINT_REQUEST | changes))


@pytest.mark.parametrize("config", [
    {}, {"algorithm":"weighted_kmeans","k":3}, {"algorithm":"micro_cluster","micro_k":12},
    {"algorithm":"grid","cell_size_m":100},
])
def test_algorithm_independent_config(config):
    req = GenerateRepresentativePointsInput(**(POINT_REQUEST | {"method_config":config}))
    assert req.method_config == config


def test_zero_deposit_not_missing():
    assert GenerateRepresentativePointsInput(**(POINT_REQUEST | {"max_deposit_won":0})).max_deposit_won == 0


@pytest.mark.parametrize("changes", [
    {"latitude":91}, {"longitude":181}, {"latitude":float("nan")},
    {"source_trade_count":-1}, {"weight":1.01}, {"weight":-0.1},
    {"point_no":0}, {"point_id":""},
])
def test_point_validation(changes):
    with pytest.raises(ValidationError):
        Point(**(POINTS[0] | changes))


@pytest.mark.parametrize("points", [
    [], [POINTS[0]], [POINTS[0],POINTS[0] | {"weight":.4}],
    [POINTS[0],POINTS[1] | {"point_no":3}],
    [POINTS[0] | {"source_trade_count":11},POINTS[1]],
])
def test_representative_output_validation(points):
    with pytest.raises(ValidationError):
        GenerateRepresentativePointsOutput(**(REP | {"points":points}))


def test_variable_number_of_points_and_missing_counts():
    for n in (1, 3, 10):
        points = [dict(point_id=f"p{i}", point_no=i, latitude=37.5, longitude=127.0,
                       weight=1/n, source_trade_count=None) for i in range(1,n+1)]
        assert len(GenerateRepresentativePointsOutput(**(REP | {"points":points})).points) == n


def test_no_matching_data_not_success():
    val = GenerateRepresentativePointsOutput(**(REP | {
        "points":[], "point_status":"INSUFFICIENT", "matching_trade_count":0,
        "warnings":["NO_MATCHING_TRADE"]}))
    assert val.points == []
    with pytest.raises(ValidationError):
        GenerateRepresentativePointsOutput(**(REP | {"point_status":"UNKNOWN"}))


def test_point_response_matches_candidate_and_request():
    candidates = SelectCandidateRegionsOutput(**CANDIDATES)
    request = GenerateRepresentativePointsInput(**POINT_REQUEST)
    request.check_against_candidates(candidates)
    GenerateRepresentativePointsOutput(**REP).check_against(request)
    with pytest.raises(ValueError):
        GenerateRepresentativePointsInput(**(POINT_REQUEST | {"region_id":OTHER})).check_against_candidates(candidates)
    with pytest.raises(ValueError):
        GenerateRepresentativePointsOutput(**(REP | {"region_id":OTHER})).check_against(request)


def test_commute_projection_is_independent_of_user_time_limits():
    representative = GenerateRepresentativePointsOutput(**REP)
    settings = load_model_settings().commute
    def build(context):
        return CalculateCommuteMetricsInput.from_representative_points(
            representative=representative, commute=CommuteContext(**context),
            settings=settings, routing_mode="transit", network_version="n1")
    request = build(COMMUTE)
    assert request == build(COMMUTE | {"desired_commute_minutes":35,"max_commute_minutes":60})
    assert request.points == representative.points
    assert request.departure_local == settings.departure_local
    assert "max_commute_minutes" not in request.model_dump()


@pytest.mark.parametrize("changes", [
    {"departure_local":"25:00"}, {"departure_local":"8:30"}, {"points":[]},
    {"destination":{"latitude":100,"longitude":127.0}},
    {"max_transport_cost_won":5000}, {"max_transfers":3},
])
def test_routing_input_validation(changes):
    with pytest.raises(ValidationError):
        CalculateCommuteMetricsInput(**(ROUTE_REQUEST | changes))


def test_no_representative_points_cannot_route():
    rep = GenerateRepresentativePointsOutput(**(REP | {"points":[],"point_status":"INSUFFICIENT"}))
    with pytest.raises(ValueError,match="No representative"):
        CalculateCommuteMetricsInput.from_representative_points(
            representative=rep, commute=CommuteContext(**COMMUTE),
            settings=load_model_settings().commute, routing_mode="transit", network_version="n1")


def test_success_with_missing_fare_and_zero_values():
    assert CommutePointResult(**(OK_ROUTE | {"fare_won":None,"transfer_count":None})).fare_won is None
    assert CommutePointResult(**(OK_ROUTE | {"duration_minutes":0,"fare_won":0,"transfer_count":0})).duration_minutes == 0


@pytest.mark.parametrize("data", [
    OK_ROUTE | {"duration_minutes":None},
    FAILED_ROUTE | {"duration_minutes":0},
    FAILED_ROUTE | {"fare_won":0},
    FAILED_ROUTE | {"transfer_count":0},
    FAILED_ROUTE | {"fare_won":1000},
])
def test_route_status_validation(data):
    with pytest.raises(ValidationError):
        CommutePointResult(**data)


@pytest.mark.parametrize("changes", [
    {"coverage_ratio":1.1}, {"coverage_ratio":0}, {"commute_data_status":"OK"},
    {"commute_data_status":"UNKNOWN"}, {"average_minutes":None},
    {"min_minutes":21}, {"max_minutes":19},
    {"point_results":[OK_ROUTE,OK_ROUTE]},
    {"point_results":[FAILED_ROUTE]},
])
def test_metrics_validation(changes):
    with pytest.raises(ValidationError):
        CommuteMetrics(**(METRICS | changes))


def test_all_failed_keeps_null_and_zero_coverage():
    data = METRICS | dict(point_results=[FAILED_ROUTE | {"point_id":"p1"}, FAILED_ROUTE],
        coverage_ratio=0,commute_data_status="UNKNOWN",
        average_minutes=None,min_minutes=None,max_minutes=None,
        average_fare_won=None,average_transfers=None)
    result = CommuteMetrics(**data)
    result.check_against(CalculateCommuteMetricsInput(**ROUTE_REQUEST))
    assert result.average_minutes is None


def test_partial_response_keeps_missing_route_and_correct_coverage():
    value = CommuteMetrics(**METRICS)
    value.check_against(CalculateCommuteMetricsInput(**ROUTE_REQUEST))
    assert value.coverage_ratio == .6
    assert value.point_results[1].duration_minutes is None


@pytest.mark.parametrize("changes", [
    {"region_id":OTHER}, {"network_version":"n2"},
    {"point_results":[OK_ROUTE]},
    {"point_results":[OK_ROUTE,FAILED_ROUTE | {"point_id":"p3"}]},
    {"coverage_ratio":.7},
])
def test_commute_response_must_match_request(changes):
    with pytest.raises(ValueError):
        CommuteMetrics(**(METRICS | changes)).check_against(
            CalculateCommuteMetricsInput(**ROUTE_REQUEST))


@pytest.mark.parametrize("config", [
    {"desired_rent_won": 600000},
    {"sample_filter": {"calculated_rent_limit_won": 600000}},
    {"stages": [{"R_max": 600000}]},
])
def test_market_rejects_known_rent_filter_keys_in_config(config):
    with pytest.raises(ValidationError):
        GenerateRepresentativePointsInput(**(POINT_REQUEST | {"method_config":config}))
