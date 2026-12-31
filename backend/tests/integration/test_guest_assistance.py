import json
from collections import Counter
from dataclasses import replace
from uuid import UUID, uuid4

import httpx
import pytest

from backend.app.integrations.model_http import ModelHttpClient
from backend.app.modules.account.rate_limit import LoginRateLimiter
from backend.tests.integration._support import (
    bearer, login, prepare_recommendation, recommendation_items, run_recommendation_job, start_report_recommendation,
)


POLICIES = "/api/v1/policies"
VISITS = "/api/v1/visits/templates"
LEGAL = "/api/v1/guest/legal/ask"
POLICY_SOURCE = "https://policy.example.test/notice"
LEGAL_SOURCE = {
    "source_id": "law-source-1",
    "title": "테스트 법령",
    "reference": "제1조",
    "url": "https://law.example.test/article/1",
    "effective_date": "2025-01-01",
    "data_status": "AVAILABLE",
}


@pytest.fixture
def assistant_models(client, monkeypatch):
    calls = []
    replies = {}
    endpoints = {
        "/internal/v1/policies/search": "public_policy_model",
        "/internal/v1/legal/answer": "guest_legal_model",
    }

    def handle(request):
        path = request.url.path
        body = json.loads(request.content)
        context = body["context"]
        assert request.method == "POST"
        assert request.headers["Authorization"] == "Bearer test-service-token"
        assert request.headers["X-Contract-Version"] == "1.0-draft"
        assert request.headers["X-Request-ID"] == context["request_id"] == context["trace_id"]
        assert context["execution_mode"] == "LIVE"
        calls.append((path, body))
        status, data = replies[endpoints[path]]
        if status == "TIMEOUT":
            raise httpx.ReadTimeout("model timeout", request=request)
        return httpx.Response(200, json={
            "status": status, "data": data, "warnings": [], "error": None,
            "meta": {"request_id": context["request_id"], "trace_id": context["trace_id"],
                     "contract_version": "1.0-draft", "execution_mode": "LIVE",
                     "model_versions": {}, "duration_ms": 1},
        })

    with httpx.Client(transport=httpx.MockTransport(handle)) as http:
        for path, attribute in endpoints.items():
            monkeypatch.setattr(client.app.state, attribute,
                                ModelHttpClient(http, f"https://model.example.test{path}", "test-service-token"))
        settings = replace(client.app.state.settings,
                           guest_legal_source_registry=json.dumps({"article-chunk-1": LEGAL_SOURCE}))
        monkeypatch.setattr(client.app.state, "settings", settings)
        yield calls, replies


def policy_response():
    base = {
        "policy_id": "seoul-1", "title": "청년 주거 지원 테스트", "status": "ALWAYS_OPEN",
        "source_url": POLICY_SOURCE, "age_match": "MET", "category": "RENT",
        "region": "서울", "benefit_summary": "테스트 지원 조건", "region_scope": "SEOUL",
        "internal_pk": "private-key", "criteria": [{"private_field": "test"}],
    }
    return {
        "data_version": "policy-test-v1",
        "policies": [
            base,
            {**base, "policy_id": "district-1", "region_scope": "DISTRICT", "region": "종로구"},
            {**base, "policy_id": "seoul-2", "status": "OPEN", "deadline": "2000-01-01"},
            {**base, "policy_id": "seoul-3", "age_match": "NOT_MET"},
        ],
        "evidence": [{"url": POLICY_SOURCE, "effective_date": "2000-01-01"}],
    }


def legal_response():
    return {
        "legal_answer_status": "ANSWERED", "answer": "확인된 근거를 참고해 주세요.",
        "citations": ["article-chunk-1"], "evidence": [{"evidence_id": "article-chunk-1"}],
        "followup_question": None, "index_version": "test-v1",
        "claim_evidence": [{"claim": "테스트 문장", "evidence_ids": ["article-chunk-1"]}],
    }


def test_policy_guest_filters_and_cursor(client, assistant_models):
    calls, replies = assistant_models
    output = policy_response()
    replies["public_policy_model"] = ("OK", output)
    params = {"region_code": "11110", "age_band": "19-24", "q": "청년 월세", "status": "ALWAYS_OPEN", "limit": 1}
    first = client.get(POLICIES, params=params)
    assert first.status_code == 200, first.text
    assert first.headers["Cache-Control"] == "no-store"
    data = first.json()["data"]
    assert data["data_version"] == "policy-test-v1"
    assert data["policies"][0] == {
        "policy_id": "seoul-1", "title": "청년 주거 지원 테스트", "status": "ALWAYS_OPEN",
        "source_url": POLICY_SOURCE, "age_match": "MET", "category": "RENT", "region": "서울",
        "start_date": None, "deadline": None, "benefit_summary": "테스트 지원 조건",
        "region_scope": "SEOUL", "data_version": "policy-test-v1",
    }
    body = calls[0][1]
    assert body["context"]["actor_type"] == "GUEST"
    assert body["payload"] == {
        "query": "청년 월세", "region_code": "11110", "age_band": "19-24", "top_k": 100,
        "as_of_date": body["payload"]["as_of_date"],
    }
    cursor = data["next_cursor"]
    assert cursor
    second = client.get(POLICIES, params={**params, "cursor": cursor}).json()["data"]
    assert second["next_cursor"] is None
    assert second["policies"][0]["policy_id"] == "district-1"
    assert client.get(POLICIES, params={**params, "cursor": cursor, "q": "다른 검색"}).status_code == 422
    output["data_version"] = "policy-test-v2"
    assert client.get(POLICIES, params={**params, "cursor": cursor}).status_code == 422
    closed = client.get(POLICIES, params={"status": "CLOSED"}).json()["data"]["policies"]
    assert [(row["policy_id"], row["age_match"]) for row in closed] == [("seoul-2", "UNKNOWN")]
    assert client.get(POLICIES, params={"age_band": "40+"}).status_code == 200
    assert calls[-1][1]["payload"]["age_band"] == "40+"


def test_policy_item_id_requires_ownership(client, assistant_models):
    calls, replies = assistant_models
    replies["public_policy_model"] = ("OK", policy_response())
    assert client.get(POLICIES, params={"item_id": str(uuid4())}).status_code == 401
    assert not calls
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = start_report_recommendation(client, owner, revision_id, weight_id)
    assert run_recommendation_job(client)
    lists = recommendation_items(client, owner, job_id)
    item = lists[0]["items"][0]
    params = {"item_id": item["item_id"]}
    assert client.get(POLICIES, headers=owner, params={**params, "region_code": "11110"}).status_code == 422
    assert client.get(POLICIES, headers=bearer(login(client, "456")["tokens"]), params=params).status_code == 404
    owned = client.get(POLICIES, headers=owner, params=params)
    assert owned.status_code == 200, owned.text
    assert calls[-1][1]["context"]["actor_type"] == "MEMBER"
    assert calls[-1][1]["payload"]["region_code"] == item["admin_dong_id"][:5]


def test_policy_empty_data_and_invalid_source(client, assistant_models):
    calls, replies = assistant_models
    assert client.get(POLICIES, params={"age_band": "34-19"}).status_code == 422
    assert client.get(POLICIES, params={"region_code": "11999"}).status_code == 422
    assert not calls
    replies["public_policy_model"] = ("NO_DATA", {"data_version": "empty-v1", "policies": [], "evidence": []})
    assert client.get(POLICIES).json()["data"] == {"data_version": "empty-v1", "policies": [], "next_cursor": None}
    output = policy_response()
    output["evidence"] = [{"url": POLICY_SOURCE, "effective_date": "2999-01-01"}]
    replies["public_policy_model"] = ("OK", output)
    assert client.get(POLICIES).json()["error"]["code"] == "INVALID_POLICY_DATA"


def test_visit_template_and_swagger_are_public(client):
    assert client.get("/docs").status_code == 200
    paths = client.get("/openapi.json").json()["paths"]
    assert {} in paths[POLICIES]["get"]["security"]
    assert {"HTTPBearer": []} in paths[POLICIES]["get"]["security"]
    assert not paths[VISITS]["get"].get("security")
    assert not paths[LEGAL]["post"].get("security")
    data = client.get(VISITS, params={"template_version": 1}).json()["data"]
    assert data == client.get(VISITS).json()["data"]
    assert data["template_version"] == 1
    assert Counter(row["stage"] for row in data["items"]) == {"BEFORE": 3, "DURING": 4, "AFTER": 3}
    assert len({UUID(row["check_id"]) for row in data["items"]}) == 10
    assert all(row["version"] == 1 and row["status"] == "UNCONFIRMED" for row in data["items"])
    assert client.get(VISITS, params={"template_version": 2}).status_code == 404
    assert client.get(VISITS, params={"template_version": 0}).status_code == 422


def test_legal_masks_text_and_resolves_registry_citations(client, assistant_models):
    calls, replies = assistant_models
    replies["guest_legal_model"] = ("OK", legal_response())
    response = client.post(LEGAL, json={"question": "계약 문서를 test@example.test로 받았어요."})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert calls[0][1]["payload"]["question"] == "계약 문서를 [가림]로 받았어요."
    assert calls[0][1]["payload"]["safe_context"] == {}
    data = response.json()["data"]
    assert data["answer_status"] == "ANSWERED" and data["citations"] == [LEGAL_SOURCE]
    assert not data["needs_clarification"] and data["followup_question"] is None


def test_legal_distinguishes_no_evidence_clarification_and_timeout(client, assistant_models):
    _, replies = assistant_models
    question = {"question": "계약 내용을 확인하고 싶어요"}
    replies["guest_legal_model"] = ("NO_DATA", None)
    response = client.post(LEGAL, json=question)
    assert response.status_code == 200
    assert response.json()["data"]["answer_status"] == "NO_EVIDENCE"
    assert response.json()["data"]["citations"] == []
    clarification = {
        **legal_response(), "legal_answer_status": "CLARIFICATION_REQUIRED", "citations": [],
        "claim_evidence": [], "followup_question": "어떤 문구를 확인하고 싶으신가요?",
    }
    replies["guest_legal_model"] = ("NEEDS_INPUT", clarification)
    clarified = client.post(LEGAL, json=question).json()["data"]
    assert clarified["answer_status"] == "CLARIFICATION_REQUIRED"
    assert clarified["needs_clarification"] and clarified["followup_question"] == clarification["followup_question"]
    replies["guest_legal_model"] = ("TIMEOUT", None)
    assert client.post(LEGAL, json=question).status_code == 504


@pytest.mark.parametrize("change", [
    {"evidence": []},
    {"evidence": [{"evidence_id": "article-chunk-1", "effective_date": "2000-01-01"}]},
    {"evidence": [{"evidence_id": "article-chunk-1", "effective_date": "2999-01-01"}]},
    {"citations": ["unknown"], "evidence": [{"evidence_id": "unknown"}], "claim_evidence": [{"evidence_ids": ["unknown"]}]},
    {"claim_evidence": [{"evidence_ids": ["other"]}]},
])
def test_legal_rejects_unverified_evidence(client, assistant_models, change):
    _, replies = assistant_models
    replies["guest_legal_model"] = ("OK", {**legal_response(), **change})
    response = client.post(LEGAL, json={"question": "계약 문구를 확인하고 싶어요"})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "INVALID_LEGAL_EVIDENCE"


def test_assistance_unconfigured_and_rate_limited(client, monkeypatch):
    assert client.get(POLICIES).status_code == 503
    assert client.post(LEGAL, json={"question": "계약 내용을 알고 싶어요"}).status_code == 503
    assert client.post(LEGAL, json={"question": "   "}).status_code == 422
    monkeypatch.setattr(client.app.state, "public_region_limiter", LoginRateLimiter(1))
    monkeypatch.setattr(client.app.state, "guest_limiter", LoginRateLimiter(1))
    assert client.get(VISITS).status_code == 200
    assert client.get(POLICIES).status_code == 429
    question = {"question": "계약 내용을 알고 싶어요"}
    assert client.post(LEGAL, json=question).status_code == 503
    assert client.post(LEGAL, json=question).status_code == 429


def test_guest_assistant_does_not_publish_unverified_legal_answer(client, monkeypatch):
    from backend.app.integrations.model_http import ModelHttpClient

    def respond(request):
        body = json.loads(request.content)
        assert body["chat_type"] == "ASSIST"
        assert "test@example.test" not in body["message"]["text"]
        assert request.headers["Authorization"] == "Bearer test-service-token"
        return httpx.Response(200, json={
            "intent": "LEGAL_QUESTION", "answer_status": "ANSWERED", "legal_answer_status": "ANSWERED",
            "assistant_message": "검증되지 않은 계약 판정", "extracted_values": {}, "field_states": {},
            "next_question_key": None, "target_question_key": None, "handoff_target": None, "tool_results": [],
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        monkeypatch.setattr(client.app.state, "guest_assist_chat", ModelHttpClient(
            http, "https://model.test/internal/v1/chats/assist", "test-service-token",
        ))
        path = "/api/v1/guest/chats/messages"
        response = client.post(path, json={"chatbot_type": "ASSISTANT", "content": "계약 문의 test@example.test"})
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()["data"]
    assert result["legal_answer_status"] == result["answer_status"] == "NO_EVIDENCE"
    assert "검증되지 않은 계약 판정" not in result["assistant_message"]
