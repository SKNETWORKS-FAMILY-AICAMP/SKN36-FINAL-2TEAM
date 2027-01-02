"""Integration tests: guest flow."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from backend.app.integrations.budget_model import BudgetLimitModelClient
from backend.app.modules.account.models import AuthSession, User
from backend.app.modules.account.rate_limit import LoginRateLimiter
from backend.app.modules.chats.models import ChatSession
from backend.app.modules.designs.models import Design, DesignCalculation, DesignRevision, RecommendationWeights
from backend.app.modules.guest import router as guest_router
from backend.app.modules.recommendations.models import RecommendationJob
from backend.app.modules.recommendations.scoring import calculate_weighted_score
from backend.tests.integration._support import (
    AUTH,
    CONSENT,
    DESIGNS,
    authorization,
    bearer,
    guest_example,
    make_supervisor_response,
    run_recommendation_job,
    seed_market_comparison_data,
)


@pytest.fixture
def budget_model_calls(client, monkeypatch):
    calls = []

    def calculate(request):
        assert request.url.path == "/internal/v1/budget/calculate"
        assert request.headers["Authorization"] == "Bearer test-service-token"
        payload = json.loads(request.content)
        calls.append(payload)
        expenses = payload["monthly_expenses_won"]
        savings = payload["monthly_savings_won"]
        surplus = None if expenses is None or savings is None else payload["monthly_income_won"] - expenses - savings
        assets, initial, reserve = (payload[key] for key in ("assets_won", "initial_cost_won", "emergency_reserve_won"))
        deposit_limit = None if None in (assets, initial, reserve) else max(0, assets - initial - reserve)
        return httpx.Response(200, json={
            "status": "PARTIAL" if surplus is None or deposit_limit is None else "OK",
            "data": {
                "calculated_rent_limit_won": None if surplus is None else max(0, surplus),
                "calculated_deposit_limit_won": deposit_limit,
                "raw_monthly_surplus_won": surplus,
                "effective_monthly_living_expenses_won": expenses,
                "living_expense_source": payload["living_expense_source"],
                "monthly_shortfall_won": None if surplus is None else max(0, -surplus),
                "initial_funding_shortfall_won": None,
                "missing_fields": [key for key, value in payload.items() if value is None],
                "formula_version": "2.6",
            },
            "warnings": [],
            "error": None,
        })

    with httpx.Client(transport=httpx.MockTransport(calculate)) as http:
        provider = BudgetLimitModelClient(http, "http://localhost/internal/v1/budget/calculate", "test-service-token")
        monkeypatch.setattr(client.app.state, "budget_limit_provider", provider)
        yield calls


def test_guest_preview_recalculates_through_member_apis_only_after_consent(client, budget_model_calls):
    draft, weights = guest_example()
    calculation_url = "/api/v1/guest/designs/calculate"
    recommendation_url = "/api/v1/guest/recommendations"
    spec = client.get("/openapi.json").json()["paths"]
    assert all(not spec[url]["post"].get("security") for url in (calculation_url, recommendation_url))

    guest_budget = client.post(calculation_url, json={"input": {**draft, "breakdown_confirmed": True}})
    assert guest_budget.status_code == 200 and guest_budget.headers["Cache-Control"] == "no-store"
    preview = guest_budget.json()["data"]
    assert set(preview) == {"calculation", "housing", "data_version", "formula_version"}
    assert preview["formula_version"] == "2.6"
    assert preview["calculation"]["calculated_rent_limit_won"] == 1_770_000
    assert preview["calculation"]["shortfall_won"] is None
    assert preview["calculation"]["preparation_months"] is None
    assert budget_model_calls[0]["living_expense_source"] == "BREAKDOWN_CONFIRMED"
    guest_rank = client.post(recommendation_url, json={"input": draft, "weights": weights})
    assert guest_rank.status_code == 503 and guest_rank.headers["Cache-Control"] == "no-store"

    with client.app.state.session_factory() as db:
        for model in (User, AuthSession, Design, DesignCalculation, DesignRevision, RecommendationWeights, RecommendationJob, ChatSession):
            assert db.scalar(select(model).limit(1)) is None

    auth = authorization(client)
    ticket = client.post(f"{AUTH}/kakao", json=auth)
    assert ticket.status_code == 409 and ticket.json()["error"]["code"] == "CONSENT_REQUIRED"
    signup = {"signup_token": ticket.json()["data"]["signup_token"], "flow_token": auth["flow_token"], "consent": CONSENT}
    assert client.post(f"{AUTH}/kakao", json={**signup, "consent": {**CONSENT, "accepted": False}}).status_code == 422
    registered = client.post(f"{AUTH}/kakao", json=signup)
    assert registered.status_code == 200 and registered.json()["data"]["is_new_user"]
    owner = bearer(registered.json()["data"]["tokens"])
    # Login and service consent do not implicitly import anything. The client
    # proceeds with the existing endpoints only after the user agrees to carry over input.
    assert client.get(DESIGNS, headers=owner).json()["data"]["items"] == []
    created = client.post(DESIGNS, headers=owner, json={"title": "비회원 조건 승계 테스트", **{
        key: draft[key] for key in ("assets", "monthly_income", "income_type")
    }})
    assert created.status_code == 201
    path = f"{DESIGNS}/{created.json()['data']['design']['design_id']}"
    prepared = client.patch(path, headers=owner, json={"version": 1, **{
        key: draft[key] for key in ("emergency_reserve_won", "savings_goal_won")
    }})
    assert prepared.status_code == 200
    version = prepared.json()["data"]["design"]["version"]
    for endpoint, key in (("expenses", "expenses"), ("location", "location"), ("housing-conditions", "housing")):
        saved = client.put(f"{path}/{endpoint}", headers=owner, json={"version": version, key: draft[key]})
        assert saved.status_code == 200, saved.text
        version = saved.json()["data"]["version"]
    calculation = client.post(f"{path}/calculate", headers=owner, json={"version": version})
    assert calculation.status_code == 200
    calculated = calculation.json()["data"]
    assert calculated["calculation"]["available_monthly_rent"] == preview["calculation"]["calculated_rent_limit_won"]
    assert calculated["calculation"]["monthly_balance_after_rent_won"] == (
        preview["calculation"]["monthly_remaining_after_savings"]
    )
    assert calculated["calculation"]["shortfall_won"] == 2_240_000
    confirmation = client.post(f"{path}/revisions", headers=owner, json={
        "version": version, "calculation_id": calculated["calculation_id"],
        "budget_overrun_confirmed": True,
    })
    assert confirmation.status_code == 201
    revision_id = confirmation.json()["data"]["revision"]["revision_id"]
    saved = client.put(f"{path}/weights", headers=owner, json={"version": version, "revision_id": revision_id, "weights": weights})
    assert saved.status_code == 200
    accepted = client.post("/api/v1/recommendations", headers={**owner, "Idempotency-Key": "guest-approved"},
                           json={"revision_id": revision_id, "weight_id": saved.json()["data"]["weight_id"]})
    assert accepted.status_code == 202
    job_id = accepted.json()["data"]["job"]["job_id"]
    assert run_recommendation_job(client)
    member = client.get(f"/api/v1/recommendations/{job_id}/items", headers=owner).json()["data"]["lists"][0]
    assert member["items"]


def test_guest_recommendation_live_public_projection_and_errors(client, monkeypatch):
    draft, weights = guest_example()
    calc_url = "/api/v1/guest/designs/calculate"
    reco_url = "/api/v1/guest/recommendations"
    ranked = [SimpleNamespace(
        candidate=SimpleNamespace(admin_dong_id=code, dong_name="예시동"), total_score=80.123,
    ) for code in ("1162052500", "1162054500", "1159053000", "1111051500")]

    def rank_request(evaluation_id, request, location, weights, *, mode):
        assert mode == "LIVE"
        assert location.destination.longitude == 127.03
        return SimpleNamespace(default_list=ranked, commute_unknown_count=0, unscored=[]), None, None, set()

    provider = SimpleNamespace(
        period_start=date(2026, 1, 1),
        period_end=date(2026, 12, 1),
        binding=SimpleNamespace(data_version="public-test"),
    )
    monkeypatch.setattr(client.app.state, "guest_recommendation_executor",
                        SimpleNamespace(housing_provider=provider, rank_request=rank_request))
    result = client.post(reco_url, json={"input": {**draft, "location": {
        "selected_dong_ids": ["1111051500"], "destination": draft["location"]["destination"], "max_commute_minutes": 40,
    }}, "weights": weights})
    assert result.status_code == 200
    listing, = result.json()["data"]["lists"]
    assert listing["region_scope"] == "SEOUL" and len(listing["items"]) == 3
    assert result.json()["data"]["result_status"] == "OK"
    assert all(set(row) == {"admin_dong_id", "dong_name", "district_name", "total_rank", "score"} for row in listing["items"])
    for count in (1, 0):
        del ranked[count:]
        response = client.post(reco_url, json={"input": draft, "weights": weights})
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["result_status"] == ("OK" if count else "NO_RESULTS")
        assert len(data["lists"][0]["items"]) == count
    invalid = client.post(reco_url, json={"input": {**draft, "location": None}, "weights": weights})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_INPUT"
    monkeypatch.setattr(guest_router, "RECOMMENDATION_TIMEOUT_SECONDS", -client.app.state.settings.model_timeout_seconds)
    timed_out = client.post(reco_url, json={"input": draft, "weights": weights})
    assert timed_out.status_code == 504 and timed_out.json()["error"]["code"] == "RECOMMENDATION_TIMEOUT"
    client.app.state.guest_limiter = LoginRateLimiter(0)
    for url, body in ((calc_url, {"input": draft}), (reco_url, {"input": draft, "weights": weights})):
        limited = client.post(url, json=body)
        assert limited.status_code == 429 and limited.json()["error"]["code"] == "RATE_LIMITED"


def test_guest_calculation_with_direct_expenses(client, budget_model_calls):
    draft, _ = guest_example()

    draft.pop("expenses")

    draft.update({
        "monthly_expenses_won": 430_000,
        "assets": None,
        "emergency_reserve_won": None,
    })

    response = client.post(
        "/api/v1/guest/designs/calculate",
        json={"input": draft},
    )

    assert response.status_code == 200, response.text

    budget = response.json()["data"]["calculation"]

    assert budget["calculated_rent_limit_won"] == 1_770_000
    assert budget["calculated_deposit_limit_won"] is None
    assert budget["shortfall_won"] is None

    assert budget["monthly_remaining"] == 1_570_000
    assert budget["monthly_remaining_after_savings"] == 1_270_000
    assert budget_model_calls[0]["monthly_expenses_won"] == 430_000
    assert "housing" not in budget_model_calls[0]
    assert "location" not in budget_model_calls[0]

    # 비회원 데이터는 DB에 저장하지 않는다.
    with client.app.state.session_factory() as db:
        assert db.scalar(select(Design).limit(1)) is None
        assert db.scalar(
            select(DesignCalculation).limit(1)
        ) is None


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, None),
        ({"monthly_expenses_total_won": 900_000}, None),
        ({"monthly_expenses_total_won": 900_000, "savings_goal_won": 0}, 2_100_000),
        ({"monthly_expenses_total_won": 900_000, "savings_goal_won": 500_000}, 1_600_000),
        ({"monthly_expenses_total_won": 3_100_000, "savings_goal_won": 0}, 0),
        ({"expenses": [{"category": "FOOD", "monthly_amount": 0}], "savings_goal_won": 0}, None),
        ({"expenses": [{"category": "FOOD", "monthly_amount": 0}], "savings_goal_won": 0,
          "breakdown_confirmed": True}, 3_000_000),
    ],
)
def test_guest_budget_before_housing_preserves_missing_values_and_zero(client, budget_model_calls, options, expected):
    response = client.post("/api/v1/guest/designs/calculate", json={"input": {"monthly_income": 3_000_000, **options}})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    budget = data["calculation"]
    assert budget["calculated_rent_limit_won"] == expected
    assert budget["data_status"] == ("MISSING_DATA" if expected is None else "AVAILABLE")
    assert budget["monthly_remaining"] is None
    assert budget["monthly_remaining_after_savings"] is None
    assert budget["initial_cost"] is None
    assert data["housing"] is None
    assert "calculation_id" not in data
    assert budget_model_calls[0]["monthly_savings_won"] == options.get("savings_goal_won")
    if expected == 0:
        assert budget["raw_monthly_surplus_won"] == -100_000
        assert budget["monthly_shortfall_won"] == 100_000


def test_guest_budget_separates_limits_from_desired_housing(client, budget_model_calls):
    body = {"input": {
        "monthly_income": 3_000_000,
        "monthly_expenses_total_won": 900_000,
        "savings_goal_won": 500_000,
        "assets": 8_000_000,
        "other_initial_cost_won": 1_000_000,
        "emergency_reserve_won": 2_000_000,
        "housing": {"max_deposit": 7_000_000, "rent_limit_won": 1_800_000, "housing_types": ["APARTMENT"]},
    }}
    response = client.post("/api/v1/guest/designs/calculate", json=body)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["housing"] == {"max_deposit": 7_000_000, "rent_limit_won": 1_800_000}
    calculation = data["calculation"]
    assert calculation["calculated_rent_limit_won"] == 1_600_000
    assert calculation["calculated_deposit_limit_won"] == 5_000_000
    assert calculation["monthly_remaining"] == 300_000
    assert calculation["monthly_remaining_after_savings"] == -200_000
    assert calculation["initial_cost"] == 8_000_000
    assert calculation["shortfall_won"] == 2_000_000
    assert calculation["preparation_months"] == 4
    assert calculation["brokerage_fee"] == 561_000
    assert calculation["warnings"]
    assert "desired_rent_won" not in budget_model_calls[0]


@pytest.mark.parametrize(
    "draft",
    [
        {},
        {"monthly_income": -1},
        {"monthly_income": 3_000_000, "monthly_expenses_won": -1},
        {"monthly_income": 3_000_000, "monthly_expenses_total_won": 0,
         "expenses": [{"category": "FOOD", "monthly_amount": 0}]},
    ],
)
def test_guest_budget_rejects_invalid_inputs_before_model_call(client, budget_model_calls, draft):
    response = client.post("/api/v1/guest/designs/calculate", json={"input": draft})
    assert response.status_code == 422
    assert not budget_model_calls


def test_guest_budget_requires_configured_model_provider(client):
    response = client.post("/api/v1/guest/designs/calculate", json={"input": {"monthly_income": 0}})
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "BUDGET_PROVIDER_UNAVAILABLE"


@pytest.mark.parametrize(("failure", "status"), [("invalid", 502), ("wrong_amount", 502), ("timeout", 504)])
def test_guest_budget_reports_model_failure(client, monkeypatch, failure, status):
    def fail(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("response timed out", request=request)
        data = {}
        if failure == "wrong_amount":
            data = {
                "calculated_rent_limit_won": 2_000_000,
                "calculated_deposit_limit_won": None,
                "raw_monthly_surplus_won": 2_000_000,
                "effective_monthly_living_expenses_won": 900_000,
                "living_expense_source": "DIRECT",
                "monthly_shortfall_won": 0,
                "initial_funding_shortfall_won": None,
                "missing_fields": [],
                "formula_version": "2.6",
            }
        return httpx.Response(200, json={"status": "OK", "data": data, "warnings": [], "error": None})

    with httpx.Client(transport=httpx.MockTransport(fail)) as http:
        provider = BudgetLimitModelClient(http, "http://localhost/internal/v1/budget/calculate", "test-service-token")
        monkeypatch.setattr(client.app.state, "budget_limit_provider", provider)
        response = client.post("/api/v1/guest/designs/calculate", json={"input": {
            "monthly_income": 3_000_000,
            "monthly_expenses_total_won": 900_000,
            "savings_goal_won": 500_000,
        }})

    assert response.status_code == status
    assert response.headers["Cache-Control"] == "no-store"


def test_guest_market_consumes_api_102_upper_limit_without_cutting_samples(client, budget_model_calls, monkeypatch):
    seed_market_comparison_data(client, active=True)
    monkeypatch.setattr(client.app.state, "settings", replace(client.app.state.settings, guest_market_min_samples=3))
    monkeypatch.setattr(client.app.state, "guest_market_commute", SimpleNamespace(evaluate=lambda *args, **kwargs: {
        "minutes_by_dong": {"1168051000": 30, "1168052100": 60},
        "method_version": "test", "data_version": "release:1",
    }))
    budget = client.post("/api/v1/guest/designs/calculate", json={"input": {
        "monthly_income": 3_000_000, "monthly_expenses_total_won": 1_400_000, "savings_goal_won": 600_000,
    }}).json()["data"]["calculation"]
    body = {
        "calculated_rent_limit_won": budget["calculated_rent_limit_won"],
        "housing": {"max_deposit": 10_000_000, "housing_types": ["APARTMENT"], "rent_limit_won": 10},
        "location": {"destination": {"longitude": 127.03, "latitude": 37.5}, "max_commute_minutes": 40},
    }
    path = "/api/v1/guest/budget/compare"
    low = client.post(path, json=body)
    high = client.post(path, json={**body, "calculated_rent_limit_won": 1_200_000})
    assert low.status_code == high.status_code == 200
    low, high = [response.json()["data"] for response in (low, high)]
    assert low["sample_count"] == high["sample_count"] == 3
    assert low["monthly_rent_q2_won"] == high["monthly_rent_q2_won"] == 1_200_000
    assert (low["comparison_status"], high["comparison_status"]) == ("SHORT", "SUFFICIENT")
    with client.app.state.session_factory() as db:
        assert db.scalar(select(DesignCalculation)) is None


def test_guest_chat_keeps_confirmed_values_and_never_persists(client, monkeypatch):
    def post(payload, response_model, **kwargs):
        assert payload.current_question_key == "savings_goal_won"
        assert payload.chat_type == "RECOMMEND"
        assert payload.recent_messages == []
        return make_supervisor_response(
            extracted_values={"monthly_income": 1, "savings_goal_won": 0},
            next_question_key="housing.max_deposit",
        )

    monkeypatch.setattr(client.app.state, "guest_recommend_chat", SimpleNamespace(post=post))
    response = client.post("/api/v1/guest/chats/messages", json={
        "content": "저축은 없어요", "current_question_key": "savings_goal_won",
        "structured_context": {"monthly_income": 3_000_000}, "field_states": {"monthly_income": "CONFIRMED"},
    })
    assert response.status_code == 200, response.text
    info = response.json()["data"]
    assert info["extracted_values"] == {"savings_goal_won": 0}
    assert info["field_states"] == {"monthly_income": "CONFIRMED", "savings_goal_won": "SUGGESTED"}
    assert info["next_question_key"] == "housing.max_deposit"
    assert "tool_results" not in info
    with client.app.state.session_factory() as db:
        assert db.scalar(select(ChatSession)) is None


def test_guest_lifestyle_returns_evidenced_candidates_and_applies_suggested_weights(client, monkeypatch):
    def classify(payload):
        return {"status": "OK", "error": None, "warnings": [], "data": {
            "candidates": [{"type": "health", "rationale": "운동을 선호합니다.", "evidence_message_ids": ["leisure"]}],
            "missing_categories": [], "followup_question": None,
        }}

    monkeypatch.setattr(client.app.state, "guest_lifestyle_model", SimpleNamespace(classify=classify))
    response = client.post("/api/v1/guest/lifestyle/analyze", json={
        "answers": [{"question_id": "leisure", "answer": "퇴근하면 운동해요."}],
    })
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["candidates"][0]["lifestyle_type"] == "health"
    assert data["candidates"][0]["evidence_quotes"] == ["퇴근하면 운동해요."]
    assert data["suggested_weights"] is None
    monkeypatch.setattr(client.app.state, "settings", replace(
        client.app.state.settings,
        guest_lifestyle_presets='{"version":"test-v1","facility_weights":{"health":{"fitness":1.0}}}',
    ))
    confirmed = client.post("/api/v1/guest/lifestyle/analyze", json={
        "answers": [{"question_id": "leisure", "answer": "퇴근하면 운동해요."}],
        "confirmed_lifestyle_type": "health",
        "priority_order": ["commute", "housing", "life"],
    })
    assert confirmed.status_code == 200, confirmed.text
    suggested = confirmed.json()["data"]["suggested_weights"]
    assert suggested == {
        "housing_cost_weight": 0.30, "commute_weight": 0.50, "facility_weight": 0.20,
        "facility_weights": {"fitness": 1.0},
    }

    def rank_request(evaluation_id, request, location, weights, *, mode):
        assert weights.model_dump() == suggested
        score = calculate_weighted_score((Decimal(20), Decimal(100), Decimal(50)), weights)
        row = SimpleNamespace(candidate=SimpleNamespace(admin_dong_id="1162052500", dong_name="예시동"),
                              total_score=score)
        return SimpleNamespace(default_list=[row], commute_unknown_count=0, unscored=[]), None, None, set()

    provider = SimpleNamespace(period_start=date(2026, 1, 1), period_end=date(2026, 12, 1),
                               binding=SimpleNamespace(data_version="public-test"))
    monkeypatch.setattr(client.app.state, "guest_recommendation_executor",
                        SimpleNamespace(housing_provider=provider, rank_request=rank_request))
    draft, _ = guest_example()
    recommendation = client.post("/api/v1/guest/recommendations", json={"input": draft, "weights": suggested})
    assert recommendation.status_code == 200, recommendation.text
    assert recommendation.json()["data"]["lists"][0]["items"][0]["score"] == 66.0
