import itertools
import json
from types import SimpleNamespace

import httpx
import pytest

from backend.app.api.errors import ApiError
from backend.app.integrations.model_http import ModelHttpClient
from backend.app.integrations.recommendation_model import RecommendationModelClient
from backend.app.modules.chats.model_contract import ModelMessage, ModelStructuredContext, SupervisorRequest
from backend.app.modules.chats.schemas import DraftInput
from backend.app.modules.chats.workflow import _choose_budget, _classify
from backend.app.modules.chats.workflow_schemas import ClassificationInput, WorkflowAction, WorkflowState
from backend.app.modules.chats.workflow_weights import upper_weights
from backend.app.modules.market_comparison.schemas import MarketCoordinate, MarketScope
from backend.app.modules.recommendations.shared_spatial import SharedSpatialTools, SpatialContext
from backend.app.modules.recommendations.v08_worker import _attach_low_cost_list


@pytest.mark.parametrize("order", tuple(itertools.permutations(("housing", "commute", "life"))))
def test_fixed_priority_weights(order):
    assert [upper_weights(order)[key] for key in order] == [0.5, 0.3, 0.2]


@pytest.mark.parametrize("choice", ("SEARCH_LOW_COST", "PRIORITIZE_HOUSING", "RELAX_CONDITIONS",
                                    "ADD_SUPPORT", "PLAN_INDEPENDENCE", "KEEP_CONDITIONS"))
def test_budget_choice_does_not_conflate_market_shortfall_with_monthly_feasibility(choice):
    state = WorkflowState()
    budget = SimpleNamespace(result=SimpleNamespace(raw_monthly_surplus_won=-100_000),
                             calculation_input=SimpleNamespace(initial_cost_won=100_000, assets_won=1_300_000,
                                                               emergency_reserve_won=200_000))
    body = WorkflowAction(action="CHOOSE_BUDGET_RESPONSE", context_version=1, workflow_version=0,
                          budget_choice=choice, monthly_preparation_savings_won=333_333)
    _choose_budget(state, body, budget, SimpleNamespace(max_deposit_won=2_000_000))
    assert state.budget_choice == choice
    if choice == "PLAN_INDEPENDENCE":
        assert state.preparation_plan.preparation_months == 4
        assert state.preparation_plan.is_monthly_budget_feasible is False
        assert state.preparation_plan.plan_status == "NOT_FEASIBLE"
    else:
        assert state.preparation_plan is None


def test_v3_supervisor_extracts_only_step_fields_and_treats_proposals_as_advice():
    def respond(request):
        assert request.headers["X-Contract-Version"] == "3.0"
        payload = json.loads(request.content)
        assert payload["current_step"] == 1 and payload["context_version"] == 3
        return httpx.Response(200, json={"message": "소득을 확인해 주세요.", "extracted_values": {
            "finance": {"monthly_income_won": 0, "monthly_support_won": 100000},
            "housing": {"desired_rent_won": 800000},
        }, "missing_fields": [], "updated_fields": ["monthly_income_won"], "actions": [],
            "requested_tool_calls": [{"id": "R3-T04"}], "next_step_proposal": 7, "requires_confirmation": True})
    payload = SupervisorRequest(message=ModelMessage(id="m", role="user", text="소득이 없어요"),
                                chat_type="RECOMMEND", current_question_key="monthly_income", available_actions=["COLLECT"],
                                structured_context=ModelStructuredContext(values=DraftInput()),
                                workflow_context={"current_step": 1, "context_version": 3})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        model = RecommendationModelClient(client, "https://model.test/chat", "test", contract_version="3.0")
        result = model.respond(payload)
    assert result.extracted_values.monthly_income == 0
    assert result.extracted_values.monthly_support_won == 100000
    assert result.extracted_values.housing is None
    assert not result.tool_results and result.next_question_key == "monthly_income"


@pytest.mark.parametrize("status,code", [(200, None), (503, "MODEL_PROVIDER_UNAVAILABLE"), (504, "MODEL_TIMEOUT")])
def test_model_health_check_http_contract(status, code):
    def respond(request):
        assert request.method == "GET" and not request.content
        assert request.headers["Authorization"] == "Bearer test"
        if status == 504:
            raise httpx.ReadTimeout("timeout", request=request)
        return httpx.Response(status)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        model = ModelHttpClient(client, "https://model.test/health/ready", "test")
        if code:
            with pytest.raises(ApiError) as error:
                model.probe()
            assert error.value.code == code
        else:
            model.probe()


@pytest.mark.parametrize("mode", ["MARKET_COMPARISON", "RECOMMENDATION"])
def test_spatial_tools_share_point_and_commute_contract_without_market_rent_filter(mode):
    paths = []
    dong = "1111051500"
    point = {"point_id": "p1", "point_no": 1, "latitude": 37.5, "longitude": 127., "weight": 1., "source_trade_count": 8}

    def respond(request):
        path = request.url.path
        paths.append(path)
        payload = json.loads(request.content)
        assert request.headers["X-Contract-Version"] == "3.0"
        if path == "/candidate":
            assert payload["execution_mode"] == mode
            data = {"candidate_region_ids": [dong], "candidate_count": 1, "excluded_regions": [], "scope_status": "COMPLETE"}
        elif path == "/points":
            assert payload["execution_mode"] == mode
            if mode == "MARKET_COMPARISON":
                assert "desired_rent_won" not in payload
            else:
                assert payload["desired_rent_won"] == 350000
            data = {"region_id": dong, "points": [point], "matching_trade_count": 8, "point_status": "OK",
                    "condition_key": "scope-1", "method_version": "rep-1", "warnings": []}
        else:
            assert payload["points"] == [point]
            data = {"region_id": dong, "point_results": [{"point_id": "p1", "duration_minutes": 20,
                    "fare_won": None, "transfer_count": None, "route_status": "OK"}],
                    "average_minutes": 20, "min_minutes": 20, "max_minutes": 20, "average_fare_won": None,
                    "average_transfers": None, "coverage_ratio": 1, "commute_data_status": "OK", "network_version": "net-1"}
        return httpx.Response(200, json={"status": "OK", "data": data, "warnings": ["MOCK_DATA"], "error": None,
                                         "meta": {"data_version": "release:1"}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        tools = SharedSpatialTools(*(ModelHttpClient(client, "https://model.test/"+path, "test")
                                    for path in ("candidate", "points", "metrics")))
        results = tools.evaluate(SpatialContext(eligible_region_ids=[dong], execution_mode=mode, data_version="release:1"),
                                 MarketScope(housing_types=["APARTMENT"], max_deposit_won=10000000,
                                             min_area_m2=None, max_area_m2=None, max_commute_minutes=25,
                                             destination=MarketCoordinate(lat=37.55, lon=126.98)),
                                 routing_mode="TRANSIT", departure_local="2027-01-04T08:30:00+09:00",
                                 network_version="net-1", representative_method_version="rep-1", desired_rent_won=350000)
    assert results[dong][1].average_minutes == 20
    assert paths == ["/candidate", "/points", "/metrics"]


def test_price_list_requires_opt_in_and_approved_version_without_changing_default_rank():
    row = {"dong": "1111051500", "evaluation_status": "RANKED", "total_rank": 5,
           "details": {"sample_count": 35, "market_monthly_rent_q2_won": 350000}}
    with pytest.raises(ValueError):
        _attach_low_cost_list([row], [row["dong"]], {})
    _attach_low_cost_list([row], [row["dong"]], {"low_cost_policy_version": "policy-v1",
                                                "recommendation_workflow": {"low_cost_search_requested": True}})
    assert row["total_rank"] == 5 and row["details"]["api_low_cost"]["rank"] == 1


def test_classification_rejects_forged_evidence():
    from uuid import uuid4

    evidence = uuid4()
    payload = ClassificationInput(messages=[ModelMessage(id=str(evidence), role="user", text="산책을 해요")],
                                  lifestyle_keywords=["산책"], evidence_message_ids=[evidence])
    result = {"status": "OK", "data": {"inferred_lifestyle_type": "TYPE_02", "rationale": "분류 이유",
              "description": "생활유형 설명", "evidence_message_ids": [str(uuid4())],
              "inference_method": "PROMPT_BASED", "model_id": "model", "model_version": "1", "prompt_version": "p1"},
              "warnings": [], "error": None}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=result))) as client:
        with pytest.raises(ApiError) as error:
            _classify(ModelHttpClient(client, "https://model.test/classify", "test"), payload)
    assert error.value.code == "INVALID_LIFESTYLE_RESPONSE"
