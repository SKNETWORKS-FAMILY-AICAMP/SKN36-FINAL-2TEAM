"""Issue #236: contract tests with synthetic fixtures only; no live DB or engine."""
import pytest
from pydantic import ValidationError

from app.schemas.common import ToolResult
from app.schemas.recommendation.agents import AGENT_CONTRACTS, BudgetAgentInput, BudgetAgentOutput
from app.schemas.recommendation.contexts import (
    AnalysisContext, FinanceContext, FinanceProjection, HousingContext, CommuteContext,
)
from app.schemas.recommendation.results import BudgetResult, IndependencePlan, MarketResult
from app.schemas.recommendation.shared import BudgetActionCode
from app.schemas.recommendation.spatial import (
    CommuteMetrics, GenerateRepresentativePointsInput, SelectCandidateRegionsOutput,
)
from app.schemas.recommendation.tools import (
    TOOL_CONTRACTS, CalculateHousingBudgetInput, CompareBudgetToMarketInput,
    PlanIndependenceInput, SuggestBudgetConditionsInput, SuggestBudgetConditionsOutput,
)

REGION = "1111051500"
OTHER = "1111051600"
FINANCE = dict(monthly_available_income_won=2_500_000, monthly_living_cost_won=1_400_000,
               monthly_target_savings_won=500_000, total_available_assets_won=15_000_000,
               initial_cost_won=1_000_000, emergency_reserve_won=2_000_000)
HOUSING = dict(housing_types=["ONE_ROOM"], desired_rent_won=700_000, max_deposit_won=10_000_000,
               min_area_sqm=15, max_area_sqm=40, housing_confirmed=True)
COMMUTE = dict(destination_name="test", destination_latitude=37.5, destination_longitude=127.0,
               max_commute_minutes=40, commute_confirmed=True)
BUDGET = dict(raw_monthly_surplus_won=600_000, calculated_rent_limit_won=600_000,
              calculated_deposit_limit_won=12_000_000, rent_shortfall_won=100_000,
              deposit_shortfall_won=0, remaining_cashflow_won=-100_000,
              has_available_rent_budget=True, is_monthly_budget_feasible=False,
              is_initial_budget_feasible=True, missing_fields=[])
MARKET = dict(monthly_rent_q1_won=590_000, monthly_rent_q2_won=750_000,
              monthly_rent_q3_won=850_000, market_budget_gap_won=-150_000,
              budget_status="SHORT", sample_count=60, eligible_region_count=1,
              period_start="2026-01-01", period_end="2026-12-31", coverage={},
              market_scope_status="COMPLETE")
PLAN = dict(required_initial_funding_won=11_000_000, total_funding_with_reserve_won=13_000_000,
            initial_funding_shortfall_won=4_000_000, preparation_months=8,
            is_initial_funding_sufficient=False, is_monthly_budget_feasible=False,
            assumption_notes=[])
ACTIONS = dict(message="test", actions=[dict(key="SEARCH_LOW_COST", label="저렴한 지역 탐색")],
               requires_confirmation=True)


def budget_input(**changes):
    return CalculateHousingBudgetInput(**(FINANCE | dict(desired_rent_won=700_000,
        max_deposit_won=10_000_000) | changes))


def market_input(**changes):
    return CompareBudgetToMarketInput(**(dict(calculated_rent_limit_won=600_000,
        housing_types=["ONE_ROOM"], max_deposit_won=10_000_000, min_area_sqm=15,
        max_area_sqm=40, eligible_region_ids=[REGION], commute_evaluation_status="COMPLETE",
        commute_result_ref="routing-1", as_of_date="2026-12-31", data_version="trade-v1") | changes))


def plan_input(savings=500_000):
    return PlanIndependenceInput.from_contexts(
        finance=FinanceProjection(**(FINANCE | {"total_available_assets_won": 9_000_000})),
        housing=HousingContext(**HOUSING), budget=BudgetResult(**(BUDGET | dict(
            calculated_deposit_limit_won=6_000_000, deposit_shortfall_won=4_000_000,
            is_initial_budget_feasible=False))),
        monthly_preparation_savings_won=savings)


def candidates(*ids):
    return SelectCandidateRegionsOutput(candidate_region_ids=list(ids), candidate_count=len(ids),
        excluded_regions=[], scope_status="COMPLETE")


def route(region=REGION, time=30, status="OK"):
    valid = status == "OK"
    return CommuteMetrics(region_id=region, point_results=[dict(point_id="p1",
        duration_minutes=time if valid else None, fare_won=1500 if valid else None,
        transfer_count=1 if valid else None, route_status=status)],
        average_minutes=time if valid else None, min_minutes=time if valid else None,
        max_minutes=time if valid else None, average_fare_won=1500 if valid else None,
        average_transfers=1 if valid else None, coverage_ratio=1 if valid else 0,
        commute_data_status="OK" if valid else "UNKNOWN", network_version="network-v1")


def no_market(**changes):
    return MarketResult(**(MARKET | dict(monthly_rent_q1_won=None, monthly_rent_q2_won=None,
        monthly_rent_q3_won=None, market_budget_gap_won=None, budget_status=None,
        sample_count=0, eligible_region_count=0, market_scope_status="UNKNOWN") | changes))


def agent_input(mode="BUDGET_PREVIEW", **changes):
    return BudgetAgentInput(**(dict(finance_context=FINANCE, execution_mode=mode) | changes))


@pytest.mark.parametrize("mode", ["MARKET_COMPARISON", "FINAL_BUDGET_CHECK", "INDEPENDENCE_PLAN"])
def test_agent_requires_housing(mode):
    with pytest.raises(ValidationError):
        agent_input(mode)


def test_market_agent_requires_commute():
    with pytest.raises(ValidationError):
        agent_input("MARKET_COMPARISON", housing_context=HOUSING)


@pytest.mark.parametrize("mode", ["BUDGET_PREVIEW", "MARKET_COMPARISON", "FINAL_BUDGET_CHECK", "INDEPENDENCE_PLAN"])
def test_agent_modes(mode):
    req = agent_input(mode, housing_context=HOUSING, commute_context=COMMUTE)
    assert BudgetAgentInput.model_validate_json(req.model_dump_json()) == req
    output = BudgetAgentOutput(budget_result=None, market_result=None, independence_plan=None,
                               suggested_actions=[], missing_fields=["monthly_living_cost_won"])
    output.check_against(req)
    with pytest.raises(ValueError):
        output.model_copy(update={"missing_fields": []}).check_against(req)


def test_projection_excludes_raw_components():
    context = FinanceContext(**FINANCE, monthly_income_won=2_300_000, monthly_support_won=200_000,
                             available_assets_won=14_000_000, one_time_support_won=1_000_000)
    projection = FinanceProjection.from_context(context)
    assert set(projection.model_dump()) == set(FINANCE)
    req = CalculateHousingBudgetInput.from_contexts(context, HousingContext(**HOUSING))
    assert req == budget_input()
    with pytest.raises(ValidationError):
        agent_input(finance_context=context.model_dump())


@pytest.mark.parametrize("value", [-1, 1.5, "100", True])
@pytest.mark.parametrize("field", ["monthly_available_income_won", "max_deposit_won"])
def test_budget_amount_type(field, value):
    with pytest.raises(ValidationError):
        budget_input(**{field: value})


def test_unknown_is_not_zero():
    req = budget_input(monthly_available_income_won=None, total_available_assets_won=None)
    result = BudgetResult(**({k: None for k in BUDGET} | {"missing_fields": [
        "monthly_available_income_won", "total_available_assets_won"]}))
    req.check_result(result)
    with pytest.raises(ValueError):
        req.check_result(BudgetResult(**BUDGET))


def test_preview_not_invented_desired_values():
    req = CalculateHousingBudgetInput.from_contexts(FinanceProjection(**FINANCE))
    assert req.desired_rent_won is None and req.max_deposit_won is None
    result = BudgetResult(**(BUDGET | dict(rent_shortfall_won=None, deposit_shortfall_won=None,
        remaining_cashflow_won=None, is_monthly_budget_feasible=None, is_initial_budget_feasible=None)))
    req.check_result(result)
    with pytest.raises(ValueError):
        req.check_result(BudgetResult(**BUDGET))


@pytest.mark.parametrize("surplus", [-50_000, 0])
def test_no_available_rent_budget(surplus):
    result = BudgetResult(**(BUDGET | dict(raw_monthly_surplus_won=surplus,
        calculated_rent_limit_won=0, has_available_rent_budget=False)))
    assert result.raw_monthly_surplus_won == surplus
    assert result.has_available_rent_budget is False


@pytest.mark.parametrize("changes", [
    dict(calculated_rent_limit_won=0), dict(has_available_rent_budget=False),
    dict(is_monthly_budget_feasible=True), dict(remaining_cashflow_won=0),
    dict(deposit_shortfall_won=100), dict(missing_fields=["x", "x"]),
])
def test_inconsistent_budget(changes):
    with pytest.raises(ValidationError):
        BudgetResult(**(BUDGET | changes))


def test_zero_cashflow_can_be_feasible():
    result = BudgetResult(**(BUDGET | dict(raw_monthly_surplus_won=0, calculated_rent_limit_won=0,
        has_available_rent_budget=False, rent_shortfall_won=0, remaining_cashflow_won=0,
        is_monthly_budget_feasible=True)))
    assert not result.has_available_rent_budget and result.is_monthly_budget_feasible


@pytest.mark.parametrize("changes", [
    dict(housing_types=[]), dict(housing_types=["ONE_ROOM", "ONE_ROOM"]),
    dict(min_area_sqm=50), dict(eligible_region_ids=["invalid"]),
    dict(eligible_region_ids=[REGION, REGION]), dict(commute_evaluation_status="OK"),
    dict(commute_evaluation_status="UNKNOWN"), dict(eligible_region_ids=None),
    dict(desired_rent_won=700_000), dict(as_of_date="2026-02-30"),
])
def test_market_invalid_input(changes):
    with pytest.raises(ValidationError):
        market_input(**changes)


def test_market_unknown_vs_verified_empty():
    unknown = market_input(eligible_region_ids=None, commute_evaluation_status="UNKNOWN")
    unknown.check_result(no_market())
    empty = market_input(eligible_region_ids=[])
    empty.check_result(no_market(market_scope_status="COMPLETE"))
    assert unknown.eligible_region_ids is None and empty.eligible_region_ids == []


def test_market_budget_only_change_keeps_spatial_contract():
    first = HousingContext(**HOUSING)
    second = HousingContext(**(HOUSING | {"desired_rent_won": 900_000}))
    args = dict(region_id=REGION, execution_mode="MARKET_COMPARISON", method_config={}, data_version="trade-v1")
    assert GenerateRepresentativePointsInput.from_context(housing=first, **args) == (
        GenerateRepresentativePointsInput.from_context(housing=second, **args))
    kwargs = dict(eligible_region_ids=[REGION], commute_evaluation_status="COMPLETE",
                  commute_result_ref="routing-1", as_of_date="2026-12-31", data_version="trade-v1")
    one = CompareBudgetToMarketInput.from_contexts(housing=first, budget=BudgetResult(**BUDGET), **kwargs)
    two = CompareBudgetToMarketInput.from_contexts(housing=second,
        budget=BudgetResult(**(BUDGET | dict(raw_monthly_surplus_won=800_000,
                                            calculated_rent_limit_won=800_000))), **kwargs)
    assert one.model_dump(exclude={"calculated_rent_limit_won"}) == two.model_dump(exclude={"calculated_rent_limit_won"})
    old = MarketResult(**MARKET)
    new = MarketResult(**(MARKET | dict(market_budget_gap_won=50_000, budget_status="SUFFICIENT")))
    one.check_result(old)
    two.check_result(new)
    assert old.model_dump(exclude={"market_budget_gap_won", "budget_status"}) == new.model_dump(
        exclude={"market_budget_gap_won", "budget_status"})


@pytest.mark.parametrize("within_time", [30, 40])
def test_spatial_supports_within_maximum(within_time):
    market_input().check_against_spatial(candidates=candidates(REGION, OTHER),
        metrics=[route(time=within_time), route(OTHER, time=41)],
        commute=CommuteContext(**COMMUTE), min_coverage=0.8)


@pytest.mark.parametrize("metrics,ids", [
    ([], [REGION]), ([route(time=41)], [REGION]),
    ([route(status="NO_ROUTE")], [REGION]), ([route(OTHER)], [OTHER]),
    ([route(), route()], [REGION]), ([route()], []),
])
def test_spatial_rejects_invalid_or_incomplete_claim(metrics, ids):
    with pytest.raises(ValueError):
        market_input(eligible_region_ids=ids).check_against_spatial(
            candidates=candidates(REGION), metrics=metrics, commute=CommuteContext(**COMMUTE),
            min_coverage=0.8)


def test_spatial_partial_scope_and_configured_coverage():
    partial = market_input(commute_evaluation_status="PARTIAL")
    partial.check_against_spatial(candidates=candidates(REGION, OTHER), metrics=[route()],
                                  commute=CommuteContext(**COMMUTE), min_coverage=0.8)
    data = route().model_dump()
    data.update(coverage_ratio=0.6, commute_data_status="PARTIAL")
    metric = CommuteMetrics(**data)
    with pytest.raises(ValueError):
        partial.check_against_spatial(candidates=candidates(REGION), metrics=[metric],
                                      commute=CommuteContext(**COMMUTE), min_coverage=0.8)
    partial.check_against_spatial(candidates=candidates(REGION), metrics=[metric],
                                  commute=CommuteContext(**COMMUTE), min_coverage=0.5)


@pytest.mark.parametrize("changes", [dict(sample_count=0), dict(eligible_region_count=0),
    dict(market_scope_status="UNKNOWN"), dict(monthly_rent_q2_won=None),
    dict(budget_status="SUFFICIENT"), dict(monthly_rent_q1_won=900_000)])
def test_market_invalid_output(changes):
    with pytest.raises(ValidationError):
        MarketResult(**(MARKET | changes))


@pytest.mark.parametrize("changes", [dict(eligible_region_count=2),
    dict(market_budget_gap_won=-1), dict(period_end="2027-01-01")])
def test_market_request_result_mismatch(changes):
    with pytest.raises(ValueError):
        market_input().check_result(MarketResult(**(MARKET | changes)))


def test_market_no_cap_can_have_known_quartiles():
    req = market_input(calculated_rent_limit_won=None)
    result = MarketResult(**(MARKET | dict(market_budget_gap_won=None, budget_status=None)))
    req.check_result(result)
    with pytest.raises(ValueError):
        req.check_result(MarketResult(**MARKET))


def test_market_status_and_personal_status_are_distinct():
    market = MarketResult(**MARKET)
    budget = BudgetResult(**BUDGET)
    assert market.budget_status == "SHORT" and budget.is_initial_budget_feasible
    assert budget.has_available_rent_budget


@pytest.mark.parametrize("code", list(BudgetActionCode))
def test_six_approved_actions(code):
    output = SuggestBudgetConditionsOutput(message="test", actions=[dict(key=code, label="test")],
                                           requires_confirmation=True)
    assert output.actions[0].key == code


@pytest.mark.parametrize("changes", [
    dict(actions=[dict(key="EDIT_WEIGHTS", label="bad")]),
    dict(actions=[ACTIONS["actions"][0], ACTIONS["actions"][0]]),
    dict(requires_confirmation=False),
    dict(upper_weights={"housing": 0.7, "commute": 0.2, "life": 0.1}),
])
def test_invalid_actions(changes):
    with pytest.raises(ValidationError):
        SuggestBudgetConditionsOutput(**(ACTIONS | changes))


def test_plan_uses_separate_preparation_savings():
    req = plan_input(savings=200_000)
    assert req.desired_deposit_won == HOUSING["max_deposit_won"]
    assert req.monthly_preparation_savings_won != FINANCE["monthly_target_savings_won"]
    assert plan_input(savings=None).monthly_preparation_savings_won is None


@pytest.mark.parametrize("savings", [0, None])
def test_plan_positive_shortfall_no_known_savings(savings):
    req = plan_input(savings=savings)
    req.check_result(IndependencePlan(**(PLAN | {"preparation_months": None})))
    with pytest.raises(ValueError):
        req.check_result(IndependencePlan(**PLAN))


@pytest.mark.parametrize("changes", [dict(preparation_months=0), dict(initial_funding_shortfall_won=None),
    dict(is_initial_funding_sufficient=True), dict(total_funding_with_reserve_won=1),
    dict(preparation_months=-1)])
def test_plan_invalid_result(changes):
    with pytest.raises(ValidationError):
        IndependencePlan(**(PLAN | changes))


def test_no_shortfall_no_preparation_required():
    result = IndependencePlan(**(PLAN | dict(initial_funding_shortfall_won=0, preparation_months=0,
                                             is_initial_funding_sufficient=True)))
    req = PlanIndependenceInput.from_contexts(
        finance=FinanceProjection(**FINANCE), housing=HousingContext(**HOUSING),
        budget=BudgetResult(**BUDGET), monthly_preparation_savings_won=0)
    req.check_result(result)
    with pytest.raises(ValidationError):
        IndependencePlan(**(result.model_dump() | {"preparation_months": None}))


def test_plan_monthly_feasibility_matches_budget():
    with pytest.raises(ValueError):
        plan_input().check_result(IndependencePlan(**(PLAN | {"is_monthly_budget_feasible": True})))


def test_agent_rejects_arbitrary_action():
    with pytest.raises(ValidationError):
        BudgetAgentOutput(budget_result=BUDGET, market_result=MARKET, independence_plan=None,
                          suggested_actions=[dict(key="EDIT_WEIGHTS", label="bad")], missing_fields=[])


def test_end_to_end_mock_round_trip_and_context_storage():
    req = agent_input("MARKET_COMPARISON", housing_context=HOUSING, commute_context=COMMUTE)
    budget = BudgetResult(**BUDGET)
    CalculateHousingBudgetInput.from_contexts(req.finance_context, req.housing_context).check_result(budget)
    market_req = CompareBudgetToMarketInput.from_contexts(housing=req.housing_context, budget=budget,
        eligible_region_ids=[REGION], commute_evaluation_status="COMPLETE", commute_result_ref="routing-1",
        as_of_date="2026-12-31", data_version="trade-v1")
    market_req.check_against_spatial(candidates=candidates(REGION), metrics=[route()],
                                    commute=req.commute_context, min_coverage=0.8)
    market = MarketResult(**MARKET)
    market_req.check_result(market)
    suggestion = SuggestBudgetConditionsInput(budget_result=budget, market_result=market,
        housing_context=req.housing_context, commute_context=req.commute_context)
    action = SuggestBudgetConditionsOutput(**ACTIONS)
    plan_req = PlanIndependenceInput.from_contexts(finance=req.finance_context,
        housing=req.housing_context, budget=budget, monthly_preparation_savings_won=0)
    plan = IndependencePlan(**(PLAN | dict(initial_funding_shortfall_won=0, preparation_months=0,
                                           is_initial_funding_sufficient=True)))
    plan_req.check_result(plan)
    output = BudgetAgentOutput(budget_result=budget, market_result=market,
        independence_plan=plan, suggested_actions=action.actions, missing_fields=[])
    output.check_against(req)
    for key, pair in {"R1-T01": (budget_input(), budget), "R1-T02": (market_req, market),
                      "R1-T03": (suggestion, action), "R1-T04": (plan_req, plan),
                      "R1": (req, output)}.items():
        input_type, output_type = (AGENT_CONTRACTS if key == "R1" else TOOL_CONTRACTS)[key]
        assert input_type.model_validate_json(pair[0].model_dump_json()) == pair[0]
        assert output_type.model_validate_json(pair[1].model_dump_json()) == pair[1]
        envelope = ToolResult[output_type](status="OK", data=pair[1], warnings=[], error=None,
            meta=dict(request_id="test", trace_id="test", contract_version="2.0",
                      model_version="0.1", data_version="trade-v1", formula_version=None))
        assert type(envelope).model_validate_json(envelope.model_dump_json()) == envelope
    # Proposals don't change confirmed flags or weights; Backend applies user selection separately.
    analysis = AnalysisContext(budget_result=output.budget_result, market_result=output.market_result,
        independence_plan=output.independence_plan, budget_status=market.budget_status,
        economy_first_requested=False, low_cost_search_requested=False, budget_risk_acknowledged=False,
        upper_weights=None, infra_group_weights=None, facility_weights=None, recommendation_result=None)
    assert AnalysisContext.model_validate_json(analysis.model_dump_json()) == analysis
    assert not analysis.low_cost_search_requested and not analysis.economy_first_requested


@pytest.mark.parametrize("field", ["initial_cost_won", "emergency_reserve_won", "total_available_assets_won"])
def test_plan_unknown_inputs_do_not_create_known_funding_shortfall(field):
    req = PlanIndependenceInput.model_validate(plan_input().model_dump() | {field: None})
    with pytest.raises(ValueError):
        req.check_result(IndependencePlan(**PLAN))
    result = IndependencePlan(**(PLAN | dict(required_initial_funding_won=None,
        total_funding_with_reserve_won=None, initial_funding_shortfall_won=None,
        preparation_months=None, is_initial_funding_sufficient=None)))
    req.check_result(result)


def test_plan_known_positive_savings_requires_duration():
    with pytest.raises(ValueError):
        plan_input().check_result(IndependencePlan(**(PLAN | {"preparation_months": None})))
