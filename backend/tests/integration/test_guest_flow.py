"""Integration tests: guest flow."""

from sqlalchemy import select
from backend.app.modules.account.models import AuthSession, User
from backend.app.modules.account.rate_limit import LoginRateLimiter
from backend.app.modules.chats.models import ChatSession
from backend.app.modules.designs.models import Design, DesignCalculation, DesignRevision, RecommendationWeights
from backend.app.modules.guest import router as guest_router
from backend.app.modules.recommendations.models import RecommendationJob
from backend.tests.integration._support import (
    AUTH,
    CONSENT,
    DESIGNS,
    authorization,
    bearer,
    guest_example,
    run_recommendation_job,
)


def test_guest_preview_recalculates_through_member_apis_only_after_consent(client):
    draft, weights = guest_example()
    calculation_url = "/api/v1/guest/designs/calculate"
    recommendation_url = "/api/v1/guest/recommendations"
    spec = client.get("/openapi.json").json()["paths"]
    assert all(not spec[url]["post"].get("security") for url in (calculation_url, recommendation_url))

    guest_budget = client.post(calculation_url, json={"input": draft})
    assert guest_budget.status_code == 200 and guest_budget.headers["Cache-Control"] == "no-store"
    preview = guest_budget.json()["data"]
    assert set(preview) == {"calculation", "data_version", "formula_version"}
    assert preview["calculation"]["shortfall_won"] == 2_240_000 and preview["calculation"]["preparation_months"] is None
    guest_rank = client.post(recommendation_url, json={"input": draft, "weights": weights})
    assert guest_rank.status_code == 200 and guest_rank.headers["Cache-Control"] == "no-store"
    ranked = guest_rank.json()["data"]
    assert set(ranked) == {"lists", "warnings"} and ranked["warnings"][0]["code"] == "FIXTURE_DATA"
    public_list, = ranked["lists"]
    assert public_list["region_scope"] == "SELECTED" and public_list["list_type"] == "DEFAULT"
    assert 1 <= len(public_list["items"]) <= 3
    assert all(set(row) == {"admin_dong_id", "dong_name", "district_name", "total_rank", "score"} for row in public_list["items"])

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
    assert {key: calculated[key] for key in preview} == preview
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
    fields = ("admin_dong_id", "total_rank", "score")
    assert [tuple(row[key] for key in fields) for row in public_list["items"]] == [
        tuple(row[key] for key in fields) for row in member["items"]
    ]


def test_guest_recommendation_limit_fallback_and_errors(client, monkeypatch):
    draft, weights = guest_example()
    calc_url = "/api/v1/guest/designs/calculate"
    reco_url = "/api/v1/guest/recommendations"
    result = client.post(reco_url, json={"input": {**draft, "location": {
        "selected_dong_ids": ["1111051500"], "destination": draft["location"]["destination"], "max_commute_minutes": 40,
    }}, "weights": weights})
    assert result.status_code == 200
    listing, = result.json()["data"]["lists"]
    assert listing["region_scope"] == "SEOUL" and len(listing["items"]) == 3
    missing = client.post(calc_url, json={"input": {**draft, "savings_goal_won": None}})
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "INCOMPLETE_DESIGN"
    invalid = client.post(reco_url, json={"input": {**draft, "location": None}, "weights": weights})
    assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_INPUT"
    monkeypatch.setattr(guest_router, "RECOMMENDATION_TIMEOUT_SECONDS", 0)
    timed_out = client.post(reco_url, json={"input": draft, "weights": weights})
    assert timed_out.status_code == 504 and timed_out.json()["error"]["code"] == "RECOMMENDATION_TIMEOUT"
    client.app.state.guest_limiter = LoginRateLimiter(0)
    for url, body in ((calc_url, {"input": draft}), (reco_url, {"input": draft, "weights": weights})):
        limited = client.post(url, json=body)
        assert limited.status_code == 429 and limited.json()["error"]["code"] == "RATE_LIMITED"


def test_guest_calculation_with_direct_expenses(client):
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

    assert budget["available_monthly_rent"] == 1_770_000
    assert budget["max_deposit"] is None
    assert budget["shortfall_won"] is None

    assert budget["monthly_balance_after_rent_won"] == 1_270_000

    # 비회원 데이터는 DB에 저장하지 않는다.
    with client.app.state.session_factory() as db:
        assert db.scalar(select(Design).limit(1)) is None
        assert db.scalar(
            select(DesignCalculation).limit(1)
        ) is None
