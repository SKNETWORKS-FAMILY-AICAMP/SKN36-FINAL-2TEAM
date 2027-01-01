from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo
import json
from os import environ
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from backend.app.config import Settings
from backend.app.integrations.kakao import KakaoClient
from backend.app.main import create_app
from backend.app.worker import _run_v08_queue
from backend.app.db.session import build_engine
from backend.app.modules.contracts.v08_analysis import process_next as process_analysis
from backend.app.modules.account.v08_purge_worker import erase_next, unlink_pending
from backend.app.modules.contracts.v08_document_worker import process_next
from backend.app.modules.reports.v08 import process_next as process_report
from backend.app.modules.market_comparison.trade_repository import V08_TRADE_GROUP_QUERY, load_active_release_id
from backend.app.api.errors import ApiError
from backend.tests.integration._support import (
    CONSENT, REDIRECT, IntegrationBudgetLimitProvider, KakaoStub, authorization, bearer, login,
)
from backend.tests.integration.test_contract_documents import BOX, PDF, run_worker
from backend.tests.integration.test_member_assistant_e2e import model_answer


@pytest.fixture
def v08_client(signing_key):
    api_url = environ.get("V08_TEST_API_URL")
    identity_url = environ.get("V08_TEST_IDENTITY_URL")
    if not api_url or not identity_url:
        pytest.skip("requires isolated PostgreSQL with the V08 API and identity roles")
    settings = Settings(
        database_url=api_url, database_schema_version="v08", database_identity_url=identity_url,
        database_auth_state_key=Fernet.generate_key().decode(), jwt_secret="isolated-v08-integration-test-only",
        database_report_url=environ.get("V08_TEST_REPORT_URL", ""),
        guest_market_min_samples=30,
        database_push_token_key=Fernet.generate_key().decode(),
        database_contract_fields_key=Fernet.generate_key().decode(),
        terms_version="2026-12", privacy_version="2026-11", login_limit_per_minute=100,
        kakao_rest_api_key="test-app", kakao_client_secret="test-secret", kakao_admin_key="test-admin",
        kakao_redirect_uris=(REDIRECT,),
    )
    stub = KakaoStub(signing_key, settings)
    with httpx.Client(transport=httpx.MockTransport(stub.handle)) as provider:
        with TestClient(create_app(settings), base_url="https://testserver") as client:
            client.app.state.kakao = KakaoClient(settings, provider)
            client.app.state.kakao_stub = stub
            yield client


@pytest.fixture
def v08_admin(v08_client):
    admin_url = environ.get("V08_TEST_ADMIN_URL")
    if not admin_url:
        pytest.skip("requires administrator access to the isolated V08 test database")
    api = make_url(v08_client.app.state.settings.database_url)
    admin = make_url(admin_url)
    assert (admin.host, admin.port, admin.database) == (api.host, api.port, api.database)
    engine = build_engine(admin_url)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def reset_worker_pulses(v08_admin):
    def reset(*services):
        with v08_admin.begin() as db:
            db.execute(text("DELETE FROM ops.api_worker_heartbeat WHERE service=ANY(:services)"),
                       {"services": list(services)})

    return reset


@pytest.fixture
def seoul_db_session(v08_client):
    engine = v08_client.app.state.session_factory.kw["bind"]

    def set_timezone(connection):
        connection.exec_driver_sql("SET LOCAL TIME ZONE 'Asia/Seoul'")

    event.listen(engine, "begin", set_timezone)
    try:
        yield
    finally:
        event.remove(engine, "begin", set_timezone)


def test_v08_login_draft_and_rls(v08_client, tmp_path):
    client = v08_client
    suffix = str(uuid4().int % 10**12)
    code = authorization(client, "17" + suffix)
    response = client.post("/api/v1/auth/kakao", json={**code, "consent": CONSENT})
    assert response.status_code == 200, response.text
    login_a = response.json()["data"]
    assert client.post("/api/v1/auth/kakao", json={**code, "consent": CONSENT}).status_code == 401
    headers_a = bearer(login_a["tokens"])
    headers_b = bearer(login(client, "18" + suffix)["tokens"])
    assert client.get("/api/v1/users/me", headers=headers_a).json()["data"]["user"]["user_id"] == login_a["user"]["user_id"]
    age_update = client.patch("/api/v1/users/me", headers=headers_a, json={"age_band": "19-24"})
    assert age_update.status_code == 200, age_update.text
    assert age_update.json()["data"]["user"]["age_band"] == "20_24"
    profile = client.patch("/api/v1/users/me", headers=headers_a,
                           json={"age_band":"35_PLUS","employment_type":"EMPLOYED","household_size":2})
    assert profile.status_code == 200, profile.text
    assert profile.json()["data"]["user"]["age_band"] == "35_PLUS"
    assert client.get("/api/v1/users/me", headers=headers_a).json()["data"]["user"]["household_size"] == 2
    assert client.get("/api/v1/health/ready").status_code == 200
    assert client.get("/api/v1/designs").status_code == 401
    created = client.post("/api/v1/designs", headers=headers_a, json={
        "title": "검증 설계", "assets": 12000000, "monthly_income": 3000000, "income_type": "EXPECTED",
    })
    assert created.status_code == 201, created.text
    design = created.json()["data"]["design"]
    path = f"/api/v1/designs/{design['design_id']}"
    assert client.get(path, headers=headers_b).status_code == 404
    assert client.get("/api/v1/designs", headers=headers_b).json()["data"]["items"] == []
    assert client.get(path, headers=headers_a).json()["data"]["design"]["assets"] == 12000000
    questions_path = path + "/lifestyle/questions"
    draft_request = {"mode": "draft_preferences", "version": 1, "max_questions": 1}
    assert client.post(questions_path, json=draft_request).status_code == 401
    assert client.post(questions_path, headers=headers_b, json=draft_request).status_code == 404
    questions = client.post(questions_path, headers=headers_a, json=draft_request)
    assert questions.status_code == 200, questions.text
    draft_questions = questions.json()["data"]
    assert draft_questions == client.post(questions_path, headers=headers_a, json=draft_request).json()["data"]
    client.app.state.lifestyle_ai = SimpleNamespace(model="test-lifestyle", analyze=lambda answers, facility_codes: {
        "lifestyle_type": "balanced", "rationale": "합성 응답",
        "weights": {"housing_cost_weight": 0.5, "commute_weight": 0.5, "facility_weight": 0},
    })
    suggestion = client.post(path + "/lifestyle/analyze", headers=headers_a, json={
        "mode": "draft_preferences", "version": 1, "question_set_id": draft_questions["question_set_id"],
        "answers": [{"question_id": draft_questions["questions"][0]["question_id"],
                     "answer": draft_questions["questions"][0]["options"][0]}],
    })
    assert suggestion.status_code == 200, suggestion.text
    conditions = client.post(questions_path, headers=headers_a, json={"mode": "conditions"}).json()["data"]
    extracted = client.post(path + "/lifestyle/analyze", headers=headers_a, json={
        "mode": "conditions", "version": 1, "question_set_id": conditions["question_set_id"], "message": "월세 40만원",
    })
    assert extracted.status_code == 200, extracted.text
    assert client.patch(path, headers=headers_a, json={"version": 1, "monthly_income": 3200000}).status_code == 200
    assert client.post(questions_path, headers=headers_a, json=draft_request).status_code == 409
    assert client.patch(path, headers=headers_a, json={"version": 1, "monthly_income": 0}).status_code == 409
    expenses = client.put(path + "/expenses", headers=headers_a, json={"version": 2, "monthly_expenses_won": 650000})
    assert expenses.status_code == 200, expenses.text
    assert client.get(path, headers=headers_a).json()["data"]["monthly_expenses_won"] == 650000
    assert client.post(path + "/missing-expenses/check", headers=headers_a).json()["data"]["is_complete"]
    location = client.put(path + "/location", headers=headers_a, json={"version": 3, "location": {
        "selected_dong_ids": ["1111051500"], "destination": {"longitude": 126.98, "latitude": 37.55},
        "max_commute_minutes": 25, "destination_name": "테스트 목적지",
    }})
    assert location.status_code == 200, location.text
    housing = client.put(path + "/housing-conditions", headers=headers_a, json={"version": 4, "housing": {
        "max_deposit": 10000000, "housing_types": ["APARTMENT"], "min_area_m2": 12.5, "rent_limit_won": 500000,
    }})
    assert housing.status_code == 200, housing.text
    saved = client.get(path, headers=headers_a).json()["data"]
    assert saved["location"]["selected_dong_ids"] == ["1111051500"]
    assert saved["housing"]["min_area_m2"] == 12.5
    assert len(client.get("/api/v1/designs", headers=headers_a).json()["data"]["items"]) == 1
    modified = client.patch(path, headers=headers_a, json={"version": 5, "savings_goal_won": 500000})
    assert modified.status_code == 200, modified.text
    calculation = client.post(path + "/calculate", headers=headers_a, json={"version": 6})
    assert calculation.status_code == 200, calculation.text
    calculation_id = calculation.json()["data"]["calculation_id"]
    assert client.post(path + "/calculate", headers=headers_a, json={"version": 6}).json()["data"]["calculation_id"] == calculation_id
    revision = client.post(path + "/revisions", headers=headers_a,
                           json={"version": 6, "calculation_id": calculation_id, "budget_overrun_confirmed": True})
    assert revision.status_code == 201, revision.text
    revision_id = revision.json()["data"]["revision"]["revision_id"]
    issued = client.post(questions_path, headers=headers_a, json={"revision_id": revision_id, "max_questions": 1})
    assert issued.status_code == 200, issued.text
    assert client.post(questions_path, headers=headers_b, json={"revision_id": revision_id}).status_code == 404
    question_set = issued.json()["data"]
    question = question_set["questions"][0]
    suggestion = client.post(path + "/lifestyle/analyze", headers=headers_a, json={
        "question_set_id": question_set["question_set_id"],
        "answers": [{"question_id": question["question_id"], "answer": question["options"][0]}],
    })
    assert suggestion.status_code == 200, suggestion.text
    proposal = suggestion.json()["data"]
    payload = {"version": 6, "revision_id": revision_id, "weights": proposal["weights"],
               "lifestyle_profile_id": proposal["profile_id"]}
    weight = client.put(path + "/weights", headers=headers_a, json=payload)
    assert weight.status_code == 200, weight.text
    assert client.put(path + "/weights", headers=headers_a, json=payload).json()["data"] == weight.json()["data"]
    assert client.put(path + "/weights", headers=headers_b, json=payload).status_code == 404
    latest = client.get("/api/v1/users/me/weights/latest", headers=headers_a)
    assert latest.json()["data"]["latest"]["weight_id"] == weight.json()["data"]["weight_id"]
    assert client.get(path, headers=headers_a).json()["data"]["active_revision"] == revision.json()["data"]["revision"]
    assert client.get(path + "/revisions", headers=headers_b).status_code == 404
    assert client.get(path + "/revisions", headers=headers_a).json()["data"]["items"] == [revision.json()["data"]["revision"]]
    base_chat = "/api/v1/chats"
    created_chat = client.post(base_chat, headers=headers_a, json={"chat_type": "RECOMMENDATION",
                                                                   "design_id": design["design_id"]})
    assert created_chat.status_code == 201, created_chat.text
    chat_url = base_chat + "/" + created_chat.json()["data"]["chat"]["chat_id"]
    assert client.get(chat_url + "/context", headers=headers_b).status_code == 404
    context = client.patch(chat_url + "/context", headers=headers_a, json={
        "version": 1, "values": {"monthly_income": 3200000}, "item_statuses": {"monthly_income": "CONFIRMED"},
    })
    assert context.status_code == 200, context.text
    assert context.json()["data"]["context"]["values"]["monthly_income"] == 3200000
    assert client.get(chat_url + "/messages", headers=headers_a).json()["data"]["items"] == []
    assert client.delete(chat_url, headers=headers_a).status_code == 204
    created_contract = client.post("/api/v1/contracts", headers=headers_a, json={
        "fields": {"lease_type": "SEMI_JEONSE", "deposit": 20000000, "end_date": "2031-03-01",
                   "clauses": ["합성 자유문"]}, "notification_opt_in": True,
    })
    assert created_contract.status_code == 201, created_contract.text
    contract = created_contract.json()["data"]["contract"]
    contract_url = "/api/v1/contracts/" + contract["contract_id"]
    source_file = tmp_path / "notifications.json"
    source_file.write_text(json.dumps({
        "period_days": 30, "min_samples": 5, "direction": "UP",
        "prices": [{"version": "synthetic-price", "admin_dong_id": "1111051500", "housing_types": ["APARTMENT"],
                    "period_days": 30, "previous": 100, "current": 110, "previous_samples": 5, "current_samples": 5}],
    }), encoding="utf-8")
    client.app.state.settings = replace(client.app.state.settings, notification_sources_file=str(source_file),
                                        contract_standard_catalog=json.dumps({
        "standard_version": "synthetic-1",
        "rules": [{"field_name": "deposit", "expected_fields": {"deposit": 20000000},
                   "evidence": {"evidence_id": "v08-test", "title": "합성 표준", "url": "https://example.test/standard",
                                "excerpt": "격리 테스트용 비교 기준"}}],
    }))
    compared = client.get(contract_url + "/standard-comparison", headers=headers_a)
    assert compared.status_code == 200, compared.text
    assert compared.json()["data"]["items"][0]["status"] == "MATCH"
    assert contract["fields"]["clauses"] == ["합성 자유문"]
    assert client.get("/api/v1/contracts", headers=headers_a).json()["data"]["items"][0]["fields"]["clauses"] == []
    assert client.patch(contract_url, headers=headers_b, json={"version": 1, "notification_opt_in": False}).status_code == 404
    rules_url = "/api/v1/notification-rules"
    assert client.get(rules_url, headers=headers_a).json()["data"]["items"][0]["rule_type"] == "CONTRACT_END"
    assert client.delete(contract_url, headers=headers_a).status_code == 204
    assert client.get(rules_url, headers=headers_a).json()["data"]["items"] == []
    created_rule = client.post(rules_url, headers=headers_a, json={
        "rule_type": "MOVE_IN", "scheduled_at": "2031-06-01T09:00:00+09:00", "title": "이사",
    })
    assert created_rule.status_code == 201, created_rule.text
    rule_url = rules_url + "/" + created_rule.json()["data"]["rule"]["rule_id"]
    assert client.patch(rule_url, headers=headers_a, json={"version": 1, "enabled": False}).status_code == 200
    assert client.patch(rule_url, headers=headers_a, json={"version": 1, "enabled": True}).status_code == 409
    assert client.delete(rule_url, headers=headers_a).status_code == 204
    assert client.get(rules_url, headers=headers_a).json()["data"]["items"] == []
    price = client.post(rules_url + "/price-watch", headers=headers_a, json={
        "admin_dong_id": "1111051500", "threshold_pct": 10, "housing_types": ["APARTMENT"],
    })
    assert price.status_code == 201, price.text
    # The same application pool can serve another request without inheriting the previous UUID.
    with client.app.state.session_factory() as session:
        assert session.scalar(text("SELECT auth.actor()")) is None
        assert session.scalar(text("SELECT count(*) FROM design.designs")) == 0
    policies = client.get("/api/v1/policies")
    assert policies.status_code == 200, policies.text
    assert [row["policy_id"] for row in policies.json()["data"]["policies"]] == ["V08_TEST_PUBLISHED"]
    rule = client.post(rules_url + "/policy-deadline", headers=headers_a,
                       json={"policy_id": "V08_TEST_PUBLISHED", "lead_days": 1})
    assert rule.status_code == 201, rule.text
    assert client.post(rules_url + "/policy-deadline", headers=headers_a,
                       json={"policy_id": "V08_TEST_PRIVATE", "lead_days": 1}).status_code == 404
    notice = uuid4()
    with client.app.state.session_factory() as session:
        session.execute(text("SELECT set_config('app.user_id',:owner,true)"), {"owner": login_a["user"]["user_id"]})
        session.execute(text("""
            INSERT INTO life.notifications(notification_id,user_id,kind,title,due_at)
            VALUES (:id,:owner,'RENT_DUE','합성 월세 알림',now())
        """), {"id": notice, "owner": login_a["user"]["user_id"]})
        session.commit()
    inbox = "/api/v1/notifications"
    assert client.get(inbox, headers=headers_b).json()["data"]["items"] == []
    assert client.post(inbox + "/read-batch", headers=headers_a,
                       json={"notification_ids": [str(notice), str(uuid4())]}).status_code == 404
    assert client.get(inbox, headers=headers_a).json()["data"]["unread_count"] == 1
    assert client.patch(f"{inbox}/{notice}/payment", headers=headers_a,
                        json={"confirmed": True}).json()["data"]["payment_status"] == "CONFIRMED"
    assert client.get(inbox, headers=headers_a).json()["data"]["unread_count"] == 1
    assert client.post(inbox + "/read-all", headers=headers_a).json()["data"]["updated_count"] == 1
    device_body = {"platform": "ANDROID", "push_token": "isolated-" + uuid4().hex}
    device_url = "/api/v1/users/me/devices"
    assert client.post(device_url, headers=headers_a, json=device_body).status_code == 403
    with client.app.state.session_factory() as session:
        session.execute(text("SELECT set_config('app.user_id',:owner,true)"), {"owner": login_a["user"]["user_id"]})
        session.execute(text("""
            INSERT INTO auth.user_consents(user_id,purpose,policy_version) VALUES (:owner,'NOTIFICATION','2026-12')
        """), {"owner": login_a["user"]["user_id"]})
        session.commit()
    device = client.post(device_url, headers=headers_a, json=device_body)
    assert device.status_code == 201, device.text
    assert device_body["push_token"] not in device.text
    device_id = device.json()["data"]["device_id"]
    assert client.post(device_url, headers=headers_a, json=device_body).json()["data"]["device_id"] == device_id
    assert client.delete(f"{device_url}/{device_id}", headers=headers_b).status_code == 404
    rotated = client.post("/api/v1/auth/refresh", json={"refresh_token": login_a["tokens"]["refresh_token"]})
    assert rotated.status_code == 200, rotated.text
    tokens = rotated.json()["data"]["tokens"]
    assert client.get(path, headers=bearer(tokens)).status_code == 200
    with client.app.state.session_factory.begin() as db:
        db.execute(text("SELECT set_config('app.user_id',:owner,true)"), {"owner": login_a["user"]["user_id"]})
        legacy_calc = db.scalar(text("""
            INSERT INTO design.design_results(design_id,draft_version,income_type,monthly_income_won,savings_goal_won,
              expense_mode,total_input_won,calculated_rent_limit_won,initial_cost_won,formula_version)
            SELECT design_id,draft_version,income_type,monthly_income_won,savings_goal_won,
              'TOTAL',650000,500000,12000000,formula_version FROM design.design_results WHERE calculation_id=:calc
            RETURNING calculation_id
        """), {"calc": calculation_id})
        legacy_rev = db.scalar(text("""
            INSERT INTO design.design_revisions(design_id,calculation_id,revision_no,monthly_expenses_total_won,
              destination_name,preferred_dongs,max_deposit_won,rent_limit_won,housing_types,longitude,latitude,commute_limit_min)
            SELECT design_id,:calc,revision_no+1,monthly_expenses_total_won,destination_name,preferred_dongs,
              max_deposit_won,rent_limit_won,housing_types,longitude,latitude,commute_limit_min
            FROM design.design_revisions WHERE revision_id=:revision RETURNING revision_id
        """), {"calc": legacy_calc, "revision": revision_id})
    historical = client.get(path, headers=bearer(tokens)).json()["data"]["active_revision"]
    assert historical["revision_id"] == str(legacy_rev)
    assert historical["calculation"]["available_monthly_rent"] == 500000
    assert "brokerage_fee" not in historical["calculation"]
    assert client.get(path, headers=headers_b).status_code == 404
    assert client.post("/api/v1/auth/logout", headers=bearer(tokens), json={
        "refresh_token": tokens["refresh_token"], "device_id": device_id,
    }).status_code == 200
    assert client.get(path, headers=bearer(tokens)).status_code == 401


def _confirm_recommendable_design(client, owner):
    result = client.post("/api/v1/designs", headers=owner, json={
        "title": "보고서 설계", "assets": 12000000, "monthly_income": 3000000, "income_type": "EXPECTED",
    })
    assert result.status_code == 201, result.text
    path = "/api/v1/designs/" + result.json()["data"]["design"]["design_id"]
    result = client.put(path + "/expenses", headers=owner, json={"version": 1, "monthly_expenses_won": 650000})
    assert result.status_code == 200, result.text
    result = client.put(path + "/housing-conditions", headers=owner, json={"version": 2, "housing": {
        "max_deposit": 10000000, "housing_types": ["APARTMENT"], "min_area_m2": 12.5, "rent_limit_won": 500000,
    }})
    assert result.status_code == 200, result.text
    result = client.patch(path, headers=owner, json={"version": 3, "savings_goal_won": 500000})
    assert result.status_code == 200, result.text
    result = client.put(path + "/location", headers=owner, json={"version": 4, "location": {
        "region_selections": [{"region_level": "SIGUNGU", "region_code": "11110"}],
        "destination": {"longitude": 126.98, "latitude": 37.55},
        "max_commute_minutes": 25, "destination_name": "테스트 목적지",
    }})
    assert result.status_code == 200, result.text
    result = client.post(path + "/calculate", headers=owner, json={"version": 5})
    assert result.status_code == 200, result.text
    result = client.post(path + "/revisions", headers=owner, json={
        "version": 5, "calculation_id": result.json()["data"]["calculation_id"], "budget_overrun_confirmed": True,
    })
    assert result.status_code == 201, result.text
    revision = result.json()["data"]["revision"]["revision_id"]
    return path, revision


def test_v08_report_workflow(v08_client):
    client = v08_client
    settings = client.app.state.settings
    if not settings.database_report_url:
        pytest.skip("requires the isolated V08 report worker role")
    suffix = str(uuid4().int % 10**12)
    owner = bearer(login(client, "21" + suffix)["tokens"])
    other = bearer(login(client, "22" + suffix)["tokens"])
    _, revision = _confirm_recommendable_design(client, owner)
    candidates = "/api/v1/recommendations/candidates"
    assert client.post(candidates, json={"revision_id": revision}).status_code == 401
    assert client.post(candidates, headers=other, json={"revision_id": revision}).status_code == 422
    preview = client.post(candidates, headers=owner, json={"revision_id": revision})
    if environ.get("V08_TEST_ACTIVE_RECOMMENDATION_RELEASE"):
        assert preview.status_code == 200, preview.text
        assert (preview.json()["data"]["candidate_count"], preview.json()["data"]["selected_count"]) == (1, 1)
    else:
        assert preview.status_code == 503, preview.text
    payload = {"revision_id": revision, "title": "합성 보고서"}
    reports = "/api/v1/reports"
    assert client.post(reports, json=payload).status_code == 401
    assert client.post(reports, headers=other, json=payload).status_code == 422
    result = client.post(reports, headers=owner, json=payload)
    assert result.status_code == 202, result.text
    report = result.json()["data"]
    path = reports + "/" + report["report_id"]
    assert report["job"]["status"] == "QUEUED"
    assert client.get(path, headers=owner).status_code == 409
    assert client.get(path + "/status", headers=other).status_code == 404
    engine = build_engine(settings.database_report_url)
    try:
        with sessionmaker(engine)() as db:
            assert process_report(db)
    finally:
        engine.dispose()
    assert client.get(path + "/status", headers=owner).json()["data"]["job"]["status"] == "SUCCEEDED"
    detail = client.get(path + "?version=1", headers=owner)
    assert detail.status_code == 200, detail.text
    assert detail.json()["data"]["content"]["revision_id"] == revision
    assert client.get(path + "?version=2", headers=owner).status_code == 404
    assert client.get(reports, headers=owner).json()["data"]["items"][0]["report_id"] == report["report_id"]
    assert client.get(reports, headers=other).json()["data"]["items"] == []


def test_v08_published_recommendation_and_report(v08_client):
    subject = environ.get("V08_TEST_PUBLISHED_RECOMMENDATION_SUBJECT")
    job_id = environ.get("V08_TEST_PUBLISHED_RECOMMENDATION_JOB")
    revision = environ.get("V08_TEST_PUBLISHED_RECOMMENDATION_REVISION")
    url = v08_client.app.state.settings.database_report_url
    if not all((subject, job_id, revision, url)):
        pytest.skip("requires a published synthetic recommendation in isolated V08 PostgreSQL")
    client = v08_client
    owner = bearer(login(client, subject)["tokens"])
    other = bearer(login(client, "69" + str(uuid4().int % 10**12))["tokens"])
    root = "/api/v1/recommendations/" + job_id
    assert client.get(root + "/items").status_code == 401
    assert client.get(root + "/items", headers=other).status_code == 404
    assert client.get(root, headers=owner).json()["data"]["job"]["status"] == "SUCCEEDED"
    result = client.get(root + "/items", headers=owner)
    assert result.status_code == 200, result.text
    recommendation = result.json()["data"]
    assert recommendation["within_limits_count"] == 1
    assert recommendation["lists"][0]["items"][0]["housing_type_counts"] == {"APARTMENT": 30}
    item = recommendation["lists"][0]["items"][0]["item_id"]
    detail = client.get(f"{root}/items/{item}", headers=owner)
    assert detail.status_code == 200, detail.text
    assert detail.json()["data"]["representative_points"][0]["trade_count"] == 30
    assert client.get(f"{root}/items/{item}", headers=other).status_code == 404
    public_policies = client.get("/api/v1/policies", params={"item_id": item}, headers=owner)
    assert public_policies.status_code == 200, public_policies.text
    assert client.get("/api/v1/policies", params={"item_id": item}, headers=other).status_code == 404

    comparison = {"revision_id": revision, "item_ids": [item]}
    assert client.post("/api/v1/comparisons", json=comparison).status_code == 401
    assert client.post("/api/v1/comparisons", headers=other, json=comparison).status_code == 422
    compared = client.post("/api/v1/comparisons", headers=owner, json=comparison)
    if environ.get("V08_TEST_APPROVED_MARKET_RELEASE"):
        assert compared.status_code == 200, compared.text
        assert compared.json()["data"]["items"][0]["monthly_cost"] == 1050000
    else:
        assert compared.status_code == 503, compared.text

    response = client.post("/api/v1/reports", headers=owner, json={
        "revision_id": revision, "job_id": job_id, "title": "합성 추천 보고서",
    })
    assert response.status_code == 202, response.text
    engine = build_engine(url)
    try:
        with sessionmaker(engine)() as db:
            assert process_report(db)
    finally:
        engine.dispose()
    path = "/api/v1/reports/" + response.json()["data"]["report_id"]
    response = client.get(path, headers=owner)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["content"]["job_id"] == job_id
    assert response.json()["data"]["content"]["recommendations"][0]["items"][0]["item_id"] == item


def test_v08_member_recommendation_snapshots(v08_client):
    subject = environ.get("V08_TEST_PUBLISHED_RECOMMENDATION_SUBJECT")
    job_id = environ.get("V08_TEST_PUBLISHED_RECOMMENDATION_JOB")
    if not subject or not job_id:
        pytest.skip("requires an isolated published recommendation")
    client = v08_client
    owner = bearer(login(client, subject)["tokens"])
    other = bearer(login(client, "62" + str(uuid4().int % 10**12))["tokens"])
    root = "/api/v1/recommendations/" + job_id
    item_id = client.get(root + "/items", headers=owner).json()["data"]["lists"][0]["items"][0]["item_id"]
    routes_path = f"{root}/items/{item_id}/points/1/routes"
    assert client.get(routes_path, headers=other).status_code == 404
    assert client.get(f"{root}/items/{item_id}/points/2/routes", headers=owner).status_code == 404
    routes = client.get(routes_path, headers=owner)
    assert routes.status_code == 200, routes.text
    assert routes.json()["data"]["data_status"] == "ESTIMATED"
    assert routes.json()["data"]["routes"][0]["duration_minutes"] == 20

    other_path = root + "/other-items"
    assert client.get(other_path, params={"region_scope": "SEOUL"}, headers=other).status_code == 404
    assert client.get(other_path, params={"region_scope": "SEOUL", "cursor": "invalid"}, headers=owner).status_code == 400
    rest = client.get(other_path, params={"region_scope": "SEOUL"}, headers=owner)
    assert rest.status_code == 200, rest.text
    assert rest.json()["data"]["items"] == []

    base = "/api/v1/users/me/recommendations"
    detail = f"{base}/{job_id}"
    pin = detail + "/pin"
    pending = environ.get("V08_TEST_FAILED_RECOMMENDATION_JOB")
    assert client.get(base).status_code == 401
    assert client.get(detail, headers=other).status_code == 404
    assert client.put(pin, headers=other).status_code == 404
    if pending:
        assert client.put(f"{base}/{pending}/pin", headers=owner).status_code == 409
    before = client.get(detail, headers=owner)
    assert before.status_code == 200, before.text
    snapshot = before.json()["data"]["recommendation"]
    assert snapshot["top_items"][0]["item_id"] == item_id
    assert snapshot["conditions"]["monthly_income"] == 3000000
    for _ in range(2):
        response = client.put(pin, headers=owner)
        assert response.status_code == 200, response.text
        assert response.json()["data"] == {"job_id": job_id, "pinned": True}
    listing = client.get(base, headers=owner).json()["data"]
    pinned = snapshot | {"pinned": True}
    assert pinned in listing["recent"] and pinned in listing["pinned"]
    assert client.get(base, headers=other).json()["data"]["recent"] == []
    for _ in range(2):
        assert client.delete(pin, headers=owner).json()["data"] == {"job_id": job_id, "pinned": False}
    assert client.get(detail, headers=owner).json()["data"]["recommendation"] == snapshot


def test_v08_recommendation_retry(v08_client):
    subject = environ.get("V08_TEST_PUBLISHED_RECOMMENDATION_SUBJECT")
    failed_job = environ.get("V08_TEST_FAILED_RECOMMENDATION_JOB")
    if not subject or not failed_job:
        pytest.skip("requires a failed synthetic recommendation in isolated V08 PostgreSQL")
    client = v08_client
    owner = bearer(login(client, subject)["tokens"])
    other = bearer(login(client, "73" + str(uuid4().int % 10**12))["tokens"])
    path = f"/api/v1/recommendations/{failed_job}/retry"
    key = {"Idempotency-Key": "v08-retry-integration"}
    assert client.post(path, headers=key).status_code == 401
    assert client.post(path, headers=other | key).status_code == 404
    assert client.post(path, headers=owner | {"Idempotency-Key": "v08-api-200-approved"}).status_code == 409
    first = client.post(path, headers=owner | key)
    assert first.status_code == 202, first.text
    retry = first.json()["data"]["job"]
    assert retry["status"] == "QUEUED" and retry["job_id"] != failed_job
    assert client.post(path, headers=owner | key).json()["data"]["job"] == retry
    assert client.post(path, headers=owner).json()["data"]["job"] == retry
    assert client.post(path, headers=owner | {"Idempotency-Key": "different-key"}).status_code == 409
    assert client.post(f"/api/v1/recommendations/{retry['job_id']}/retry", headers=owner).status_code == 409


def test_v08_recommendation_create(v08_client, reset_worker_pulses):
    subject = environ.get("V08_TEST_PUBLISHED_RECOMMENDATION_SUBJECT")
    revision = environ.get("V08_TEST_PUBLISHED_RECOMMENDATION_REVISION")
    if not subject or not revision:
        pytest.skip("requires confirmed V08 weights and an active synthetic runtime release")
    client = v08_client
    owner = bearer(login(client, subject)["tokens"])
    other = bearer(login(client, "74" + str(uuid4().int % 10**12))["tokens"])
    chats = client.get("/api/v1/chats", headers=owner).json()["data"]["items"]
    old_chat = next(chat for chat in chats if chat["title"] == "V08 이전 대화 검증")
    old_path = f"/api/v1/chats/{old_chat['chat_id']}/messages"
    assert client.get(old_path, headers=other).status_code == 404
    old = client.get(old_path, headers=owner)
    assert old.status_code == 200, old.text
    message = old.json()["data"]["items"][0]
    assert [citation["title"] for citation in message["citations"]] == ["V08 승인 근거"]
    assert message.get("answer_status") is None
    design = client.get("/api/v1/designs", headers=owner).json()["data"]["items"][0]
    archived_design = client.get(f"/api/v1/designs/{design['design_id']}", headers=owner)
    assert archived_design.status_code == 200, archived_design.text
    assert archived_design.json()["data"]["active_revision"]["calculation"]["brokerage_fee"] >= 0
    assert archived_design.json()["data"]["active_revision"]["input"]["budget_overrun_confirmed"] is True
    assert client.get(f"/api/v1/designs/{design['design_id']}", headers=other).status_code == 404
    weights_path = f"/api/v1/designs/{design['design_id']}/weights"
    manual = {"version": design["version"], "revision_id": design["active_revision_id"], "weights": {
        "housing_cost_weight": 0.45, "commute_weight": 0.35, "facility_weight": 0.20,
        "facility_weights": {"hospital": 1.0},
    }}
    pending = manual | {"weights": manual["weights"] | {
        "housing_cost_weight": 0.50, "commute_weight": 0.30,
    }}
    unsupported = client.put(weights_path, headers=owner, json=pending)
    assert unsupported.status_code == 200, unsupported.text
    blocked = client.post("/api/v1/recommendations", headers=owner, json={"revision_id": manual["revision_id"]})
    assert blocked.status_code == 422, blocked.text
    weight = client.put(weights_path, headers=owner, json=manual)
    assert weight.status_code == 200, weight.text
    payload = {"revision_id": manual["revision_id"], "weight_id": weight.json()["data"]["weight_id"]}
    path = "/api/v1/recommendations"
    key = {"Idempotency-Key": str(uuid4())}
    assert client.post(path, json=payload).status_code == 401
    assert client.post(path, headers=other, json=payload).status_code == 422
    created = client.post(path, headers=owner | key, json=payload)
    assert created.status_code == 202, created.text
    assert created.json()["data"]["job"]["status"] == "QUEUED"
    departure = datetime.fromisoformat(created.json()["data"]["job"]["commute_reference_time"]).astimezone(ZoneInfo("Asia/Seoul"))
    assert departure.weekday() < 5 and (departure.hour, departure.minute) == (8, 30)
    assert client.post(path, headers=owner | key, json=payload).json()["data"] == created.json()["data"]
    assert client.post(path, headers=owner | key, json={"revision_id": revision}).status_code == 409
    from backend.app.modules.designs.weights import FACILITY_CODES
    from backend.app.modules.recommendations.v08_worker import process_next as process_recommendation

    worker_url = client.app.state.settings.database_report_url
    client.app.state.settings = replace(client.app.state.settings, database_recommendation_url=worker_url)
    engine = build_engine(worker_url)
    reset_worker_pulses("recommendation")
    assert client.get("/api/v1/health/ready").status_code == 503
    assert client.get("/api/v1/health/live").status_code == 200
    job = created.json()["data"]["job"]["job_id"]
    run_path = f"{path}/{job}"
    assert client.get(run_path + "/items", headers=owner).status_code == 409
    sent = []

    def evaluate(request):
        payload = json.loads(request.content)
        assert "user_id" not in payload["run"] and "destination_name" not in payload["revision"]
        assert payload["revision"]["selected_gu_codes"] == ["11110"]
        sent.append(payload)
        return httpx.Response(200, json={"rows": [{
            "dong": "1111051500", "evaluation_status": "RANKED", "total_rank": 1, "total_score": 50,
            "housing_score": 50, "commute_score": 50, "facility_score": 50,
            "avg_minutes": 20, "within_limits": True,
            "details": {"sample_count": 30, "sample_scope": "ADMIN_DONG", "housing_type_counts": {"APARTMENT": 30},
                        "area_excluded_count": 0, "contributions": {"housing": 22.5, "commute": 17.5, "facility": 10},
                        "facilities": {code: {"count": 1, "score": 50, "status": "OK"} for code in FACILITY_CODES}},
            "points": [{"point_no": 1, "longitude": 126.98, "latitude": 37.55, "point_weight": 1,
                        "trade_count": 30, "access_method": "WALK", "commute_minutes": 20,
                        "calculation_status": "OK", "data_status": "OK"}],
        }]})

    try:
        with httpx.Client(transport=httpx.MockTransport(evaluate)) as evaluator, sessionmaker(engine)() as db:
            for _ in range(8):
                assert process_recommendation(db, evaluator, "https://evaluator.test/v08", "test-token", "test-worker")
                if client.get(run_path, headers=owner).json()["data"]["job"]["status"] != "QUEUED":
                    break
    finally:
        engine.dispose()
    assert sent
    assert client.get("/api/v1/health/ready").status_code == 200
    assert client.get(run_path, headers=owner).json()["data"]["job"]["status"] == "SUCCEEDED"
    assert client.get(run_path + "/items", headers=other).status_code == 404
    listing = client.get(run_path + "/items", headers=owner)
    assert listing.status_code == 200, listing.text
    lists = listing.json()["data"]["lists"]
    assert {(row["region_scope"], row["list_type"]) for row in lists} == {
        ("SEOUL", "DEFAULT"), ("SEOUL", "WITHIN_LIMITS"), ("SELECTED", "DEFAULT"), ("SELECTED", "WITHIN_LIMITS"),
    }
    item = lists[0]["items"][0]["item_id"]
    detail = client.get(run_path + f"/items/{item}", headers=owner)
    assert detail.status_code == 200, detail.text
    assert detail.json()["data"]["representative_points"][0]["trade_count"] == 30


def _install_manual_weight_test_preset(admin):
    from backend.app.modules.designs.lifestyle_group_presets import LIFESTYLE_GROUP_PRESETS

    facilities = {
        "education": ("study_cafe", "bookstore", "academy"), "health": ("hospital", "pharmacy", "fitness"),
        "convenience": ("mart", "laundry", "convenience_store"), "leisure": ("entertainment",),
        "food": ("restaurant", "cafe"), "pet": ("animal_hospital",), "vehicle": ("gas_station",),
    }
    version = "v08-manual-mock"
    with admin.begin() as db:
        if db.scalar(text("SELECT EXISTS(SELECT FROM ref.lifestyle_presets WHERE preset_version=:version)"),
                     {"version": version}):
            return
        db.execute(text("INSERT INTO ref.facility_catalog(catalog_version,code,group_code) VALUES (:version,:code,:group)"),
                   [{"version": version, "group": group, "code": code}
                    for group, codes in facilities.items() for code in codes])
        db.execute(text("""
            INSERT INTO ref.lifestyle_presets(preset_version,lifestyle_type,catalog_version,rule_version,
                source_mode,group_weights,facility_weights)
            VALUES (:version,:kind,:version,:version,'MOCK',CAST(:groups AS jsonb),CAST(:facilities AS jsonb))
        """), [{"version": version, "kind": kind, "groups": json.dumps(weights),
                "facilities": json.dumps({code: weights[group] if code == codes[0] else 0
                                          for group, codes in facilities.items() for code in codes})}
               for kind, weights in LIFESTYLE_GROUP_PRESETS.items()])


def test_v08_new_member_recommendation_uses_saved_manual_weights(v08_client, v08_admin):
    if not environ.get("V08_TEST_ACTIVE_RECOMMENDATION_RELEASE"):
        pytest.skip("requires the isolated recommendation release")
    _install_manual_weight_test_preset(v08_admin)
    client = v08_client
    suffix = str(uuid4().int % 10**12)
    owner = bearer(login(client, "32" + suffix)["tokens"])
    other = bearer(login(client, "33" + suffix)["tokens"])
    path, revision = _confirm_recommendable_design(client, owner)
    payload = {"revision_id": revision}
    assert client.post("/api/v1/recommendations/candidates", headers=owner, json=payload).status_code == 200
    saved = client.put(path + "/weights", headers=owner, json=payload | {"version": 5, "weights": {
        "housing_cost_weight": 0.45, "commute_weight": 0.35, "facility_weight": 0.20,
        "facility_weights": {"hospital": 0.6, "mart": 0.4},
    }})
    assert saved.status_code == 200, saved.text
    weight_id = saved.json()["data"]["weight_id"]
    payload["weight_id"] = weight_id
    url = "/api/v1/recommendations"
    assert client.post(url, headers=other, json=payload).status_code == 422
    headers = owner | {"Idempotency-Key": str(uuid4())}
    created = client.post(url, headers=headers, json=payload)
    assert created.status_code == 202, created.text
    assert created.json()["data"]["job"]["status"] == "QUEUED"
    assert client.post(url, headers=headers, json=payload).json()["data"] == created.json()["data"]
    with v08_admin.begin() as db:
        row = db.execute(text("""
            SELECT w.input_id,w.facility_weights,r.api_requested_weight_id=r.weight_id AS linked
            FROM design.preference_weights w JOIN reco.runs r USING(weight_id)
            WHERE w.weight_id=:weight
        """), {"weight": weight_id}).one()
        db.execute(text("UPDATE ops.jobs SET status='CANCELLED',completed_at=clock_timestamp() WHERE job_id=:job"),
                   {"job": created.json()["data"]["job"]["job_id"]})
        assert row.input_id is None and row.linked
        assert row.facility_weights == {"hospital": 0.6, "mart": 0.4}


def test_v08_readiness_requires_each_declared_worker(v08_client, reset_worker_pulses):
    client = v08_client
    report_url = client.app.state.settings.database_report_url
    document_url = environ.get("V08_TEST_DOCUMENT_URL")
    if not report_url or not document_url:
        pytest.skip("requires isolated report and document service roles")
    client.app.state.settings = replace(client.app.state.settings, v08_required_workers=("report", "document"))
    reset_worker_pulses("report", "document")
    assert client.get("/api/v1/health/ready").status_code == 503
    assert client.get("/api/v1/health/live").status_code == 200
    report = build_engine(report_url)
    document = build_engine(document_url)
    try:
        with pytest.raises(DBAPIError) as denied, report.begin() as db:
            db.execute(text("SELECT ops.api_worker_pulse('document')"))
        assert denied.value.orig.sqlstate == "42501"
        with client.app.state.session_factory.begin() as db:
            with pytest.raises(DBAPIError) as denied, db.begin_nested():
                db.execute(text("SELECT ops.api_worker_pulse('report')"))
            assert denied.value.orig.sqlstate == "42501"
        assert not _run_v08_queue("report", sessionmaker(report), lambda db: False)
        assert client.get("/api/v1/health/ready").status_code == 503
        assert not _run_v08_queue("document", sessionmaker(document), lambda db: False)
        result = client.get("/api/v1/health/ready")
        assert result.status_code == 200, result.text
        assert result.json()["data"] == {"status": "READY"}
    finally:
        report.dispose()
        document.dispose()


def test_v08_chat_turn_replay_and_history(v08_client, seoul_db_session):
    suffix = str(uuid4().int % 10**12)
    owner = bearer(login(v08_client, "27" + suffix)["tokens"])
    other = bearer(login(v08_client, "28" + suffix)["tokens"])
    design = v08_client.post("/api/v1/designs", headers=owner, json={"title": "채팅 증거 설계"})
    assert design.status_code == 201, design.text
    design_id = design.json()["data"]["design"]["design_id"]
    created = v08_client.post("/api/v1/chats", headers=owner,
                              json={"chat_type": "RECOMMENDATION", "design_id": design_id})
    assert created.status_code == 201, created.text
    chat_id = created.json()["data"]["chat"]["chat_id"]
    url = f"/api/v1/chats/{chat_id}/messages"
    message = {"content": "독립 설계를 시작할게요.", "client_message_id": str(uuid4())}
    assert v08_client.post(url, headers=other, json=message).status_code == 404
    response = v08_client.post(url, headers=owner, json=message)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["user_message"]["created_at"].endswith("Z")
    assert v08_client.post(url, headers=owner, json=message).json()["data"] == response.json()["data"]
    assert v08_client.post(url, headers=owner, json=message | {"content": "수정 요청"}).status_code == 409
    assert v08_client.get(url, headers=owner).json()["data"]["items"] == [
        response.json()["data"]["user_message"], response.json()["data"]["assistant_message"],
    ]
    def classify(payload):
        assert [entry.text for entry in payload.messages] == [message["content"]]
        return {"status": "NO_DATA", "data": None, "warnings": [], "error": None}

    v08_client.app.state.lifestyle_model_provider = SimpleNamespace(classify=classify)
    path = f"/api/v1/designs/{design_id}/lifestyle/analyze"
    request = {"mode": "chat_preferences", "version": 1, "chat_id": chat_id, "priority": "commute"}
    assert v08_client.post(path, headers=other, json=request).status_code == 404
    lifestyle = v08_client.post(path, headers=owner, json=request)
    assert lifestyle.status_code == 200, lifestyle.text
    assert lifestyle.json()["data"]["classification_status"] == "NO_DATA"
    v08_client.app.state.assistant_model_provider = SimpleNamespace(
        respond=lambda request: model_answer(status="NO_EVIDENCE"),
    )
    assistant = v08_client.post("/api/v1/chats", headers=owner, json={"chat_type": "ASSISTANT"})
    assert assistant.status_code == 201, assistant.text
    assistant_url = f"/api/v1/chats/{assistant.json()['data']['chat']['chat_id']}/messages"
    result = v08_client.post(assistant_url, headers=owner, json=message)
    assert result.status_code == 200, result.text
    assert result.json()["data"]["assistant_message"]["answer_status"] == "NO_EVIDENCE"
    assert v08_client.get(assistant_url, headers=owner).json()["data"]["items"][1]["answer_status"] == "NO_EVIDENCE"


def test_v08_market_read_uses_approved_view(v08_client):
    from datetime import date

    with v08_client.app.state.session_factory() as db:
        assert db.execute(V08_TRADE_GROUP_QUERY, {
            "release_id": -1, "period_start": date(2026, 1, 1), "period_end": date(2026, 12, 31),
            "housing_types": ["APARTMENT"], "max_deposit_won": 10000000, "filter_area": False,
            "min_area": None, "max_area": None,
        }).all() == []
        if environ.get("V08_TEST_APPROVED_MARKET_RELEASE"):
            assert load_active_release_id(db) > 0
        else:
            with pytest.raises(ApiError) as exc:
                load_active_release_id(db)
            expected = ("MARKET_RELEASE_NOT_APPROVED" if environ.get("V08_TEST_ACTIVE_RECOMMENDATION_RELEASE")
                        else "MARKET_DATA_UNAVAILABLE")
            assert exc.value.code == expected


def test_v08_market_comparison_member_and_guest(v08_client):
    if not environ.get("V08_TEST_APPROVED_MARKET_RELEASE"):
        pytest.skip("requires approved synthetic trades in isolated V08 PostgreSQL")
    client = v08_client
    client.app.state.budget_limit_provider = IntegrationBudgetLimitProvider()
    commute = SimpleNamespace(evaluate=lambda destination, dongs, *, data_version: {
        "minutes_by_dong": {dong: 20 for dong in dongs}, "method_version": "isolated-v08", "data_version": data_version,
    })
    client.app.state.guest_market_commute = commute
    client.app.state.market_commute_provider = commute
    client.app.state.market_comparison_min_samples = 30
    housing = {"max_deposit": 10000000, "housing_types": ["APARTMENT"]}
    location = {"destination": {"longitude": 126.98, "latitude": 37.55}, "max_commute_minutes": 25}
    guest = client.post("/api/v1/guest/budget/compare", json={
        "calculated_rent_limit_won": 500000, "housing": housing, "location": location,
    })
    assert guest.status_code == 200, guest.text
    assert guest.json()["data"]["sample_count"] == 35

    suffix = str(uuid4().int % 10**12)
    owner = bearer(login(client, "71" + suffix)["tokens"])
    other = bearer(login(client, "72" + suffix)["tokens"])
    response = client.post("/api/v1/designs", headers=owner, json={
        "title": "시세 설계", "monthly_income": 3000000, "income_type": "EXPECTED",
    })
    assert response.status_code == 201, response.text
    path = "/api/v1/designs/" + response.json()["data"]["design"]["design_id"]
    response = client.patch(path, headers=owner, json={"version": 1, "savings_goal_won": 600000})
    assert response.status_code == 200, response.text
    response = client.put(path + "/expenses", headers=owner, json={"version": 2, "monthly_expenses_won": 1400000})
    assert response.status_code == 200, response.text
    response = client.put(path + "/housing-conditions", headers=owner, json={"version": 3, "housing": housing})
    assert response.status_code == 200, response.text
    response = client.put(path + "/location", headers=owner, json={"version": 4, "location": location})
    assert response.status_code == 200, response.text
    response = client.post(path + "/calculate", headers=owner, json={"version": 5, "mode": "LIMITS"})
    assert response.status_code == 200, response.text
    payload = {"version": 5, "calculation_id": response.json()["data"]["calculation_id"]}
    endpoint = path + "/budget/compare"
    assert client.post(endpoint, json=payload).status_code == 401
    assert client.post(endpoint, headers=other, json=payload).status_code == 404
    assert client.post(endpoint, headers=owner, json={**payload, "calculation_id": str(uuid4())}).status_code == 409
    member = client.post(endpoint, headers=owner, json=payload)
    assert member.status_code == 200, member.text
    assert member.json()["data"]["sample_count"] == 35


def test_v08_document_reads_are_owner_scoped(v08_client):
    suffix = str(uuid4().int % 10**12)
    user = login(v08_client, "37" + suffix)
    owner = bearer(user["tokens"])
    other = bearer(login(v08_client, "38" + suffix)["tokens"])
    with v08_client.app.state.session_factory() as db:
        db.execute(text("SELECT set_config('app.user_id',:owner,true)"), {"owner": user["user"]["user_id"]})
        document = db.scalar(text("""
            INSERT INTO contract.contract_documents(user_id,object_key,file_digest,expires_at)
            VALUES (:owner,:key,'synthetic-digest',now() + interval '1 hour') RETURNING document_id
        """), {"owner": user["user"]["user_id"], "key": str(uuid4())})
        db.commit()
    base = f"/api/v1/contracts/documents/{document}"
    response = v08_client.get(base + "/status", headers=owner)
    assert response.status_code == 200, response.text
    assert response.json()["data"]["document_status"] == "CHECK_QUEUED"
    assert "object_key" not in response.text and "file_digest" not in response.text
    assert v08_client.get(base + "/mask", headers=owner).json()["data"]["verification_status"] == "PENDING"
    assert v08_client.get(base + "/fields", headers=owner).status_code == 409
    for path in ("/status", "/mask", "/fields"):
        assert v08_client.get(base + path, headers=other).status_code == 404


def test_v08_deletion_reauthentication_and_queue(v08_client):
    account = "47" + str(uuid4().int % 10**12)
    logged_in = login(v08_client, account)
    headers = bearer(logged_in["tokens"])
    assert v08_client.get("/api/v1/users/me/weights/latest", headers=headers).json()["data"]["status"] == "NO_HISTORY"
    code = authorization(v08_client, account, headers=headers)
    path = "/api/v1/users/me/deletion-reauth"
    auth = v08_client.post(path, headers=headers, json=code)
    assert auth.status_code == 200, auth.text
    assert v08_client.post(path, headers=headers, json=code).status_code == 401
    token = auth.json()["data"]["reauth_token"]
    response = v08_client.request("DELETE", "/api/v1/users/me", headers=headers,
                                  json={"confirmation": True, "reauth_token": token})
    assert response.status_code == 202, response.text
    assert v08_client.get("/api/v1/users/me", headers=headers).status_code == 401
    eraser_url = environ.get("V08_TEST_ERASER_URL")
    if eraser_url:
        engine = build_engine(eraser_url)
        try:
            eraser = sessionmaker(engine)
            identity = v08_client.app.state.identity_sessions
            for _ in range(25):
                with identity() as db:
                    if not unlink_pending(db, v08_client.app.state.kakao):
                        break
            for _ in range(25):
                with eraser() as db:
                    if not erase_next(db):
                        break
            with identity() as db:
                assert db.scalar(text("SELECT status FROM auth.users WHERE user_id=:owner"),
                                 {"owner": logged_in["user"]["user_id"]}) == "DELETED"
            assert account in v08_client.app.state.kakao_stub.unlink_calls
        finally:
            engine.dispose()


def test_v08_document_file_workflow(v08_client, tmp_path):
    url = environ.get("V08_TEST_DOCUMENT_URL")
    if not url:
        pytest.skip("requires an isolated PostgreSQL document role")
    client = v08_client
    suffix = str(uuid4().int % 10**12)
    user = login(client, "57" + suffix)
    headers = bearer(user["tokens"])
    other = bearer(login(client, "58" + suffix)["tokens"])
    settings = replace(client.app.state.settings, database_document_url=url, contract_quarantine_dir=str(tmp_path),
                       contract_processor_url="http://127.0.0.1:8100", model_service_token="test-service-token")
    client.app.state.settings = settings
    engine = build_engine(url)
    sessions = sessionmaker(engine)
    root = "/api/v1/contracts/documents"

    def upload():
        res = client.post(root, headers=headers, files={"file": ("synthetic.pdf", PDF, "application/pdf")},
                          data={"consent": '{"accepted":true,"version":"v1"}'})
        assert res.status_code == 202, res.text
        return res.json()["data"]["document_id"]

    try:
        doc = upload()
        path = f"{root}/{doc}"
        assert client.get(path + "/status", headers=other).status_code == 404
        assert client.post(path + "/mask", headers=headers).status_code == 202
        finding = {"kind": "STAMP", "page_no": 1, "bbox": BOX}
        assert run_worker(client, settings, sessions=sessions, process=process_next, findings=[finding])[0]
        report = client.get(path + "/mask", headers=headers).json()["data"]
        check = report["check_version"]
        approval = {"approved": True, "check_version": check, "decisions": []}
        assert client.post(path + "/mask/approve", headers=headers, json=approval).status_code == 422
        approval["decisions"] = [{"finding_id": report["findings"][0]["finding_id"], "decision": "NOT_PERSONAL_INFO"}]
        response = client.post(path + "/mask/approve", headers=headers, json=approval)
        assert response.status_code == 200, response.text
        assert client.post(path + "/extract", headers=headers, json={"check_version": check}).status_code == 202
        assert run_worker(client, settings, sessions=sessions, process=process_next)[0]
        with sessions() as db:
            assert process_next(db, str(tmp_path), None)
        assert not (tmp_path / f"{doc}.bin").exists()
        extracted = client.get(path + "/fields", headers=headers).json()["data"]
        assert extracted["version"] == 1 and not extracted["confirmed"]
        body = {"version": 1, "confirmed": True,
                "fields": extracted["fields"] | {"deposit": 19000000, "clauses": [{"kind": "REPAIR"}]}}
        result = client.put(path + "/fields", headers=headers, json=body)
        assert result.status_code == 200, result.text
        assert result.json()["data"]["version"] == 2
        assert client.put(path + "/fields", headers=headers, json=body).status_code == 409
        reviewer = SimpleNamespace(review=lambda fields, version: {
            "clauses": [{"title": "확인 요청", "explanation": "보증금을 확인해 주세요.", "check_points": [],
                         "standard_difference": None, "citations": [], "data_status": "NOT_VERIFIED"}],
            "warnings": [],
        })
        analysis = path + "/clause-analysis"
        assert client.post(analysis, headers=other).status_code == 404
        queued = client.post(analysis, headers=headers)
        assert queued.status_code == 202, queued.text
        assert client.post(analysis, headers=headers).json()["data"] == queued.json()["data"]
        assert client.get(analysis, headers=headers).status_code == 409
        with sessions() as db:
            assert process_analysis(db, reviewer)
        assert not client.get(analysis, headers=headers).json()["data"]["analysis"]["stale"]
        assert client.put(path + "/fields", headers=headers, json=body | {"version": 2}).status_code == 200
        assert client.get(analysis, headers=headers).json()["data"]["analysis"]["stale"]
        manual = client.post("/api/v1/contracts", headers=headers, json={"fields": {"deposit": 1}})
        assert manual.status_code == 201, manual.text
        manual_id = manual.json()["data"]["contract"]["contract_id"]
        owner_id = user["user"]["user_id"]
        with client.app.state.session_factory.begin() as db:
            db.execute(text("SELECT set_config('app.user_id',:owner,true)"), {"owner": owner_id})
            db.execute(text("""
                INSERT INTO contract.contract_clauses(user_id,contract_id,contract_version,analysis_version,ordinal,safe_text)
                VALUES (:owner,:contract,1,1,1,'기존 정규 특약')
            """), {"owner": owner_id, "contract": manual_id})
        with sessions.begin() as db:
            db.execute(text("""
                INSERT INTO contract.contract_clauses(user_id,document_id,document_version,analysis_version,ordinal,safe_text)
                SELECT user_id,document_id,version,1,1,'교체 문서 정규 특약'
                FROM contract.contract_documents WHERE document_id=:doc
            """), {"doc": doc})
        swap = {"contract_id": manual_id, "document_id": doc}
        assert client.post("/api/v1/contracts", headers=other, json=swap).status_code == 404
        replaced = client.post("/api/v1/contracts", headers=headers, json=swap)
        assert replaced.status_code == 201, replaced.text
        assert replaced.json()["data"]["contract"]["version"] == 2
        assert replaced.json()["data"]["contract"]["fields"]["clauses"][0]["kind"] == "REPAIR"
        contract = replaced.json()["data"]["contract"]["contract_id"]
        assert manual_id == contract
        with sessions() as db:
            versions = db.execute(text("""
                SELECT contract_version,analysis_version FROM contract.contract_clauses
                WHERE contract_id=:contract ORDER BY analysis_version
            """), {"contract": contract}).all()
            assert versions == [(1, 1), (2, 2)]
        analysis = f"/api/v1/contracts/{contract}/clause-analysis"
        assert client.post(analysis, headers=headers, json={"version": 1}).status_code == 409
        assert client.post(analysis, headers=headers, json={"version": 2}).status_code == 202
        with sessions() as db:
            assert process_analysis(db, reviewer)
        assert client.get(analysis, headers=headers).json()["data"]["analysis"]["contract_version"] == 2
        assert client.get(path + "/status", headers=headers).status_code == 404
        delete_id = upload()
        assert client.delete(f"{root}/{delete_id}", headers=other).status_code == 404
        deletion = client.delete(f"{root}/{delete_id}", headers=headers)
        assert deletion.status_code == 204, deletion.text
        assert client.get(f"{root}/{delete_id}/status", headers=headers).status_code == 404
        assert not list(tmp_path.iterdir())
    finally:
        engine.dispose()


def test_v08_v3_recommendation_workflow(v08_client, v08_admin):
    if not environ.get("V08_TEST_APPROVED_MARKET_RELEASE"):
        pytest.skip("requires approved synthetic trades in isolated V08 PostgreSQL")
    from backend.app.integrations.model_http import ModelHttpClient
    from backend.app.integrations.recommendation_model import RecommendationModelClient

    _install_manual_weight_test_preset(v08_admin)
    client = v08_client
    client.app.state.budget_limit_provider = IntegrationBudgetLimitProvider()
    client.app.state.market_comparison_min_samples = 30
    client.app.state.market_commute_provider = SimpleNamespace(evaluate=lambda destination, dongs, *, data_version: {
        "minutes_by_dong": dict.fromkeys(dongs, 20), "method_version": "isolated-v08", "data_version": data_version,
    })
    suffix = str(uuid4().int % 10**12)
    owner = bearer(login(client, "53" + suffix)["tokens"])
    other = bearer(login(client, "54" + suffix)["tokens"])
    created = client.post("/api/v1/designs", headers=owner, json={"title": "Workflow", "monthly_income": 3000000,
                                                               "income_type": "EXPECTED"})
    assert created.status_code == 201, created.text
    design_id = created.json()["data"]["design"]["design_id"]
    path = f"/api/v1/designs/{design_id}"
    housing = {"max_deposit": 10000000, "housing_types": ["APARTMENT"], "rent_limit_won": 350000}
    location = {"destination": {"longitude": 126.98, "latitude": 37.55}, "max_commute_minutes": 25,
                "destination_name": "테스트 목적지"}
    for method, endpoint, version, fields in (
        ("PATCH", "", 1, {"savings_goal_won": 600000}),
        ("PUT", "/expenses", 2, {"monthly_expenses_won": 1400000}),
        ("PUT", "/housing-conditions", 3, {"housing": housing}),
        ("PUT", "/location", 4, {"location": location}),
    ):
        changed = client.request(method, path+endpoint, headers=owner, json={"version": version, **fields})
        assert changed.status_code == 200, changed.text

    made = client.post("/api/v1/chats", headers=owner, json={"chat_type": "RECOMMENDATION", "design_id": design_id})
    assert made.status_code == 201, made.text
    chat = "/api/v1/chats/" + made.json()["data"]["chat"]["chat_id"]
    endpoint = chat + "/recommendation-workflow"
    assert client.get(endpoint).status_code == 401
    assert client.get(endpoint, headers=other).status_code == 404
    assert client.get(endpoint, headers=owner).json()["data"]["current_step"] == 1
    keys = ["monthly_income", "monthly_expenses_won", "savings_goal_won", "housing.max_deposit",
            "housing.housing_types", "housing.rent_limit_won", "location.destination", "location.max_commute_minutes"]
    patched = client.patch(chat + "/context", headers=owner, json={"version": 1, "values": {
        "monthly_income": 3000000, "monthly_expenses_won": 1400000, "savings_goal_won": 600000,
        "housing": housing, "location": location,
    }, "item_statuses": dict.fromkeys(keys, "CONFIRMED")})
    assert patched.status_code == 200, patched.text
    context_version = patched.json()["data"]["context"]["version"]
    calc = client.post(path + "/calculate", headers=owner, json={"version": 5, "mode": "LIMITS"})
    assert calc.status_code == 200, calc.text

    live = client.get(endpoint, headers=owner).json()["data"]

    def submit(name, expected_step, **fields):
        nonlocal live
        reply = client.post(endpoint + "/actions", headers=owner, json={
            "action": name, "context_version": live["context_version"], "workflow_version": live["workflow_version"], **fields,
        })
        assert reply.status_code == 200, reply.text
        live = reply.json()["data"]
        assert live["current_step"] == expected_step

    submit("COMPARE_MARKET", 2)
    assert live["market"]["sample_count"] == 35
    assert live["market"]["monthly_rent_q1_won"] == live["market"]["monthly_rent_q3_won"] == 400000
    assert live["market"]["monthly_rent_q2_won"] == 400000  # Higher than the desired 350,000.
    assert client.post(endpoint+"/actions", headers=owner, json={
        "action": "SET_PRIORITY", "workflow_version": 0, "context_version": context_version,
        "priority_order": ["commute", "life", "housing"],
    }).status_code == 409
    submit("CONFIRM_HOUSING", 3)
    calc = client.post(path + "/calculate", headers=owner, json={"version": 5})
    assert calc.status_code == 200, calc.text
    confirmed = client.post(path+"/revisions", headers=owner, json={
        "version": 5, "calculation_id": calc.json()["data"]["calculation_id"], "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201, confirmed.text
    submit("SET_PRIORITY", 4, priority_order=["commute", "life", "housing"])

    def supervisor(request):
        payload = json.loads(request.content)
        assert payload["current_step"] == 4 and set(payload["user_context"]) == {"context_version", "lifestyle"}
        return httpx.Response(200, json={"message": "운동 습관을 확인했습니다.", "extracted_values": {},
            "missing_fields": [], "updated_fields": [], "actions": [], "requested_tool_calls": [],
            "next_step_proposal": 7, "requires_confirmation": False})

    with httpx.Client(transport=httpx.MockTransport(supervisor)) as mock:
        client.app.state.recommendation_model_provider = RecommendationModelClient(
            mock, "https://model.test/chat", "test", contract_version="3.0",
        )
        turn = client.post(chat+"/messages", headers=owner, json={"content": "매일 운동합니다.",
                                                                "client_message_id": str(uuid4())})
    assert turn.status_code == 200, turn.text
    evidence = turn.json()["data"]["user_message"]["message_id"]
    live = client.get(endpoint, headers=owner).json()["data"]
    submit("CONFIRM_SIGNALS", 5, lifestyle_keywords=["운동"], evidence_message_ids=[evidence])
    submit("CONFIRM_INPUTS", 6)

    def classify(request):
        assert request.headers["X-Contract-Version"] == "3.0"
        payload = json.loads(request.content)
        assert [row["id"] for row in payload["messages"]] == [evidence]
        return httpx.Response(200, json={"status": "OK", "data": {
            "inferred_lifestyle_type": "TYPE_02", "rationale": "운동 발화", "description": "건강형 설명",
            "evidence_message_ids": [evidence], "inference_method": "FINE_TUNED", "model_id": "test",
            "model_version": "workflow-test-1", "prompt_version": None,
        }, "warnings": [], "error": None})

    with httpx.Client(transport=httpx.MockTransport(classify)) as mock:
        client.app.state.recommendation_v3_classifier = ModelHttpClient(mock, "https://model.test/classify", "test")
        submit("CLASSIFY", 6)
    assert live["classification"]["inferred_lifestyle_type"] == "health"
    submit("CONFIRM_LIFESTYLE", 7, final_lifestyle_type="growth", override_description="자기계발을 더 선호합니다.")
    assert live["weights"]["upper_weights"] == {"housing": 0.2, "commute": 0.5, "life": 0.3}
    assert live["weights"]["infra_group_weights"]["education"] == 0.5
    assert live["recommendation_ready"]
    recommendation = {key: live["weights"][key] for key in ("weight_id", "revision_id")}
    queued = client.post("/api/v1/recommendations", headers=owner, json=recommendation)
    assert queued.status_code == 202, queued.text
    from backend.app.modules.designs.weights import FACILITY_CODES
    from backend.app.modules.recommendations.v08_worker import process_next

    def evaluate(request):
        payload = json.loads(request.content)
        assert payload["recommendation_workflow"]["priority_order"] == ["commute", "life", "housing"]
        assert payload["recommendation_workflow"]["infra_group_weights"]["education"] == 0.5
        return httpx.Response(200, json={"rows": [{
            "dong": "1111051500", "evaluation_status": "RANKED", "total_rank": 1, "total_score": 50,
            "housing_score": 50, "commute_score": 50, "facility_score": 50, "avg_minutes": 20, "within_limits": True,
            "details": {"sample_count": 35, "sample_scope": "ADMIN_DONG", "housing_type_counts": {"APARTMENT": 35},
                        "area_excluded_count": 0, "contributions": {"housing": 10, "commute": 25, "facility": 15},
                        "facilities": {code: {"count": 1, "score": 50, "status": "OK"} for code in FACILITY_CODES}},
            "points": [{"point_no": 1, "longitude": 126.98, "latitude": 37.55, "point_weight": 1,
                        "trade_count": 35, "access_method": "WALK", "commute_minutes": 20,
                        "calculation_status": "OK", "data_status": "OK"}],
        }]})

    worker = build_engine(client.app.state.settings.database_report_url)
    job = "/api/v1/recommendations/" + queued.json()["data"]["job"]["job_id"]
    try:
        with httpx.Client(transport=httpx.MockTransport(evaluate)) as mock, sessionmaker(worker)() as db:
            for _ in range(8):
                assert process_next(db, mock, "https://model.test/evaluate", "test", "workflow-test")
                if client.get(job, headers=owner).json()["data"]["job"]["status"] != "QUEUED":
                    break
        listed = client.get(job + "/items", headers=owner)
        assert listed.status_code == 200, listed.text
        assert listed.json()["data"]["lists"][0]["items"][0]["average_commute_minutes"] == 20
    finally:
        worker.dispose()

    queued_again = client.post("/api/v1/recommendations", headers=owner, json=recommendation)
    assert queued_again.status_code == 202, queued_again.text
    stale_job = "/api/v1/recommendations/" + queued_again.json()["data"]["job"]["job_id"]

    def change_during_evaluation(request):
        patched = client.patch(chat+"/context", headers=owner, json={
            "version": live["context_version"], "values": {"housing": {"rent_limit_won": 340000}},
            "item_statuses": {"housing.rent_limit_won": "CONFIRMED"},
        })
        assert patched.status_code == 200, patched.text
        return evaluate(request)

    worker = build_engine(client.app.state.settings.database_report_url)
    try:
        with httpx.Client(transport=httpx.MockTransport(change_during_evaluation)) as mock, sessionmaker(worker)() as db:
            assert process_next(db, mock, "https://model.test/evaluate", "test", "workflow-stale-test")
    finally:
        worker.dispose()
    assert client.get(stale_job, headers=owner).json()["data"]["job"]["error_code"] == "STALE_CONTEXT"
    assert client.get(stale_job + "/items", headers=owner).status_code == 409
    assert client.post("/api/v1/recommendations", headers=owner, json=recommendation).status_code == 409
    assert not client.get(endpoint, headers=owner).json()["data"]["recommendation_ready"]
