from datetime import UTC, datetime, timedelta
from os import environ
from uuid import uuid4

import jwt
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from backend.app.db.session import build_engine
from backend.app.modules.reports.pdf import process_next_pdf
from backend.app.modules.reports.v08 import process_next
from backend.tests.integration._support import bearer, login
from backend.tests.integration.test_v08_cutover import v08_client


@pytest.fixture
def isolated_admin():
    configured = environ.get("V08_TEST_ADMIN_URL")
    if not configured:
        pytest.skip("requires the isolated PostgreSQL administrator test URL")
    url = make_url(configured)
    assert url.host in {"127.0.0.1", "::1", "localhost"} and url.database == "escapehome_dev_v08"
    engine = build_engine(configured)
    try:
        yield engine
    finally:
        engine.dispose()


def member(client):
    session = login(client, "26" + str(uuid4().int % 10**12))
    return session["user"]["user_id"], bearer(session["tokens"])


def test_policy_details_bookmarks_and_consent(v08_client, isolated_admin):
    client = v08_client
    _, owner = member(client)
    _, other = member(client)
    policy = "/api/v1/policies/V08_TEST_PUBLISHED"
    user_path = "/api/v1/users/me"
    profile = user_path + "/policy-profile"
    condition = str(uuid4())
    with isolated_admin.begin() as db:
        db.execute(text("""
            INSERT INTO policy.policy_eligibility(condition_id,policy_id,field_code,operator,operands,description,locator)
            SELECT :condition,policy_id,'applicant_homeless_scope','EQ',ARRAY['HOUSEHOLD'],'합성 요건','공고 1절'
            FROM policy.youth_policies WHERE policy_key='V08_TEST_PUBLISHED' AND version='1'
        """), {"condition": condition})
    assert client.get(policy).status_code == 401
    assert client.get("/api/v1/policies/V08_TEST_PRIVATE", headers=owner).status_code == 404
    details = client.get(policy, headers=owner)
    assert details.status_code == 200, details.text
    assert condition in {item["question_id"] for item in details.json()["data"]["questions"]}
    for _ in range(2):
        assert client.put(policy + "/bookmark", headers=owner).status_code == 200
    saved = client.get(user_path + "/policy-bookmarks", headers=owner).json()["data"]["items"]
    assert [item["policy_id"] for item in saved] == ["V08_TEST_PUBLISHED"]
    assert client.get(user_path + "/policy-bookmarks", headers=other).json()["data"]["items"] == []
    assert client.delete(policy + "/bookmark", headers=owner).status_code == 204
    guide = client.post(policy + "/document-draft", headers=owner, json={"policy_version": "1"})
    assert guide.status_code == 200, guide.text
    assert guide.json()["data"]["citations"][0]["url"] == "https://example.test/policy"
    assert client.post(policy + "/document-draft", headers=owner, json={"policy_version": "old"}).status_code == 409

    assert client.put(profile, headers=owner, json={"applicant_homeless_scope": "HOUSEHOLD"}).status_code == 422
    response = client.put(profile, headers=owner, json={"consent": {"accepted": True, "version": "2026-11"},
                                                       "applicant_homeless_scope": "HOUSEHOLD"})
    assert response.status_code == 200, response.text
    assert client.get(profile, headers=owner).json()["data"]["consent"]["accepted"] is True
    assert client.get(profile, headers=other).json()["data"]["profile"] is None
    eligibility = policy + "/eligibility-check"
    checked = client.post(eligibility, headers=owner, json={"use_saved_profile": True, "policy_version": "1"})
    assert checked.status_code == 200, checked.text
    assert next(item for item in checked.json()["data"]["conditions"] if item["condition_id"] == condition)["status"] == "MET"
    transient = client.post(eligibility, headers=owner, json={"answers": [{"question_id": condition, "value": "NONE"}]})
    assert next(item for item in transient.json()["data"]["conditions"] if item["condition_id"] == condition)["status"] == "NOT_MET"
    assert client.get(profile, headers=owner).json()["data"]["profile"]["applicant_homeless_scope"] == "HOUSEHOLD"
    assert client.delete(profile, headers=owner).status_code == 204
    assert client.get(profile, headers=owner).json()["data"] == {"profile": None, "consent": None}
    after = client.post(eligibility, headers=owner, json={"use_saved_profile": True})
    assert next(item for item in after.json()["data"]["conditions"] if item["condition_id"] == condition)["status"] == "UNKNOWN"
    with isolated_admin.begin() as db:
        db.execute(text("DELETE FROM policy.policy_eligibility WHERE condition_id=:id"), {"id": condition})


def test_visit_lifecycle_and_versions(v08_client):
    client = v08_client
    _, owner = member(client)
    _, other = member(client)
    path = "/api/v1/visits"
    assert client.get(path).status_code == 401
    templates = client.get(path + "/templates").json()["data"]
    request = {"title": "합성 방문", "template_version": templates["template_version"]}
    assert client.post(path, headers=owner, json=request | {"item_id": str(uuid4())}).status_code == 404
    response = client.post(path, headers=owner, json=request)
    assert response.status_code == 201, response.text
    created = response.json()["data"]["visit"]
    detail_path = path + "/" + created["visit_id"]
    assert client.get(path, headers=other).json()["data"]["items"] == []
    assert client.get(detail_path, headers=other).status_code == 404
    detail = client.get(detail_path, headers=owner).json()["data"]
    assert len(detail["checks"]) == len(templates["items"])
    assert {item["stage"] for item in detail["checks"]} == {"BEFORE", "DURING", "AFTER"}
    check = detail["checks"][0]
    check_path = detail_path + "/checks/" + check["check_id"]
    update = client.patch(check_path, headers=owner, json={"version": 1, "status": "NEEDS_REVIEW", "note": "추가 확인"})
    assert update.status_code == 200, update.text
    assert update.json()["data"]["check"]["version"] == 2
    assert client.patch(check_path, headers=owner, json={"version": 1, "status": "CONFIRMED"}).status_code == 409
    summary = client.get(detail_path + "/summary", headers=owner).json()["data"]["summary"]
    assert summary["needs_review_count"] == 1
    assert summary["unconfirmed_count"] == summary["total_count"] - 1
    assert client.patch(detail_path, headers=owner, json={"version": 1, "memo": "방문 전체 메모"}).status_code == 200
    assert client.patch(detail_path, headers=owner, json={"version": 1, "memo": None}).status_code == 409
    assert client.delete(detail_path, headers=other).status_code == 404
    assert client.delete(detail_path, headers=owner).status_code == 204
    assert client.get(detail_path, headers=owner).status_code == 404


def _revision(client, owner, income):
    created = client.post("/api/v1/designs", headers=owner, json={
        "title": "보고서 검증", "assets": 12000000, "monthly_income": income, "income_type": "EXPECTED",
    })
    assert created.status_code == 201, created.text
    root = "/api/v1/designs/" + created.json()["data"]["design"]["design_id"]
    for method, suffix, body in (
        ("PUT", "/expenses", {"version": 1, "monthly_expenses_won": 650000}),
        ("PUT", "/housing-conditions", {"version": 2, "housing": {
            "max_deposit": 10000000, "housing_types": ["APARTMENT"], "min_area_m2": 12.5, "rent_limit_won": 500000,
        }}),
        ("PATCH", "", {"version": 3, "savings_goal_won": 500000}),
        ("PUT", "/location", {"version": 4, "location": {
            "region_selections": [{"region_level": "SIGUNGU", "region_code": "11110"}],
            "destination": {"longitude": 126.98, "latitude": 37.55},
            "max_commute_minutes": 25, "destination_name": "합성 목적지",
        }}),
    ):
        response = client.request(method, root + suffix, headers=owner, json=body)
        assert response.status_code == 200, response.text
    calculated = client.post(root + "/calculate", headers=owner, json={"version": 5})
    assert calculated.status_code == 200, calculated.text
    confirmed = client.post(root + "/revisions", headers=owner, json={
        "version": 5, "calculation_id": calculated.json()["data"]["calculation_id"], "budget_overrun_confirmed": True,
    })
    assert confirmed.status_code == 201, confirmed.text
    return confirmed.json()["data"]["revision"]["revision_id"]


def test_report_versions_compare_and_private_pdf(v08_client):
    client = v08_client
    worker_url = client.app.state.settings.database_report_url
    if not worker_url:
        pytest.skip("requires an isolated report worker")
    _, owner = member(client)
    _, other = member(client)
    first = _revision(client, owner, 3000000)
    second = _revision(client, owner, 3600000)
    reports = "/api/v1/reports"
    root = client.post(reports, headers=owner, json={"title": "합성 보고서", "revision_id": first})
    assert root.status_code == 202, root.text
    report_id = root.json()["data"]["report_id"]
    path = reports + "/" + report_id
    engine = build_engine(worker_url)
    try:
        with sessionmaker(engine)() as db:
            assert process_next(db)
            version = client.post(path + "/versions", headers=owner, json={"revision_id": second})
            assert version.status_code == 202, version.text
            assert client.post(path + "/versions", headers=owner, json={"revision_id": second}).status_code == 409
            assert client.get(path, headers=owner).json()["data"]["content"]["version"] == 1
            assert client.get(path + "/status", headers=owner).json()["data"]["job"]["status"] == "QUEUED"
            assert process_next(db)
            old = client.get(path, headers=owner, params={"version": 1}).json()["data"]["content"]
            latest = client.get(path, headers=owner).json()["data"]["content"]
            assert (old["revision_id"], latest["revision_id"], latest["version"]) == (first, second, 2)
            comparison = client.get(path + "/versions/compare", headers=owner,
                                    params={"from_version": 1, "to_version": 2})
            assert comparison.status_code == 200, comparison.text
            assert comparison.json()["data"]["changes"]
            separate = client.post(reports, headers=owner, json={"title": "별도 보고서", "revision_id": second})
            assert separate.status_code == 202, separate.text
            assert process_next(db)
            separate_id = separate.json()["data"]["report_id"]
            compared = client.get(reports + "/compare", headers=owner, params={"report_ids": [report_id, separate_id]})
            assert compared.status_code == 200, compared.text
            assert client.get(reports + "/compare", headers=other,
                              params={"report_ids": [report_id, separate_id]}).status_code == 404
            pdf_path = path + "/pdf"
            job = client.post(pdf_path, headers=owner, json={"version": 1})
            assert job.status_code == 202, job.text
            job_id = job.json()["data"]["job"]["job_id"]
            assert client.post(pdf_path, headers=owner, json={"version": 1}).json()["data"]["job"]["job_id"] == job_id
            assert client.get(pdf_path, headers=owner, params={"version": 1}).status_code == 409
            assert process_next_pdf(db)
            linked = client.get(pdf_path, headers=owner, params={"version": 1})
            assert linked.status_code == 200, linked.text
            url = linked.json()["data"]["download_url"]
            assert client.get(url).status_code == 401
            assert client.get(url, headers=other).status_code == 403
            owner_id = client.get("/api/v1/users/me", headers=owner).json()["data"]["user"]["user_id"]
            expired = jwt.encode({"aud": "report-pdf", "sub": owner_id, "report": report_id,
                                  "version": 1, "exp": datetime.now(UTC) - timedelta(seconds=1)},
                                 client.app.state.settings.jwt_secret, algorithm="HS256")
            assert client.get(pdf_path + "/download", headers=owner, params={"token": expired}).status_code == 403
            downloaded = client.get(url, headers=owner)
            assert downloaded.status_code == 200 and downloaded.content.startswith(b"%PDF")
            assert client.get("/api/v1/jobs/" + job_id, headers=owner).json()["data"]["job"]["status"] == "SUCCEEDED"
            assert client.get("/api/v1/jobs/" + job_id, headers=other).status_code == 404
    finally:
        engine.dispose()


def test_operator_data_runs_allowlist_and_retry(v08_client, isolated_admin):
    client = v08_client
    operator_id, operator = member(client)
    _, regular = member(client)
    dataset = "synthetic_policy_" + uuid4().hex[:12]
    path = "/api/v1/admin/data-runs"
    with isolated_admin.begin() as db:
        db.execute(text("INSERT INTO ops.api_data_operators VALUES (:user)"), {"user": operator_id})
        db.execute(text("INSERT INTO ops.api_data_inputs VALUES (:dataset,'VALIDATE','s3://synthetic/manifest.json')"),
                   {"dataset": dataset})
    assert client.get(path).status_code == 401
    assert client.get(path, headers=regular).status_code == 403
    assert client.post(path, headers=operator, json={"dataset": dataset, "stage": "COLLECT"}).status_code == 422
    request = {"dataset": dataset, "stage": "VALIDATE"}
    queued = client.post(path, headers=operator, json=request)
    assert queued.status_code == 202, queued.text
    identifier = queued.json()["data"]["run"]["run_id"]
    assert "manifest_uri" not in queued.json()["data"]["run"]
    assert client.post(path, headers=operator, json=request).status_code == 409
    assert client.get("/api/v1/jobs/" + identifier, headers=regular).status_code == 404
    assert client.get("/api/v1/jobs/" + identifier, headers=operator).json()["data"]["job"]["status"] == "QUEUED"
    retry = path + "/" + identifier + "/retry"
    assert client.post(retry, headers=operator).status_code == 409
    with isolated_admin.begin() as db:
        db.execute(text("""
            UPDATE ops.data_runs SET status='FAILED',finished_at=clock_timestamp(),error_code='SYNTHETIC'
            WHERE data_run_id=:id
        """), {"id": identifier})
    retried = client.post(retry, headers=operator)
    assert retried.status_code == 202, retried.text
    assert retried.json()["data"]["run"]["retry_of"] == identifier
    assert client.post(retry, headers=operator).status_code == 409
    results = client.get(path, headers=operator, params={"dataset": dataset}).json()["data"]["items"]
    assert {value["status"] for value in results} == {"FAILED", "QUEUED"}
    assert all("error_code" not in value for value in results)
