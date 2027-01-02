"""Issue #233 shared Context, DTO and compatibility adapter tests."""
from itertools import permutations
import pytest
from pydantic import ValidationError
from app.core.config import load_weight_presets, load_model_settings
from app.core.enums import LifestyleType
from app.schemas.common import RuntimeContext, ToolResult
from app.schemas.finance import FinanceSnapshot
from app.schemas.recommendation.contexts import (
    FinanceContext, HousingContext, CommuteContext, PriorityContext,
    LifestyleContext, AnalysisContext, UserContext,
)
from app.schemas.recommendation.results import (
    BudgetResult, MarketResult, IndependencePlan, RankedRegion, RecommendationResult,
)
from app.schemas.recommendation.shared import (
    Action, BudgetAction, Evidence, RecommendationToolMeta, RecommendationToolResult,
)
from app.schemas.recommendation.adapters import (
    from_legacy_finance, to_legacy_finance, from_legacy_conditions,
    to_legacy_conditions, with_legacy_weights,
)
from app.schemas.weights import WeightSnapshot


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

REGION = "1111051500"

REGION_SCORE = dict(region_id=REGION, region_name="테스트 동", total_score=80,
                    scores=dict(housing=80, commute=80, life=80),
                    upper_weights=dict(housing=.5, commute=.3, life=.2),
                    within_budget=True, commute_condition_status="WITHIN")

RANKED = REGION_SCORE | dict(rank=1)

GROUPS = load_weight_presets().model_dump(mode="json")["group_presets"]["health"]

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

ANALYSIS = dict(
    budget_result=BUDGET, market_result=MARKET, independence_plan=None,
    budget_status="SHORT", economy_first_requested=False, low_cost_search_requested=False,
    budget_risk_acknowledged=False, upper_weights=None, infra_group_weights=None,
    facility_weights=None, recommendation_result=None,
)
PRIORITY = dict(priority_order=["housing","commute","life"], priority_confirmed=True)
META = dict(request_id="req", trace_id="trace", contract_version="3.1",
            model_version="m1", data_version="d1", formula_version=None)

@pytest.mark.parametrize("model,payload", [
    (FinanceContext,FINANCE), (HousingContext,HOUSING), (CommuteContext,COMMUTE),
    (PriorityContext,PRIORITY), (LifestyleContext,LIFESTYLE), (AnalysisContext,ANALYSIS),
    (UserContext,dict(finance=FINANCE,housing=HOUSING,commute=COMMUTE,priority=PRIORITY,
                      lifestyle=LIFESTYLE,analysis=ANALYSIS,context_version=1,revision_id="r1")),
])
def test_context_json_roundtrip(model,payload):
    value=model.model_validate(payload)
    assert model.model_validate_json(value.model_dump_json()) == value
    assert model.model_json_schema()["type"] == "object"


def test_partial_user_context():
    value=UserContext(context_version=0)
    assert value.finance is None and value.revision_id is None
    with pytest.raises(ValidationError):
        UserContext(context_version=-1)


@pytest.mark.parametrize("ids", [["missing"],["a1"],["u1","u1"]])
def test_context_evidence_validation(ids):
    with pytest.raises(ValidationError):
        LifestyleContext(**(LIFESTYLE | {"evidence_message_ids":ids}))


@pytest.mark.parametrize("method,prompt", [("FINE_TUNED",None),("PROMPT_BASED","p2")])
def test_same_lifestyle_context_for_both_methods(method,prompt):
    value=LifestyleContext(**(LIFESTYLE | dict(inference_method=method,prompt_version=prompt)))
    assert value.inference_method == method


def test_unknown_lifestyle_not_allowed():
    with pytest.raises(ValidationError):
        LifestyleContext(**(LIFESTYLE | {"final_lifestyle_type":"TYPE_02"}))


def test_market_status_mismatch():
    with pytest.raises(ValidationError):
        AnalysisContext(**(ANALYSIS | {"budget_status":"SUFFICIENT"}))


def test_group_and_facility_weights():
    value=AnalysisContext(**(ANALYSIS | {"infra_group_weights":GROUPS,"facility_weights":{"A":0.5,"B":0.5}}))
    assert value.infra_group_weights is not None
    for updates in [{"infra_group_weights":{"health":1}}, {"facility_weights":{"A":0.4}},
                    {"facility_weights":{}},{"facility_weights":{"A":float("nan")}}]:
        with pytest.raises(ValidationError):
            AnalysisContext(**(ANALYSIS | updates))


def test_weights_match_confirmed_priority():
    analysis=ANALYSIS | {"upper_weights":{"housing":.5,"commute":.3,"life":.2}}
    assert UserContext(context_version=0,priority=PRIORITY,analysis=analysis)
    with pytest.raises(ValidationError):
        UserContext(context_version=0,priority=PRIORITY,analysis=analysis | {
            "upper_weights":{"housing":.3,"commute":.5,"life":.2}})


@pytest.mark.parametrize("changes", [{"commute_condition_status":"UNKNOWN"},
                                     {"commute_condition_status":"EXCEEDS"},
                                     {"total_score":None},{"upper_weights":None}])
def test_ranked_requires_evaluable_region(changes):
    with pytest.raises(ValidationError):
        RankedRegion(**(RANKED | changes))


def test_ranked_price_fields_and_result():
    ranked = RankedRegion(**(RANKED | {"monthly_rent_q2_won":650000,"sample_count":30}))
    rec = RecommendationResult(default_list=[ranked],within_budget_list=[ranked],
                               low_cost_list=None,ranked_all=[ranked],unscored_regions=[],excluded_regions=[])
    assert RecommendationResult.model_validate_json(rec.model_dump_json())==rec
    assert ranked.sample_count == 30


def test_no_preparation_period_can_be_null():
    plan=IndependencePlan(required_initial_funding_won=100, total_funding_with_reserve_won=100,
                         initial_funding_shortfall_won=100, preparation_months=None,
                         is_initial_funding_sufficient=False,is_monthly_budget_feasible=None,assumption_notes=[])
    assert plan.preparation_months is None


def test_tool_envelope_backward_compatible():
    base=dict(status="OK",data=BUDGET,warnings=[],error=None,meta=META)
    value=RecommendationToolResult[BudgetResult].model_validate(base)
    assert value.meta.execution_time_ms is None
    assert ToolResult[BudgetResult].model_validate(base).data == value.data
    assert RecommendationToolResult[BudgetResult].model_validate_json(value.model_dump_json())==value
    with pytest.raises(ValidationError):
        RecommendationToolResult[BudgetResult].model_validate(base | {"data":None})
    assert RecommendationToolMeta(**(META | {"execution_time_ms":0})).execution_time_ms==0


def test_action_and_evidence():
    assert BudgetAction(key="PRIORITIZE_HOUSING",label="주거비 우선 고려").key=="PRIORITIZE_HOUSING"
    with pytest.raises(ValidationError):
        BudgetAction(key="EDIT_WEIGHTS",label="임의 조정")
    with pytest.raises(ValidationError):
        Action(key="K",label="선택",weight=.9)
    evidence=Evidence(evidence_id="e1",category="housing",source_ref="sample",data_version="d1",
                      metrics={"q2":650000},limitations=[])
    assert Evidence.model_validate_json(evidence.model_dump_json())==evidence


def test_legacy_finance_roundtrip():
    finance=FinanceContext(**FINANCE)
    old=to_legacy_finance(finance,HousingContext(**HOUSING))
    assert old.monthly_available_income==2500000
    assert old.desired_deposit==10000000
    restored=from_legacy_finance(old,monthly_income_won=2500000,monthly_support_won=0,
                                available_assets_won=15000000,one_time_support_won=0)
    assert restored.total_available_assets_won==finance.total_available_assets_won
    assert restored.initial_cost_won is None
    with pytest.raises(ValidationError):
        from_legacy_finance(old,monthly_income_won=2500000,monthly_support_won=200,
                            available_assets_won=None,one_time_support_won=None)


def test_finance_adapter_does_not_invent_totals():
    with pytest.raises(ValueError):
        to_legacy_finance(FinanceContext(**(FINANCE | {"monthly_available_income_won":None})),
                          HousingContext(**HOUSING))


def test_legacy_conditions_roundtrip():
    settings = load_model_settings().commute
    old = to_legacy_conditions(HousingContext(**HOUSING), CommuteContext(**COMMUTE),
                               revision_id="r1", prioritize_affordability=False,
                               commute_settings=settings)
    housing, commute = from_legacy_conditions(old, destination_name="테스트 직장")
    assert housing.desired_rent_won == old.R_max
    assert old.departure_local == settings.departure_local
    assert "desired_commute_minutes" not in old.model_dump()
    assert "desired_commute_minutes" not in commute.model_dump()
    assert commute.max_commute_minutes == old.max_commute_minutes
    assert "departure_local" not in commute.model_dump()


@pytest.mark.parametrize("field,value", [
    ("departure_local", "08:30"), ("max_transport_cost_won", 1000), ("max_transfers", 1),
])
def test_commute_rejects_removed_user_fields(field, value):
    with pytest.raises(ValidationError):
        CommuteContext(**(COMMUTE | {field: value}))


def test_housing_rejects_preferred_regions():
    with pytest.raises(ValidationError):
        HousingContext(**(HOUSING | {"preferred_region_ids": ["r1"]}))


def test_legacy_ready_weights_projection():
    data=dict(upper={"housing":.5,"commute":.3,"life":.2},group_weights=GROUPS,
              active_group_codes=list(GROUPS),ready=True,weight_version="w1",catalog_version="c1",
              preset_version="p1",weight_rule_version="r1",revision_id="r1")
    snapshot=WeightSnapshot(**data)
    analysis=AnalysisContext(**ANALYSIS)
    projected=with_legacy_weights(analysis,snapshot)
    assert projected.upper_weights==snapshot.upper
    assert analysis.upper_weights is None
    assert projected.facility_weights is None
    with pytest.raises(ValueError):
        with_legacy_weights(analysis,WeightSnapshot(**(data | {"ready":False})))
