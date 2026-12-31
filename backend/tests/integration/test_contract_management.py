from dataclasses import replace
from datetime import date
import json
from os import environ
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select

from backend.app.config import Settings
from backend.app.integrations.kakao import KakaoClient
from backend.app.main import create_app
from backend.app.modules.contracts.management_models import ClauseAnalysisJob, ContractReminder
from backend.app.modules.contracts.processor import local_processor_base
from backend.app.modules.contracts.review_worker import ContractReviewer, process_next_analysis
from backend.tests.integration._support import KakaoStub, REDIRECT, bearer, login
from backend.tests.integration.test_contract_documents import CONSENT, PDF, run_worker


ROOT = "/api/v1/contracts"
FIELDS = {"lease_type": "MONTHLY", "deposit": 20000000, "end_date": "2027-12-31",
          "clauses": ["직접 입력 특약"]}


def test_openapi_requires_member_for_all_nine_endpoints(client):
    operations = {
        ROOT: {"get", "post"},
        ROOT + "/{contract_id}": {"patch", "delete"},
        ROOT + "/{contract_id}/clause-analysis": {"get", "post"},
        ROOT + "/{contract_id}/standard-comparison": {"get"},
        ROOT + "/documents/{document_id}/clause-analysis": {"get", "post"},
    }
    paths = client.get("/openapi.json").json()["paths"]
    for path, methods in operations.items():
        for method in methods:
            assert paths[path][method]["security"] == [{"HTTPBearer": []}]
            assert client.request(method, path.replace("{contract_id}", str(uuid4()))
                                  .replace("{document_id}", str(uuid4()))).status_code == 401
    assert ROOT + "/documents/{document_id}/pages" not in paths


def _configure(client, root):
    settings = replace(
        client.app.state.settings, contract_quarantine_dir=str(root), contract_processor_url="http://127.0.0.1:8100",
        model_service_token="test-service-token", contract_standard_catalog=json.dumps({
            "standard_version": "synthetic-v1", "rules": [
                {
                    "field_name": field, "expected_fields": expected, "evidence": {
                        "evidence_id": f"example-{field}", "title": "합성 기준", "url": "https://example.test/standard",
                        "excerpt": "비교 로직 테스트 전용 데이터입니다.",
                    },
                }
                for field, expected in [
                    ("lease_type", {"lease_type": "MONTHLY_RENT"}), ("deposit", {"deposit": 10000000}),
                    ("monthly_rent", {"monthly_rent": 500000}),
                ]
            ],
        }),
    )
    client.app.state.settings = settings
    return settings


def _analyze(client, settings, *, fail=False, review_status="COMPLETE"):
    def response(request):
        assert request.url.path == "/internal/v1/contracts/review"
        data = json.loads(request.content)
        context, payload = data["context"], data["payload"]
        assert context["actor_type"] == "MEMBER"
        assert set(payload) == {"confirmed_fields", "evidence", "field_schema_version", "confirmed_field_version"}
        assert "직접 입력 특약" not in str(payload)
        if fail:
            return httpx.Response(503)
        findings = [
            {"title": "테스트 특약", "explanation": "조건을 확인하세요.", "check_points": ["조건 확인"],
             "standard_difference": "합성 비교 기준과 다릅니다.", "evidence_ids": ["example-deposit"]},
            {"title": "근거 없음", "explanation": "검증되지 않은 설명", "check_points": [],
             "standard_difference": "검증되지 않은 차이", "evidence_ids": ["unknown"]},
        ]
        return httpx.Response(200, json={
            "status": "OK", "data": {"findings": findings, "missing_fields": [], "review_status": review_status,
                                     "disclaimer": "전문가 확인이 필요합니다."},
            "warnings": [], "error": None,
            "meta": {"request_id": context["request_id"], "trace_id": context["trace_id"],
                     "contract_version": request.headers["X-Contract-Version"], "execution_mode": "LIVE",
                     "model_versions": {}, "duration_ms": 1},
        })

    with httpx.Client(transport=httpx.MockTransport(response)) as model:
        reviewer = ContractReviewer(model, settings, local_processor_base(settings))
        with client.app.state.session_factory() as db:
            return process_next_analysis(db, reviewer)


def test_m011_unknown_review_is_not_presented_as_verified(client, tmp_path):
    settings = _configure(client, tmp_path)
    auth = bearer(login(client)["tokens"])
    created = client.post(ROOT, headers=auth, json={"fields": FIELDS})
    assert created.status_code == 201, created.text
    contract_id = created.json()["data"]["contract"]["contract_id"]
    path = f"{ROOT}/{contract_id}/clause-analysis"
    assert client.post(path, headers=auth, json={"version": 1}).status_code == 202
    assert _analyze(client, settings, review_status="UNKNOWN")
    response = client.get(path, headers=auth)
    assert response.status_code == 200, response.text
    for clause in response.json()["data"]["analysis"]["clauses"]:
        assert clause["data_status"] == "NOT_VERIFIED"
        assert not clause["citations"] and clause["standard_difference"] is None


def _document(client, auth, settings):
    original = client.post(ROOT + "/documents", files={"file": ("fixture.pdf", PDF, "application/pdf")},
                           data={"consent": CONSENT}, headers=auth)
    assert original.status_code == 202, original.text
    path = f"{ROOT}/documents/{original.json()['data']['document_id']}"
    assert client.post(path + "/clause-analysis", headers=auth).status_code == 409
    assert run_worker(client, settings)[0]
    approved = client.post(path + "/mask/approve", headers=auth,
                           json={"check_version": 1, "approved": True, "decisions": []})
    assert approved.status_code == 200, approved.text
    assert client.post(path + "/extract", headers=auth, json={"check_version": 1}).status_code == 202
    assert run_worker(client, settings)[0]
    extracted = client.get(path + "/fields", headers=auth).json()["data"]
    assert client.post(path + "/clause-analysis", headers=auth).status_code == 409
    confirmation = {"version": extracted["version"], "fields": extracted["fields"], "confirmed": True}
    assert client.put(path + "/fields", headers=auth, json=confirmation).status_code == 200
    return path, confirmation


def _exercise_flow(client, root):
    settings = _configure(client, root)
    auth = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])
    doc, confirmation = _document(client, auth, settings)
    doc_analysis = doc + "/clause-analysis"
    assert client.get(doc_analysis, headers=auth).status_code == 404
    assert client.post(doc_analysis, headers=other).status_code == 404
    queued = client.post(doc_analysis, headers=auth)
    assert queued.status_code == 202, queued.text
    assert client.post(doc_analysis, headers=auth).json()["data"] == queued.json()["data"]
    assert client.get(doc_analysis, headers=auth).status_code == 409
    assert _analyze(client, settings)
    result = client.get(doc_analysis, headers=auth).json()["data"]["analysis"]
    verified, unverified = result["clauses"]
    assert result["document_version"] == 1 and not result["stale"]
    assert verified["data_status"] == "AVAILABLE" and verified["citations"]
    assert unverified["data_status"] == "NOT_VERIFIED" and unverified["standard_difference"] is None
    assert client.put(doc + "/fields", headers=auth, json={**confirmation, "version": 2}).status_code == 200
    assert client.get(doc_analysis, headers=auth).json()["data"]["analysis"]["stale"]

    from_doc = client.post(ROOT, headers=auth, json={"document_id": doc.rsplit("/", 1)[1]})
    assert from_doc.status_code == 201, from_doc.text
    manual = client.post(ROOT, headers=auth, json={"fields": FIELDS, "notification_opt_in": True})
    assert manual.status_code == 201, manual.text
    saved = manual.json()["data"]["contract"]
    contract_id = UUID(saved["contract_id"])
    path = f"{ROOT}/{contract_id}"
    session = client.app.state.session_factory
    with session() as db:
        assert db.get(ContractReminder, contract_id).due_on == date(2027, 12, 31)
    page = client.get(ROOT, headers=auth, params={"limit": 1}).json()["data"]
    assert len(page["items"]) == 1 and page["next_cursor"]
    assert len(client.get(ROOT, headers=auth, params={"cursor": page["next_cursor"]}).json()["data"]["items"]) == 1
    assert all(item["fields"]["clauses"] == [] for item in client.get(ROOT, headers=auth).json()["data"]["items"])
    assert client.get(ROOT, headers=auth, params={"cursor": "bad"}).status_code == 400
    assert client.get(ROOT, headers=other).json()["data"]["items"] == []
    assert client.patch(path, headers=other, json={"version": 1, "notification_opt_in": False}).status_code == 404
    assert client.get(path + "/standard-comparison", headers=other).status_code == 404
    comparison = client.get(path + "/standard-comparison", headers=auth).json()["data"]
    assert [item["status"] for item in comparison["items"]] == ["MATCH", "DIFFERENT", "MISSING"]

    analysis = path + "/clause-analysis"
    assert client.post(analysis, headers=auth, json={"version": 2}).status_code == 409
    assert client.post(analysis, headers=auth, json={"version": 1}).status_code == 202
    assert _analyze(client, settings, fail=True)
    assert client.get(analysis, headers=auth).status_code == 503
    assert client.post(analysis, headers=auth, json={"version": 1}).status_code == 202
    assert _analyze(client, settings)
    assert client.get(analysis, headers=auth).json()["data"]["analysis"]["analysis_version"] == 2
    assert client.patch(path, headers=auth, json={"version": 1, "fields": {"end_date": "2028-01-01"}}).status_code == 200
    assert client.patch(path, headers=auth, json={"version": 1, "notification_opt_in": False}).status_code == 409
    assert client.get(analysis, headers=auth).json()["data"]["analysis"]["stale"]
    with session() as db:
        assert db.get(ContractReminder, contract_id).due_on == date(2028, 1, 1)
    assert client.patch(path, headers=auth, json={"version": 2, "notification_opt_in": False}).status_code == 200
    with session() as db:
        assert db.get(ContractReminder, contract_id) is None
    assert client.patch(path, headers=auth, json={"version": 3, "notification_opt_in": True}).status_code == 200
    deleted = client.delete(path, headers=auth)
    assert deleted.status_code == 204 and not deleted.content
    with session() as db:
        assert db.get(ContractReminder, contract_id) is None
        assert db.scalar(select(func.count()).select_from(ClauseAnalysisJob)
                         .where(ClauseAnalysisJob.contract_id == contract_id)) == 0
    registered_id = from_doc.json()["data"]["contract"]["contract_id"]
    assert client.delete(f"{ROOT}/{registered_id}", headers=auth).status_code == 204
    assert client.get(doc + "/status", headers=auth).status_code == 200
    assert client.delete(doc, headers=auth).status_code == 204
    with session() as db:
        assert db.scalar(select(func.count()).select_from(ClauseAnalysisJob)
                         .where(ClauseAnalysisJob.document_id == UUID(doc.rsplit("/", 1)[1]))) == 0


def test_contract_management_flow(client, tmp_path):
    _exercise_flow(client, tmp_path)


def test_standard_unavailable(client):
    auth = bearer(login(client)["tokens"])
    registered = client.post(ROOT, headers=auth, json={"fields": FIELDS}).json()["data"]["contract"]
    path = f"{ROOT}/{registered['contract_id']}"
    assert client.get(path + "/standard-comparison", headers=auth).status_code == 503
    assert client.post(path + "/clause-analysis", headers=auth, json={"version": 1}).status_code == 503


@pytest.mark.skipif(not environ.get("CONTRACT_TEST_POSTGRES_URL"), reason="requires a migrated isolated PostgreSQL database")
def test_contract_management_postgres(signing_key, tmp_path):
    url = environ["CONTRACT_TEST_POSTGRES_URL"]
    engine = create_engine(url)
    settings = Settings(database_url=url, jwt_secret="test-key-for-local-integration-tests-only",
                        terms_version="2026-12", privacy_version="2026-11", login_limit_per_minute=20,
                        kakao_rest_api_key="test-app", kakao_client_secret="test-secret",
                        kakao_admin_key="test-admin", kakao_redirect_uris=(REDIRECT,))
    stub = KakaoStub(signing_key, settings)
    try:
        with httpx.Client(transport=httpx.MockTransport(stub.handle)) as provider:
            with TestClient(create_app(settings, engine=engine), base_url="https://testserver") as client:
                client.app.state.kakao = KakaoClient(settings, provider)
                client.app.state.kakao_stub = stub
                _exercise_flow(client, tmp_path)
    finally:
        engine.dispose()
