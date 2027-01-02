"""#238: contract validation with mock scores, not the scoring/ranking engine."""
from collections import Counter
import pytest
from pydantic import ValidationError

from app.core.config import load_amenity_catalog, load_weight_presets
from app.core.enums import LifestyleType
from app.schemas.common import ToolResult
from app.schemas.recommendation.agents import RecommendationAgentInput
from app.schemas.recommendation.contexts import HousingContext, CommuteContext
from app.schemas.recommendation.results import (
    HousingScoreResult, CommuteScoreResult, FacilityScoreResult,
    RegionScore, RankedRegion, RecommendationResult,
)
from app.schemas.recommendation.spatial import (
    CommuteMetrics, GenerateRepresentativePointsOutput, SelectCandidateRegionsOutput,
)
from app.schemas.recommendation.tools import (
    TOOL_CONTRACTS, CalculateBudgetFitInput, CalculateCommuteScoreInput,
    CalculateFacilityScoreInput, RankRegionsInput, SuggestWeightsInput, SuggestWeightsOutput,
)

A = "1111051500"
B = "1111051600"
C = "1111051700"
D = "1111051800"
E = "1111051900"
PRESETS = load_weight_presets()
CATALOG = load_amenity_catalog()
GROUPS = PRESETS.group_presets[LifestyleType.HEALTH]
UPPER = dict(housing=.5, commute=.3, life=.2)
VERSIONS = dict(weight_rule_version=PRESETS.weight_rule_version, preset_version=PRESETS.preset_version,
                facility_catalog_version=CATALOG.catalog_version)
HOUSING = dict(housing_types=["ONE_ROOM"],desired_rent_won=700_000,max_deposit_won=10_000_000,
               min_area_sqm=15,max_area_sqm=40,housing_confirmed=True)
COMMUTE = dict(destination_name="test",destination_latitude=37.5,destination_longitude=127.,
               max_commute_minutes=40,commute_confirmed=True)
POINTS = [dict(point_id="p1",point_no=1,latitude=37.5,longitude=127.,weight=1.,source_trade_count=30)]
H = dict(region_id=A,housing_score=88,sample_count=30,matching_count=15,dong_sample_count=20,
         dong_matching_count=10,monthly_rent_q1_won=600_000,monthly_rent_q2_won=800_000,
         monthly_rent_q3_won=900_000,deposit_q2_won=9_000_000,sample_scope="DONG",
         within_budget=False,data_status="OK",price_sample_rent_filtered=False)
C_SCORE = dict(commute_score=80,average_commute_minutes=30,average_transport_cost_won=1500,
               commute_coverage_ratio=1,commute_condition_status="WITHIN",
               penalty_details={})
F = dict(facility_score=86,infra_group_scores={k:86 for k in GROUPS},
         facility_scores={k:86 for k in CATALOG.active_facility_codes},facility_details=[],
         coverage_by_facility={k:1 for k in CATALOG.active_facility_codes},weighted_contributions={},
         unavailable_facilities=[],data_status="OK")


def weight_request(**changes):
    return SuggestWeightsInput(**(dict(priority_order=["housing","commute","life"], final_lifestyle_type="health",
        priority_confirmed=True,lifestyle_confirmed=True) | VERSIONS | changes))


def weight_result(**changes):
    return SuggestWeightsOutput(**(dict(upper_weights=UPPER,infra_group_weights=GROUPS,facility_weights=None,
        is_valid=True,recommendation_ready=True,validation_errors=[],weight_version="w1") | VERSIONS | changes))


def agent(**changes):
    return RecommendationAgentInput(**(dict(confirmed_input_snapshot_id="snap1",housing_context=HOUSING,
        commute_context=COMMUTE,upper_weights=UPPER,infra_group_weights=GROUPS,final_lifestyle_type="health",
        low_cost_search_requested=False,data_version="d1") | changes))


def gate(**changes):
    return dict(current_snapshot_id="snap1",snapshot_confirmed=True,expected_weight_version="w1",
                weight_request=weight_request(),weight_result=weight_result(),presets=PRESETS,catalog=CATALOG) | changes


def budget_input(**changes):
    return CalculateBudgetFitInput(**(dict(region_id=A,as_of_date="2026-12-31",
        housing_score_config={},data_version="d1") | {k:v for k,v in HOUSING.items() if k!="housing_confirmed"} | changes))


def route(time=30, coverage=1, region=A):
    return CommuteMetrics(region_id=region,point_results=[dict(point_id="p1",
        duration_minutes=time,fare_won=1500 if time is not None else None,
        transfer_count=1 if time is not None else None,route_status="OK" if time is not None else "NO_ROUTE")],
        average_minutes=time,min_minutes=time,max_minutes=time,average_fare_won=1500 if time is not None else None,
        average_transfers=1 if time is not None else None,coverage_ratio=coverage,
        commute_data_status=("UNKNOWN" if time is None else "OK" if coverage==1 else "PARTIAL"),
        network_version="n1")


def commute_input(metrics=None,**changes):
    return CalculateCommuteScoreInput(**(dict(region_id=A,commute_metrics=metrics or route(),
        max_commute_minutes=40,commute_score_config={}) | changes))


def facility_input(**changes):
    return CalculateFacilityScoreInput(**(dict(region_id=A,points=POINTS,infra_group_weights=GROUPS,
        facility_weights=None,active_facility_codes=CATALOG.active_facility_codes,
        facility_score_config={},facility_data_version="f1",facility_catalog_version=CATALOG.catalog_version) | changes))


def region(region_id=A, **changes):
    return RegionScore(**(dict(region_id=region_id,region_name=region_id,total_score=85.2,
        scores=dict(housing=88,commute=80,life=86),upper_weights=UPPER,within_budget=False,
        commute_condition_status="WITHIN",monthly_rent_q2_won=800_000,sample_count=30,
        sample_scope="DONG",price_sample_rent_filtered=False) | changes))


def ranked(item, position):
    return RankedRegion(**item.model_dump(),rank=position)


def price(item):
    return {key:getattr(item,key) for key in ("region_id","region_name","monthly_rent_q2_won",
                "sample_count","sample_scope","within_budget","total_score")}


def pair():
    a=region()
    b=region(B,total_score=80,scores=dict(housing=80,commute=80,life=80),
             within_budget=True,monthly_rent_q2_won=600_000)
    return a,b


def rank_input(items,**changes):
    return RankRegionsInput(**(dict(region_scores=items,upper_weights=UPPER,low_cost_search_requested=False,
        ranking_config={},limit=3,weight_version="w1",formula_version="v1") | changes))


def recommendation(a,b,**changes):
    one,two=ranked(a,1),ranked(b,2)
    return RecommendationResult(**(dict(default_list=[one,two],within_budget_list=[two],
        low_cost_list=None,ranked_all=[one,two],unscored_regions=[],excluded_regions=[]) | changes))


def test_agent_from_verified_weights():
    req=RecommendationAgentInput.from_confirmed_weights(confirmed_input_snapshot_id="snap1",
        housing=HousingContext(**HOUSING),commute=CommuteContext(**COMMUTE),low_cost_search_requested=False,
        data_version="d1",**gate())
    assert req==agent()
    req.check_ready(**gate())


@pytest.mark.parametrize("changes", [dict(current_snapshot_id="old"),dict(snapshot_confirmed=False),
    dict(expected_weight_version="old"),dict(weight_request=weight_request(priority_confirmed=False)),
    dict(weight_request=weight_request(final_lifestyle_type="growth")),
    dict(weight_result=weight_result(weight_version="other"))])
def test_r3_stale_or_unconfirmed_weights_blocked(changes):
    with pytest.raises(ValueError):
        agent().check_ready(**gate(**changes))


def test_r3_blocked_weights():
    bad=weight_result(is_valid=False,recommendation_ready=False,validation_errors=["bad"],
                      weight_version=None,upper_weights=None,infra_group_weights=None)
    with pytest.raises(ValueError):
        agent().check_ready(**gate(weight_result=bad))


@pytest.mark.parametrize("changes",[dict(final_lifestyle_type="growth"),
    dict(upper_weights=dict(housing=.3,commute=.5,life=.2)),
    dict(infra_group_weights=PRESETS.group_presets[LifestyleType.GROWTH])])
def test_agent_weights_must_match_r2(changes):
    with pytest.raises(ValueError):
        agent(**changes).check_ready(**gate())


def test_agent_input_requires_final_conditions():
    with pytest.raises(ValidationError):
        agent(housing_context=HOUSING | {"housing_confirmed":False})
    with pytest.raises(ValidationError):
        agent(commute_context=COMMUTE | {"commute_confirmed":False})


def test_ranking_request_consistency():
    req=rank_input(list(pair()))
    agent().check_rank_request(req,expected_weight_version="w1")
    for changes in [dict(weight_version="old"),dict(low_cost_search_requested=True)]:
        with pytest.raises(ValueError):
            agent().check_rank_request(rank_input(list(pair()),**changes),expected_weight_version="w1")


def test_housing_context_projection_uses_selected_rent_not_calculated_cap():
    req=CalculateBudgetFitInput.from_context(housing=HousingContext(**HOUSING),region_id=A,
        as_of_date="2026-12-31",housing_score_config={},data_version="d1")
    assert req==budget_input()
    assert req.desired_rent_won==700_000
    req.check_result(HousingScoreResult(**H))


@pytest.mark.parametrize("changes",[dict(region_id="bad"),dict(housing_types=["ONE_ROOM","ONE_ROOM"]),
    dict(housing_types=[]),dict(desired_rent_won=-1),dict(desired_rent_won="700000"),
    dict(min_area_sqm=50)])
def test_invalid_housing_request(changes):
    with pytest.raises(ValidationError):
        budget_input(**changes)


@pytest.mark.parametrize("changes",[dict(matching_count=31),dict(dong_matching_count=21),
    dict(sample_count=0,matching_count=0),dict(monthly_rent_q1_won=900_001),
    dict(housing_score=101),dict(data_status="UNKNOWN"),dict(sample_scope=None)])
def test_housing_result_invalid(changes):
    with pytest.raises(ValidationError):
        HousingScoreResult(**(H|changes))


def test_housing_no_data_null_not_zero():
    result=HousingScoreResult(**(H|dict(housing_score=None,sample_count=0,matching_count=0,
        dong_sample_count=0,dong_matching_count=0,monthly_rent_q1_won=None,monthly_rent_q2_won=None,
        monthly_rent_q3_won=None,deposit_q2_won=None,sample_scope=None,within_budget=None,
        data_status="UNKNOWN",price_sample_rent_filtered=None)))
    budget_input().check_result(result)
    with pytest.raises(ValueError):
        budget_input(region_id=B).check_result(result)


def test_commute_context_reuses_metrics_when_limit_changes():
    context=CommuteContext(**COMMUTE)
    req=CalculateCommuteScoreInput.from_context(commute=context,metrics=route(),commute_score_config={})
    other=CalculateCommuteScoreInput.from_context(commute=CommuteContext(**(COMMUTE|dict(max_commute_minutes=35))),
            metrics=route(),commute_score_config={})
    assert req.commute_metrics==other.commute_metrics
    req.check_result(CommuteScoreResult(**C_SCORE),min_coverage=.8)


@pytest.mark.parametrize("changes", [dict(commute_score=101),dict(commute_score=None),
    dict(commute_condition_status="UNKNOWN"),dict(average_commute_minutes=None),dict(commute_coverage_ratio=0)])
def test_invalid_commute_output(changes):
    with pytest.raises(ValidationError):
        CommuteScoreResult(**(C_SCORE|changes))


@pytest.mark.parametrize("changes", [dict(average_commute_minutes=31),dict(average_transport_cost_won=1600),
    dict(commute_coverage_ratio=.9),dict(commute_condition_status="EXCEEDS")])
def test_commute_output_must_preserve_route_metrics(changes):
    with pytest.raises(ValueError):
        commute_input().check_result(CommuteScoreResult(**(C_SCORE|changes)),min_coverage=.8)


@pytest.mark.parametrize("time", [30, 40])
def test_commute_within_maximum(time):
    commute_input(metrics=route(time)).check_result(
        CommuteScoreResult(**(C_SCORE | dict(average_commute_minutes=time))), min_coverage=.8)


def test_commute_exceeds():
    req=commute_input(metrics=route(41))
    correct=CommuteScoreResult(**(C_SCORE|dict(average_commute_minutes=41,commute_score=None,
        commute_condition_status="EXCEEDS")))
    req.check_result(correct,min_coverage=.8)
    with pytest.raises(ValueError):
        req.check_result(CommuteScoreResult(**(C_SCORE|dict(average_commute_minutes=41))),min_coverage=.8)


def test_insufficient_coverage_is_unknown():
    req=commute_input(metrics=route(30,.6))
    correct=CommuteScoreResult(**(C_SCORE|dict(commute_coverage_ratio=.6,commute_score=None,
        commute_condition_status="UNKNOWN")))
    req.check_result(correct,min_coverage=.8)
    with pytest.raises(ValueError):
        req.check_result(CommuteScoreResult(**(C_SCORE|dict(commute_coverage_ratio=.6))),min_coverage=.8)


def test_zero_coverage_unknown():
    req=commute_input(metrics=route(None,0))
    correct=CommuteScoreResult(**(C_SCORE|dict(commute_coverage_ratio=0,commute_score=None,
        commute_condition_status="UNKNOWN",average_commute_minutes=None,
        average_transport_cost_won=None)))
    req.check_result(correct,min_coverage=.8)


def test_removed_desired_time_fields_are_rejected():
    with pytest.raises(ValidationError):
        commute_input(desired_commute_minutes=25)
    with pytest.raises(ValidationError):
        CommuteScoreResult(**(C_SCORE | dict(within_desired_ratio=1)))


def test_facility_reuses_exact_representative_points():
    req=facility_input()
    representative=GenerateRepresentativePointsOutput(region_id=A,points=POINTS,matching_trade_count=30,
        point_status="OK",condition_key="k",method_version="m",warnings=[])
    req.check_against_spatial(representative)
    with pytest.raises(ValueError):
        facility_input(region_id=B).check_against_spatial(representative)


@pytest.mark.parametrize("changes",[dict(active_facility_codes=[]),
    dict(active_facility_codes=["FITNESS","FITNESS"]),dict(region_id="bad")])
def test_invalid_facility_input(changes):
    with pytest.raises(ValidationError):
        facility_input(**changes)


@pytest.mark.parametrize("changes",[dict(active_facility_codes=CATALOG.active_facility_codes+["SHOPPING"]),
    dict(facility_catalog_version="old")])
def test_inactive_facility_or_wrong_version(changes):
    with pytest.raises(ValueError):
        facility_input(**changes).check_catalog(CATALOG)


def test_equal_facility_allocation_and_no_double_weight():
    counts=Counter(CATALOG.facility_to_group[k] for k in CATALOG.active_facility_codes)
    weights={k:GROUPS[CATALOG.facility_to_group[k]]/counts[CATALOG.facility_to_group[k]]
             for k in CATALOG.active_facility_codes}
    req=facility_input(facility_weights=weights)
    req.check_result(FacilityScoreResult(**F),catalog=CATALOG)
    with pytest.raises(ValueError):
        req.check_result(FacilityScoreResult(**(F|dict(facility_score=43))),catalog=CATALOG)
    weights["FITNESS"]+=.01
    weights["HOSPITAL"]-=.01
    with pytest.raises(ValueError):
        facility_input(facility_weights=weights).check_catalog(CATALOG)


def test_missing_active_type_does_not_redistribute():
    data=F|dict(facility_score=None,facility_scores=F["facility_scores"]|{"FITNESS":None},
        infra_group_scores=F["infra_group_scores"]|{"health":None},
        coverage_by_facility=F["coverage_by_facility"]|{"FITNESS":None},
        unavailable_facilities=["FITNESS"],data_status="PARTIAL")
    req=facility_input()
    req.check_result(FacilityScoreResult(**data),catalog=CATALOG)
    with pytest.raises(ValueError):
        req.check_result(FacilityScoreResult(**(data|dict(facility_score=86))),catalog=CATALOG)
    with pytest.raises(ValueError):
        req.check_result(FacilityScoreResult(**(data|dict(infra_group_scores=F["infra_group_scores"]))),catalog=CATALOG)


def test_confirmed_absence_is_zero_not_missing():
    data=F|dict(facility_scores=F["facility_scores"]|{"FITNESS":0},
        infra_group_scores=F["infra_group_scores"]|{"health":172/3},facility_score=86*.5+(172/3)*.5)
    facility_input().check_result(FacilityScoreResult(**data),catalog=CATALOG)


@pytest.mark.parametrize("changes",[dict(unavailable_facilities=["FITNESS"]),
    dict(coverage_by_facility={}),dict(infra_group_scores={"health":86}),
    dict(facility_score=None)])
def test_facility_result_structure(changes):
    with pytest.raises(ValidationError):
        FacilityScoreResult(**(F|changes))


def test_region_from_component_outputs():
    score=RegionScore.from_component_results(region_name=A,housing=HousingScoreResult(**H),
        commute=CommuteScoreResult(**C_SCORE),facility=FacilityScoreResult(**F))
    assert score.total_score is None
    assert score.scores.housing==88 and score.scores.commute==80 and score.scores.life==86
    assert score.monthly_rent_q2_won==800_000 and score.price_sample_rent_filtered is False


@pytest.mark.parametrize("changes",[dict(total_score=80),dict(total_score=86),
    dict(upper_weights=dict(housing=.3,commute=.5,life=.2))])
def test_weighted_score_mismatch(changes):
    from app.schemas.weights import Upper
    with pytest.raises(ValueError):
        region(**changes).check_weighted_total(Upper(**UPPER))


def test_budget_mismatch_remains_in_default_and_not_within_budget():
    a,b=pair()
    req=rank_input([a,b])
    rec=recommendation(a,b)
    req.check_result(rec)
    assert rec.default_list[0].within_budget is False
    assert rec.within_budget_list[0].region_id==B


def test_unknown_and_over_limit_separate_dispositions():
    a,b=pair()
    c=region(C,commute_condition_status="UNKNOWN",total_score=None,
             scores=dict(housing=80,commute=None,life=80))
    d=region(D,commute_condition_status="EXCEEDS",total_score=None)
    result=recommendation(a,b,unscored_regions=[dict(region_id=C,reason="NO_ROUTE")],
                           excluded_regions=[dict(region_id=D,reason="COMMUTE_EXCEEDS")])
    rank_input([a,b,c,d]).check_result(result)
    with pytest.raises(ValueError):
        rank_input([a,b,c,d]).check_result(recommendation(a,b))


@pytest.mark.parametrize("kind", ["duplicate","wrong_budget","wrong_order","overlap","bad_reason","missing_rank"])
def test_invalid_ranking_lists(kind):
    a,b=pair()
    one,two=ranked(a,1),ranked(b,2)
    changes={"duplicate":dict(default_list=[one,one]),
        "wrong_budget":dict(within_budget_list=[one]),"wrong_order":dict(ranked_all=[two,one]),
        "overlap":dict(excluded_regions=[dict(region_id=A,reason="x")]),
        "bad_reason":dict(unscored_regions=[dict(region_id=C,reason="")]),
        "missing_rank":dict(ranked_all=[ranked(a,2),ranked(b,3)])}[kind]
    with pytest.raises(ValidationError):
        recommendation(a,b,**changes)


def test_rank_cannot_silently_drop_over_budget():
    a,b=pair()
    two=ranked(b,1)
    out=RecommendationResult(default_list=[two],within_budget_list=[two],low_cost_list=None,
        ranked_all=[two],unscored_regions=[],excluded_regions=[dict(region_id=A,reason="OVER_BUDGET")])
    with pytest.raises(ValueError):
        rank_input([a,b]).check_result(out)


def test_price_list_requested_separate_order_and_provenance():
    a,b=pair()
    out=recommendation(a,b,low_cost_list=[price(b),price(a)])
    rank_input([a,b],low_cost_search_requested=True).check_result(out)
    assert out.default_list[0].region_id==A and out.low_cost_list[0].region_id==B
    with pytest.raises(ValueError):
        rank_input([a,b]).check_result(out)
    with pytest.raises(ValidationError):
        recommendation(a,b,low_cost_list=[price(a),price(b)])


@pytest.mark.parametrize("flag",[True,None])
def test_price_list_rejects_filtered_or_unverified_median(flag):
    a,b=pair()
    a=RegionScore(**(a.model_dump()|dict(price_sample_rent_filtered=flag)))
    with pytest.raises(ValidationError):
        recommendation(a,b,low_cost_list=[price(a)])


def test_price_missing_scope_or_samples_not_usable():
    a,b=pair()
    for changes in [dict(sample_scope=None),dict(sample_count=None),dict(monthly_rent_q2_won=None)]:
        item=RegionScore(**(b.model_dump()|changes))
        with pytest.raises(ValidationError):
            recommendation(a,item,low_cost_list=[price(item)])


def test_explicit_price_request_can_return_empty_list():
    a,b=pair()
    rank_input([a,b],low_cost_search_requested=True).check_result(recommendation(a,b,low_cost_list=[]))


def test_candidate_coverage_and_initial_exclusions():
    a,b=pair()
    candidates=SelectCandidateRegionsOutput(candidate_region_ids=[A,B],candidate_count=2,
        excluded_regions=[dict(region_id=E,reason="NO_DATA")],scope_status="COMPLETE")
    result=recommendation(a,b,excluded_regions=[dict(region_id=E,reason="NO_DATA")])
    agent().check_candidate_coverage(result,candidates)
    with pytest.raises(ValueError):
        agent().check_candidate_coverage(recommendation(a,b),candidates)


def test_roundtrip_four_tools_and_empty_result():
    a,b=pair()
    pairs={"R3-T01":(budget_input(),HousingScoreResult(**H)),
           "R3-T02":(commute_input(),CommuteScoreResult(**C_SCORE)),
           "R3-T03":(facility_input(),FacilityScoreResult(**F)),
           "R3-T04":(rank_input([a,b]),recommendation(a,b))}
    for code,(req,res) in pairs.items():
        it,ot=TOOL_CONTRACTS[code]
        assert it.model_validate_json(req.model_dump_json())==req
        assert ot.model_validate_json(res.model_dump_json())==res
        envelope=ToolResult[ot](status="OK",data=res,warnings=[],error=None,
            meta=dict(request_id="r",trace_id="t",contract_version="2.0",model_version="v1",data_version="d1"))
        assert type(envelope).model_validate_json(envelope.model_dump_json())==envelope
    empty=RecommendationResult(default_list=[],within_budget_list=[],low_cost_list=None,
        ranked_all=[],unscored_regions=[],excluded_regions=[])
    rank_input([]).check_result(empty)
