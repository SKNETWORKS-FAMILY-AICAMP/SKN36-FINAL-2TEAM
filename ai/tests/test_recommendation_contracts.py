"""V2.0 신규 계약, 타입/nullable/연결 및 기존 스키마 호환성."""
from itertools import permutations

import pytest
from pydantic import ValidationError
from app.core.config import load_weight_presets
from app.core.enums import LifestyleType
from app.schemas.common import ToolMeta, ToolResult
from app.schemas.finance import FinanceSnapshot
from app.schemas.recommendation.contexts import (
    FinanceContext, FinanceProjection, HousingContext, CommuteContext, PriorityContext, LifestyleContext,
    AnalysisContext, UserContext,
)
from app.schemas.recommendation.results import (
    BudgetResult, MarketResult, RegionScore, RankedRegion,
)
from app.schemas.recommendation.shared import WorkflowState, FrontendResponse
from app.schemas.recommendation.spatial import (
    GenerateRepresentativePointsInput, GenerateRepresentativePointsOutput,
    CalculateCommuteMetricsInput, CommuteMetrics,
)
from app.schemas.recommendation.tools import (
    TOOL_CONTRACTS, ClassifyLifestyleTypeInput, ClassifyLifestyleTypeOutput,
    CalculateHousingBudgetInput, CalculateCommuteScoreInput, CompareBudgetToMarketInput,
    ExplainRecommendationInput, ExplainRecommendationOutput, ValidateWeightsOutput,
    SuggestBudgetConditionsOutput,
)
from app.schemas.recommendation.agents import AGENT_CONTRACTS, RecommendationAgentInput

# Synthetic examples, no live personal data.
FINANCE = dict(monthly_income_won=2_500_000, monthly_support_won=0,
               monthly_available_income_won=2_500_000, monthly_living_cost_won=1_400_000,
               monthly_target_savings_won=500_000, available_assets_won=15_000_000,
               one_time_support_won=0, total_available_assets_won=15_000_000,
               initial_cost_won=1_000_000, emergency_reserve_won=2_000_000)
HOUSING = dict(housing_types=["ONE_ROOM"], desired_rent_won=700_000,
               max_deposit_won=10_000_000, min_area_sqm=None, max_area_sqm=None,
               housing_confirmed=True)
COMMUTE = dict(destination_name="테스트 직장", destination_latitude=37.5,
               destination_longitude=127.0,
               max_commute_minutes=40, commute_confirmed=True)
MESSAGES = [dict(id="u1", role="user", text="퇴근하고 운동해요."),
            dict(id="a1", role="assistant", text="운동 시설이 중요하군요.")]
CLASSIFY = dict(messages=MESSAGES, lifestyle_keywords=["운동"], evidence_message_ids=["u1"])
CLASSIFIED = dict(inferred_lifestyle_type="health", rationale="운동을 한다는 발화가 있습니다.",
                  description="건강을 중시하는 생활 유형", evidence_message_ids=["u1"],
                  inference_method="PROMPT_BASED", model_id="synthetic-model",
                  model_version="v1", prompt_version="p1")
LIFESTYLE = CLASSIFY | {k: v for k, v in CLASSIFIED.items() if k != "evidence_message_ids"} | dict(
    final_lifestyle_type="health", user_overridden=False, lifestyle_confirmed=True)
BUDGET = dict(raw_monthly_surplus_won=600_000, calculated_rent_limit_won=600_000,
              calculated_deposit_limit_won=12_000_000, rent_shortfall_won=100_000,
              deposit_shortfall_won=0, remaining_cashflow_won=-100_000,
              has_available_rent_budget=True, is_monthly_budget_feasible=False,
              is_initial_budget_feasible=True, missing_fields=[])
MARKET = dict(monthly_rent_q1_won=590_000, monthly_rent_q2_won=750_000,
              monthly_rent_q3_won=850_000, market_budget_gap_won=-150_000,
              budget_status="SHORT", sample_count=1240, eligible_region_count=86,
              period_start="2026-01-01", period_end="2026-12-31",
              coverage={}, market_scope_status="COMPLETE")
POINTS = [dict(point_id="p1", point_no=1, latitude=37.5, longitude=127.0,
               weight=0.6, source_trade_count=6),
          dict(point_id="p2", point_no=2, latitude=37.6, longitude=127.0,
               weight=0.4, source_trade_count=4)]
REGION = "1111051500"
DEST = dict(latitude=37.5, longitude=127.0)
METRICS = dict(region_id=REGION, point_results=[
    dict(point_id="p1", duration_minutes=20, fare_won=1500, transfer_count=1, route_status="OK"),
    dict(point_id="p2", duration_minutes=None, fare_won=None, transfer_count=None, route_status="NO_ROUTE")],
    average_minutes=20, min_minutes=20, max_minutes=20, average_fare_won=1500,
    average_transfers=1, coverage_ratio=0.6, commute_data_status="PARTIAL", network_version="n1")
REGION_SCORE = dict(region_id=REGION, region_name="테스트 동", total_score=80,
                    scores=dict(housing=80, commute=80, life=80),
                    upper_weights=dict(housing=.5, commute=.3, life=.2),
                    within_budget=True, commute_condition_status="WITHIN")
RANKED = REGION_SCORE | dict(rank=1)
GROUPS = load_weight_presets().model_dump(mode="json")["group_presets"]["health"]


@pytest.mark.parametrize("tool_id", list(TOOL_CONTRACTS))
def test_tool_contracts_generate_json_schemas(tool_id):
    request, result = TOOL_CONTRACTS[tool_id]
    assert request.model_json_schema()["type"] == "object"
    assert ToolResult[result].model_json_schema()["type"] == "object"


@pytest.mark.parametrize("agent_id", list(AGENT_CONTRACTS))
def test_agent_contracts_generate_json_schemas(agent_id):
    request, result = AGENT_CONTRACTS[agent_id]
    assert request.model_json_schema()["type"] == result.model_json_schema()["type"] == "object"


def test_contract_count():
    assert len(TOOL_CONTRACTS) == 17
    assert "R2-T03" not in TOOL_CONTRACTS
    assert set(AGENT_CONTRACTS) == {"R0", "R1", "R2", "R3", "R4"}


def test_finance_to_budget_projection():
    result = CalculateHousingBudgetInput.from_contexts(
        FinanceContext(**FINANCE), HousingContext(**HOUSING))
    assert result.monthly_available_income_won == 2_500_000
    assert result.max_deposit_won == 10_000_000
    assert "monthly_support_won" not in result.model_dump()


def test_projection_does_not_invent_missing_total():
    result = CalculateHousingBudgetInput.from_contexts(FinanceContext(
        **(FINANCE | dict(monthly_available_income_won=None))))
    assert result.monthly_available_income_won is None and result.desired_rent_won is None


def test_legacy_finance_adapter():
    old = FinanceSnapshot(monthly_available_income=2_500_000, monthly_living_cost=1_400_000,
                          monthly_target_savings=500_000, available_assets=15_000_000,
                          desired_monthly_rent=700_000, desired_deposit=10_000_000)
    result = CalculateHousingBudgetInput.from_legacy(old)
    assert result.monthly_available_income_won == old.monthly_available_income
    assert result.initial_cost_won is None and result.emergency_reserve_won is None


@pytest.mark.parametrize("field", ["monthly_available_income_won", "monthly_living_cost_won"])
def test_nullable_keys_required(field):
    data = FINANCE.copy()
    del data[field]
    with pytest.raises(ValidationError):
        FinanceContext(**data)
    assert getattr(FinanceContext(**(FINANCE | {field: None})), field) is None


@pytest.mark.parametrize("field,value", [
    ("monthly_income_won", True), ("monthly_income_won", "2500000"),
    ("monthly_income_won", -1), ("monthly_available_income_won", 4_000_000),
    ("total_available_assets_won", 20_000_000)])
def test_finance_invalid(field, value):
    with pytest.raises(ValidationError):
        FinanceContext(**(FINANCE | {field: value}))


def test_confirmed_zero_deposit_is_not_missing():
    assert HousingContext(**(HOUSING | dict(max_deposit_won=0))).max_deposit_won == 0


@pytest.mark.parametrize("changes", [
    dict(desired_rent_won=None), dict(housing_types=[]), dict(housing_types=["ONE_ROOM"]*2),
    dict(min_area_sqm=30, max_area_sqm=15)])
def test_housing_invalid(changes):
    with pytest.raises(ValidationError):
        HousingContext(**(HOUSING | changes))


@pytest.mark.parametrize("changes", [
    dict(max_commute_minutes=0), dict(desired_commute_minutes=25),
    dict(destination_latitude=None), dict(destination_latitude=None, destination_longitude=None),
    dict(destination_latitude=100)])
def test_commute_invalid(changes):
    with pytest.raises(ValidationError):
        CommuteContext(**(COMMUTE | changes))


@pytest.mark.parametrize("order", list(permutations(("housing", "commute", "life"))))
def test_priority_orders(order):
    assert PriorityContext(priority_order=list(order), priority_confirmed=True).priority_order == list(order)


@pytest.mark.parametrize("order", [["housing"]*3, ["housing", "commute"], ["housing", "commute", "other"]])
def test_priority_rejects_invalid_order(order):
    with pytest.raises(ValidationError):
        PriorityContext(priority_order=order, priority_confirmed=True)


def test_priority_rejects_manual_weights():
    with pytest.raises(ValidationError):
        PriorityContext(priority_order=["housing","commute","life"], priority_confirmed=True,
                        upper_weights={"housing": .9})


@pytest.mark.parametrize("method,prompt", [("PROMPT_BASED", "p1"), ("FINE_TUNED", None)])
def test_inference_methods_same_contract(method, prompt):
    request = ClassifyLifestyleTypeInput(**CLASSIFY)
    result = ClassifyLifestyleTypeOutput(**(CLASSIFIED | dict(inference_method=method, prompt_version=prompt)))
    result.check_against(request)
    assert result.inferred_lifestyle_type == LifestyleType.HEALTH
    assert result.model_dump(mode="json")["inference_method"] == method


@pytest.mark.parametrize("evidence", [["missing"], ["a1"], ["u1","u1"]])
def test_inference_requires_real_user_evidence(evidence):
    with pytest.raises(ValidationError):
        ClassifyLifestyleTypeInput(**(CLASSIFY | dict(evidence_message_ids=evidence)))


def test_response_evidence_check():
    result = ClassifyLifestyleTypeOutput(**(CLASSIFIED | dict(evidence_message_ids=["missing"])))
    with pytest.raises(ValueError):
        result.check_against(ClassifyLifestyleTypeInput(**CLASSIFY))


def test_no_unapproved_lifestyle_alias():
    with pytest.raises(ValidationError):
        ClassifyLifestyleTypeOutput(**(CLASSIFIED | dict(inferred_lifestyle_type="TYPE_02")))


def test_confirmed_lifestyle_override():
    result = LifestyleContext(**(LIFESTYLE | dict(final_lifestyle_type="growth", user_overridden=True)))
    assert result.inferred_lifestyle_type == LifestyleType.HEALTH
    assert result.final_lifestyle_type == LifestyleType.GROWTH


@pytest.mark.parametrize("changes", [
    dict(final_lifestyle_type="growth"), dict(final_lifestyle_type=None),
    dict(model_id=None), dict(prompt_version=None)])
def test_lifestyle_invariants(changes):
    with pytest.raises(ValidationError):
        LifestyleContext(**(LIFESTYLE | changes))


def test_budget_negative_and_zero():
    result = BudgetResult(**BUDGET)
    assert result.remaining_cashflow_won == -100_000
    assert result.deposit_shortfall_won == 0


def test_market_status_separate_from_personal_feasibility():
    result = MarketResult(**MARKET)
    assert result.budget_status == "SHORT"
    assert BudgetResult(**BUDGET).is_initial_budget_feasible is True


@pytest.mark.parametrize("changes", [
    dict(budget_status="INSUFFICIENT"), dict(budget_status="SUFFICIENT"),
    dict(monthly_rent_q2_won=None), dict(monthly_rent_q1_won=900_000),
    dict(period_start="2026-02-30")])
def test_market_invalid(changes):
    with pytest.raises(ValidationError):
        MarketResult(**(MARKET | changes))


def test_market_request_no_desired_rent_filter():
    data = dict(calculated_rent_limit_won=600_000, housing_types=["ONE_ROOM"],
                max_deposit_won=10_000_000, min_area_sqm=None, max_area_sqm=None,
                eligible_region_ids=[REGION], commute_evaluation_status="COMPLETE",
                commute_result_ref="route1", as_of_date="2026-12-31", data_version="d1")
    assert CompareBudgetToMarketInput(**data).calculated_rent_limit_won == 600_000
    with pytest.raises(ValidationError):
        CompareBudgetToMarketInput(**data, desired_rent_won=700_000)


def test_market_representative_points_ignore_rent():
    data = dict(region_id=REGION, housing_types=["ONE_ROOM"], min_area_sqm=None,
                max_area_sqm=None, max_deposit_won=10_000_000, execution_mode="MARKET_COMPARISON",
                method_config={}, data_version="d1")
    assert GenerateRepresentativePointsInput(**data).desired_rent_won is None
    with pytest.raises(ValidationError):
        GenerateRepresentativePointsInput(**data, desired_rent_won=0)
    assert GenerateRepresentativePointsInput(**(data | dict(execution_mode="RECOMMENDATION",
                                                              desired_rent_won=700_000))).desired_rent_won == 700_000


def test_points_to_metrics_to_score():
    result = GenerateRepresentativePointsOutput(region_id=REGION, points=POINTS,
        matching_trade_count=10, point_status="OK", condition_key="k", method_version="v1", warnings=[])
    route = CalculateCommuteMetricsInput(region_id=REGION, points=result.points,
        destination=DEST, departure_local="08:30", routing_mode="transit", network_version="n1")
    assert len(route.points) == 2
    inp = CalculateCommuteScoreInput(region_id=REGION, commute_metrics=CommuteMetrics(**METRICS),
        max_commute_minutes=40, commute_score_config={})
    assert inp.commute_metrics.point_results[1].duration_minutes is None


@pytest.mark.parametrize("points", [[], [POINTS[0]], [POINTS[0], POINTS[0] | dict(weight=.4)]])
def test_invalid_success_point_list(points):
    with pytest.raises(ValidationError):
        GenerateRepresentativePointsOutput(region_id=REGION, points=points,
            matching_trade_count=10, point_status="OK", condition_key="k", method_version="v1", warnings=[])


def test_score_region_mismatch():
    with pytest.raises(ValidationError):
        CalculateCommuteScoreInput(region_id="other", commute_metrics=METRICS,
            max_commute_minutes=40, commute_score_config={})


def test_invalid_ready_weights_output():
    with pytest.raises(ValidationError):
        ValidateWeightsOutput(is_valid=False, recommendation_ready=True, validation_errors=["error"])


def test_low_cost_action_code():
    result = SuggestBudgetConditionsOutput(message="선택", actions=[
        dict(key="SEARCH_LOW_COST", label="저렴한 지역")], requires_confirmation=True)
    assert result.actions[0].key == "SEARCH_LOW_COST"
    with pytest.raises(ValidationError):
        SuggestBudgetConditionsOutput(message="선택", actions=[
            dict(key="CHANGE_WEIGHT", label="변경")], requires_confirmation=True)


def test_recommendation_requires_confirmed_context():
    data = dict(confirmed_input_snapshot_id="rev1", housing_context=HOUSING,
                commute_context=COMMUTE, upper_weights=REGION_SCORE["upper_weights"],
                infra_group_weights=GROUPS, final_lifestyle_type="health",
                low_cost_search_requested=True, data_version="d1")
    assert RecommendationAgentInput(**data).low_cost_search_requested
    with pytest.raises(ValidationError):
        RecommendationAgentInput(**(data | dict(housing_context=HOUSING | dict(housing_confirmed=False))))


def test_ranked_region_requires_rank_and_accepts_null_score():
    assert RegionScore(**(REGION_SCORE | dict(total_score=None))).total_score is None
    with pytest.raises(ValidationError):
        RankedRegion(**REGION_SCORE)
    assert RankedRegion(**RANKED).rank == 1


def test_explanation_cannot_cite_unprovided_evidence():
    req = ExplainRecommendationInput(ranked_item=RANKED, priority_order=["housing","commute","life"],
                                     final_lifestyle_type="health", evidence_ids=["h1"], conditions=dict(housing_context=HOUSING, commute_context=COMMUTE))
    res = ExplainRecommendationOutput(region_id=REGION, summary="추천", reasons=[
        dict(category="housing", description="근거", evidence_ids=["h9"])],
        advantages=[], trade_offs=[], limitations=[])
    with pytest.raises(ValueError):
        res.check_against(req)


def test_partial_user_context_and_frontend_workflow():
    ctx = UserContext(context_version=1)
    assert ctx.finance is None
    state = WorkflowState(session_id="s1", current_step=2, step_status="WAITING_USER",
                          context_version=1, completed_steps=[1], pending_action=None,
                          missing_fields=[], invalidated_results=[])
    output = FrontendResponse(message="질문", data={}, actions=[dict(key="KEEP_CONDITIONS",label="유지")],
        state=dict(current_step=state.current_step, step_status=state.step_status, requires_input=True,
                   context_version=state.context_version))
    assert output.model_dump(mode="json")["state"]["current_step"] == 2


def test_tool_result_typed_roundtrip():
    meta = ToolMeta(request_id="r", trace_id="t", contract_version="2.0",
                    model_version="v1", data_version="d1")
    envelope = ToolResult[BudgetResult](status="OK", data=BUDGET, warnings=[], error=None, meta=meta)
    restored = ToolResult[BudgetResult].model_validate_json(envelope.model_dump_json())
    assert restored.data.raw_monthly_surplus_won == 600_000


# 명세의 모든 Agent/Tool 실제 DTO 예시도 JSON round-trip으로 검사한다.
def example_pairs():
    upper = REGION_SCORE["upper_weights"]
    plan = dict(required_initial_funding_won=11_000_000, total_funding_with_reserve_won=13_000_000,
                initial_funding_shortfall_won=0, preparation_months=0,
                is_initial_funding_sufficient=True, is_monthly_budget_feasible=False, assumption_notes=[])
    budget_input = CalculateHousingBudgetInput.from_contexts(
        FinanceContext(**FINANCE), HousingContext(**HOUSING)).model_dump(mode="json")
    market_input = dict(calculated_rent_limit_won=600_000, housing_types=["ONE_ROOM"],
        max_deposit_won=10_000_000, min_area_sqm=None,max_area_sqm=None, eligible_region_ids=[REGION],
        commute_evaluation_status="COMPLETE",commute_result_ref="route1",as_of_date="2026-12-31",data_version="d1")
    weight_input = dict(priority_order=["housing","commute","life"], final_lifestyle_type="health",
                        priority_confirmed=True,lifestyle_confirmed=True,weight_rule_version="rank-50-30-20-v1",
                        preset_version="p1",facility_catalog_version="c1")
    weight_output = dict(upper_weights=upper,infra_group_weights=GROUPS,facility_weights=None,
                         weight_rule_version="rank-50-30-20-v1",preset_version="p1",facility_catalog_version="c1",
                         is_valid=True,recommendation_ready=True,validation_errors=[],weight_version="w1")
    recommendation = dict(default_list=[RANKED],within_budget_list=[RANKED],low_cost_list=None,
                          ranked_all=[RANKED],unscored_regions=[],excluded_regions=[])
    evidence = dict(evidence_id="h1",category="housing",source_ref="housing1",data_version="d1",metrics={},limitations=[])
    explain = dict(region_id=REGION,summary="추천 이유",reasons=[
                   dict(category="housing",description="주거비",evidence_ids=["h1"])],
                   advantages=[],trade_offs=[],limitations=[])
    conditions = dict(housing_context=HOUSING, commute_context=COMMUTE)
    priority = dict(priority_order=["housing","commute","life"], upper_weights=upper,
                    infra_group_weights=GROUPS)
    confirmed = dict(confirmed_input_snapshot_id="rev1", conditions=conditions, priority=priority)
    lifestyle = {k:v for k,v in LIFESTYLE.items() if k not in
                 ("messages","lifestyle_keywords","evidence_message_ids","lifestyle_confirmed")}
    analysis = dict(confirmed_input_snapshot=confirmed, budget_result=BUDGET,
                    market_result=MARKET, independence_plan=None, lifestyle_result=lifestyle,
                    recommendation_result=recommendation)
    versions = dict(data_versions={"housing":"d1"}, model_versions={"lifestyle":"v1"},
                    formula_version="2.7", weight_version="w1")
    snapshot = analysis | dict(revision_id="rev1",job_id="job1",data_versions=versions)
    from app.schemas.recommendation.tools import ReportSnapshot, ReportContent, ReportEvidence
    content = ReportContent.from_analysis(ReportSnapshot(**snapshot),
                  evidence=[ReportEvidence(**evidence)],
                  region_explanations=[ExplainRecommendationOutput(**explain)],
                  overall_recommendation="추천", limitations=[]
              ).model_dump(mode="json")
    tool_samples = {
        "C01": (dict(requested_fields=["housing"],purpose="RECOMMENDATION",profile_snapshot={}),
                dict(profile={},missing_fields=["housing"],snapshot_version=1)),
        "C02": (dict(messages=MESSAGES,target_schema="LIFESTYLE",known_values={},field_states={},
                     required_fields=["lifestyle_keywords"],current_question_key=None),
                dict(extracted_values={"lifestyle_keywords":["운동"]},extraction_states={"lifestyle_keywords":"EXTRACTED"},
                     evidence_message_ids=["u1"],missing_fields=[],updated_fields=[],needs_clarification=False,clarification_question=None)),
        "R1-T01": (budget_input, BUDGET),
        "R1-T02": (market_input, MARKET),
        "R1-T03": (dict(budget_result=BUDGET,market_result=MARKET,housing_context=HOUSING,commute_context=COMMUTE),
                   dict(message="예산 부족",actions=[dict(key="SEARCH_LOW_COST",label="저렴한 지역")],requires_confirmation=True)),
        "R1-T04": (dict(desired_deposit_won=10_000_000,initial_cost_won=1_000_000,emergency_reserve_won=2_000_000,
                         total_available_assets_won=15_000_000,monthly_preparation_savings_won=0,budget_result=BUDGET),plan),
        "S-T01": (dict(target_scope="SEOUL",execution_mode="MARKET_COMPARISON",data_version="d1"),
                   dict(candidate_region_ids=[REGION],candidate_count=1,excluded_regions=[],scope_status="COMPLETE")),
        "S-T02": (dict(region_id=REGION,housing_types=["ONE_ROOM"],max_deposit_won=10_000_000,min_area_sqm=None,
                       max_area_sqm=None,execution_mode="MARKET_COMPARISON",method_config={},data_version="d1"),
                   dict(region_id=REGION,points=POINTS,matching_trade_count=10,point_status="OK",
                        condition_key="k1",method_version="v1",warnings=[])),
        "S-T03": (dict(region_id=REGION,points=POINTS,destination=DEST,departure_local="08:30",routing_mode="transit",
                       network_version="n1"),METRICS),
        "R2-T01": (CLASSIFY,CLASSIFIED),
        "R2-T02": (weight_input,weight_output),
        "R3-T01": (dict(region_id=REGION,housing_types=["ONE_ROOM"],desired_rent_won=700_000,max_deposit_won=10_000_000,
                        min_area_sqm=None,max_area_sqm=None,as_of_date="2026-12-31",housing_score_config={},data_version="d1"),
                   dict(region_id=REGION,housing_score=80,sample_count=30,matching_count=24,
                        dong_sample_count=20,dong_matching_count=15,monthly_rent_q1_won=590_000,
                        monthly_rent_q2_won=650_000,monthly_rent_q3_won=750_000,
                        deposit_q2_won=10_000_000,sample_scope="DONG",within_budget=True,data_status="OK")),
        "R3-T02": (dict(region_id=REGION,commute_metrics=METRICS,max_commute_minutes=40,
                        commute_score_config={}),
                   dict(commute_score=None,average_commute_minutes=20,average_transport_cost_won=1500,
                        commute_coverage_ratio=.6,commute_condition_status="UNKNOWN",penalty_details={})),
        "R3-T03": (dict(region_id=REGION,points=POINTS,infra_group_weights=GROUPS,facility_weights=None,
                        active_facility_codes=["FITNESS"],facility_score_config={},facility_data_version="d1",facility_catalog_version="c1"),
                   dict(facility_score=None,infra_group_scores={k:None for k in GROUPS},
                        facility_scores={"FITNESS":None},facility_details=[],coverage_by_facility={"FITNESS":0},
                        weighted_contributions={},unavailable_facilities=["FITNESS"],data_status="PARTIAL")),
        "R3-T04": (dict(region_scores=[REGION_SCORE],upper_weights=upper,low_cost_search_requested=False,ranking_config={},
                        limit=3,weight_version="w1",formula_version="2.7"),recommendation),
        "R4-T01": (dict(ranked_item=RANKED,priority_order=["housing","commute","life"],final_lifestyle_type="health",
                        evidence_ids=["h1"],conditions=conditions),explain),
        "R4-T02": (dict(revision_id="rev1",job_id="job1",report_snapshot=snapshot,region_explanations=[explain],evidence=[evidence]),
                   dict(report_content=content,data_versions=versions,renderable=True)),
    }
    agent_samples = {
        "R0": (dict(user_message="월세 확인",messages=MESSAGES,current_step=2,user_context={"context_version":1},
                    required_fields=[],latest_tool_result=None,context_version=1),
               dict(message="확인",extracted_values={},missing_fields=[],updated_fields=[],actions=[],requested_tool_calls=[],
                    next_step_proposal=None,requires_confirmation=True)),
        "R1": (dict(finance_context=FinanceProjection.from_context(FinanceContext(**FINANCE)).model_dump(),housing_context=HOUSING,commute_context=COMMUTE,execution_mode="MARKET_COMPARISON"),
               dict(budget_result=BUDGET,market_result=MARKET,independence_plan=None,suggested_actions=[],missing_fields=[])),
        "R2": (CLASSIFY,dict(inferred_lifestyle_type="health",rationale=CLASSIFIED["rationale"],
                            description=CLASSIFIED["description"],upper_weights=None,infra_group_weights=None,
                            facility_weights=None,recommendation_ready=False,inference_method="PROMPT_BASED",
                            model_id="synthetic-model",model_version="v1",prompt_version="p1")),
        "R3": (dict(confirmed_input_snapshot_id="rev1",housing_context=HOUSING,commute_context=COMMUTE,
                    upper_weights=upper,infra_group_weights=GROUPS,final_lifestyle_type="health",
                    low_cost_search_requested=False,data_version="d1"),recommendation),
        "R4": ((analysis | dict(evidence=[evidence])),
               dict(recommendation_summary="추천",region_explanations=[explain],report_content=content,limitations=[])),
    }
    return tool_samples | agent_samples


@pytest.mark.parametrize("contract_id", [*TOOL_CONTRACTS, *AGENT_CONTRACTS])
def test_actual_contract_json_roundtrip(contract_id):
    inp, out = (TOOL_CONTRACTS | AGENT_CONTRACTS)[contract_id]
    request, result = example_pairs()[contract_id]
    for model, data in ((inp, request), (out, result)):
        obj = model.model_validate(data)
        assert model.model_validate_json(obj.model_dump_json()) == obj

def test_finance_projection_excludes_components_at_agent_boundaries():
    from app.schemas.recommendation.contexts import UserContextProjection
    from app.schemas.recommendation.agents import BudgetAgentInput, SupervisorInput
    finance = FinanceContext(**FINANCE)
    context = UserContext(finance=finance, context_version=1)
    projected = UserContextProjection.from_context(context)
    excluded = {"monthly_income_won", "monthly_support_won", "available_assets_won", "one_time_support_won"}
    assert not excluded.intersection(projected.model_dump()["finance"])
    assert projected.finance.monthly_available_income_won == FINANCE["monthly_available_income_won"]
    assert projected.finance.total_available_assets_won == FINANCE["total_available_assets_won"]

    agent_input = BudgetAgentInput(finance_context=projected.finance, execution_mode="BUDGET_PREVIEW")
    assert not excluded.intersection(agent_input.model_dump()["finance_context"])
    with pytest.raises(ValidationError):
        BudgetAgentInput(finance_context=FINANCE, execution_mode="BUDGET_PREVIEW")
    req = dict(user_message="확인", messages=MESSAGES, current_step=1, required_fields=[],
               latest_tool_result=None, context_version=1)
    assert SupervisorInput(user_context=projected, **req).user_context.finance == projected.finance
    with pytest.raises(ValidationError):
        SupervisorInput(user_context=context.model_dump(), **req)
    assert CalculateHousingBudgetInput.from_contexts(projected.finance).monthly_available_income_won == FINANCE["monthly_available_income_won"]


def test_candidate_request_does_not_accept_preferred_regions():
    from app.schemas.recommendation.spatial import SelectCandidateRegionsInput
    request = dict(target_scope="SEOUL", execution_mode="MARKET_COMPARISON", data_version="d1")
    assert "preferred_region_ids" not in SelectCandidateRegionsInput(**request).model_dump()
    with pytest.raises(ValidationError):
        SelectCandidateRegionsInput(**(request | {"preferred_region_ids": ["r1"]}))


def test_internal_departure_comes_from_settings():
    from app.core.config import load_model_settings
    from app.schemas.conditions import Coordinate
    settings = load_model_settings().commute
    req = CalculateCommuteMetricsInput.from_settings(
        region_id=REGION, points=POINTS, destination=Coordinate(**DEST),
        settings=settings, routing_mode="transit", network_version="n1")
    assert req.departure_local == settings.departure_local
