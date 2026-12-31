from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from backend.app.api.errors import ApiError

from backend.app.modules.contracts.models import ContractDocument
from backend.app.modules.contracts.processor import LocalContractProcessor, local_processor_base
from backend.app.modules.contracts.worker import process_next_document
from backend.tests.integration._support import bearer, login


URL = "/api/v1/contracts/documents"
PDF = b"%PDF-1.7\nsynthetic contract fixture\n%%EOF"
CONSENT = '{"accepted":true,"version":"v1"}'
BOX = {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.1}


@pytest.fixture
def contract_client(client, tmp_path, monkeypatch):
    settings = replace(client.app.state.settings, contract_quarantine_dir=str(tmp_path),
                       contract_processor_url="http://127.0.0.1:8100", model_service_token="test-service-token")
    monkeypatch.setattr(client.app.state, "settings", settings)
    auth = bearer(login(client)["tokens"])

    def upload(data=None, content=PDF, content_type="application/pdf", headers=auth):
        return client.post(URL, files={"file": ("test-contract.pdf", content, content_type)},
                           data={"consent": CONSENT, **(data or {})}, headers=headers)

    return client, auth, settings, tmp_path, upload


def run_worker(client, settings, *, findings=(), rejection=False, sessions=None, process=process_next_document):
    calls = []

    def respond(request):
        payload = json.loads(request.content)
        context = payload["context"]
        data = payload["payload"]
        assert request.headers["Authorization"] == "Bearer test-service-token"
        assert context["actor_type"] == "MEMBER"
        assert PDF not in request.content
        calls.append(data)
        if request.url.path.endswith("/verify"):
            assert (Path(settings.contract_quarantine_dir) / data["document_ref"]).is_file()
            result = {
                "decision": "REJECT" if rejection else ("REVIEW_REQUIRED" if findings else "PASS"),
                "findings": findings, "reason_codes": ["READ_FAILED"] if rejection else [],
                "requires_reupload": rejection, "approval_eligible": not rejection,
                "bbox_format": "NORMALIZED_XYWH", "delete_required": rejection,
                "document_version": data["document_version"], "verification_version": "test-mask-v1",
            }
        else:
            assert request.url.path == "/internal/v1/contracts/extract"
            assert data["approved"] is True and data["approval_token"]
            assert data["verification_version"] == "test-mask-v1"
            assert (Path(settings.contract_quarantine_dir) / data["approved_document_ref"]).is_file()
            result = {
                "fields": {"deposit": 20000000, "monthly_rent": 500000},
                "field_evidence": [{"field": "deposit", "page_no": 1, "bbox": BOX, "data_status": "AVAILABLE"}],
                "missing_fields": ["start_date", "end_date"], "requires_confirmation": True,
                "document_version": data["document_version"],
            }
        return httpx.Response(200, json={
            "status": "OK", "data": result, "warnings": [], "error": None,
            "meta": {"request_id": context["request_id"], "trace_id": context["trace_id"],
                     "contract_version": request.headers["X-Contract-Version"], "execution_mode": "LIVE",
                     "model_versions": {}, "duration_ms": 1},
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        processor = LocalContractProcessor(http, settings, local_processor_base(settings))
        with (sessions or client.app.state.session_factory)() as db:
            processed = process(db, settings.contract_quarantine_dir, processor)
    return processed, calls


@pytest.mark.parametrize("contradiction", ["listed_missing", "evidence_for_null"])
def test_m010_rejects_inconsistent_extraction(contract_client, contradiction):
    _, _, settings, root, _ = contract_client
    document = SimpleNamespace(document_id=uuid4(), document_version=1, check_version=1,
                               verification_version="verified-v1", approval_token="approved-test",
                               file_delete_at=datetime.now(UTC) + timedelta(hours=1))
    (root / f"{document.document_id}.bin").write_bytes(PDF)

    def respond(request):
        context = json.loads(request.content)["context"]
        return httpx.Response(200, json={
            "status": "OK", "data": {
                "fields": {"deposit": None if contradiction == "evidence_for_null" else 10000000},
                "field_evidence": [{"field": "deposit", "page_no": 1, "bbox": BOX, "data_status": "AVAILABLE"}],
                "missing_fields": ["deposit"] if contradiction == "listed_missing" else [],
                "requires_confirmation": True, "document_version": "1",
            },
            "warnings": [], "error": None,
            "meta": {"request_id": context["request_id"], "trace_id": context["trace_id"],
                     "contract_version": request.headers["X-Contract-Version"], "execution_mode": "LIVE",
                     "model_versions": {}, "duration_ms": 1},
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as mock:
        processor = LocalContractProcessor(mock, settings, local_processor_base(settings))
        with pytest.raises(ApiError) as error:
            processor.extract(document)
    assert error.value.code == "INVALID_CONTRACT_MODEL_RESPONSE"


def test_document_flow_and_contract_swagger(contract_client):
    client, auth, settings, root, upload = contract_client
    schema = client.get("/openapi.json").json()["paths"]
    endpoints = {(method, path) for path, operations in schema.items() if path.startswith(URL)
                 and not path.endswith("/clause-analysis") for method in operations}
    assert len(endpoints) == 9
    for method, path in endpoints:
        assert schema[path][method]["security"] == [{"HTTPBearer": []}]
    assert all("/pages" not in path for _, path in endpoints)
    assert "multipart/form-data" in schema[URL]["post"]["requestBody"]["content"]
    assert upload(headers={}).status_code == 401
    accepted = upload()
    assert accepted.status_code == 202, accepted.text
    doc_id = accepted.json()["data"]["document_id"]
    path = f"{URL}/{doc_id}"
    owner_file = root / f"{doc_id}.bin"
    assert owner_file.read_bytes() == PDF
    assert client.get(f"{path}/status", headers=auth).json()["data"]["document_status"] == "CHECK_QUEUED"
    assert client.post(f"{path}/mask", headers=auth, json={}).status_code == 202
    assert client.post(f"{path}/mask", headers=auth).status_code == 202
    assert client.get(f"{path}/pages", headers=auth).status_code == 404
    assert client.get(f"{path}/fields", headers=auth).status_code == 409

    assert run_worker(client, settings, findings=[{"kind": "STAMP", "page_no": 1, "bbox": BOX}])[0]
    report = client.get(f"{path}/mask", headers=auth).json()["data"]
    assert report["document_status"] == "REVIEW_REQUIRED"
    finding, = report["findings"]
    check = report["check_version"]
    assert set(finding) == {"kind", "page_no", "bbox", "finding_id", "verification_status"}
    assert client.post(f"{path}/extract", headers=auth, json={"check_version": check}).status_code == 409
    assert client.post(f"{path}/mask/approve", headers=auth,
                       json={"check_version": check, "decisions": [], "approved": True}).status_code == 422
    body = {"check_version": check, "approved": True,
            "decisions": [{"finding_id": finding["finding_id"], "decision": "NOT_PERSONAL_INFO"}]}
    assert client.post(f"{path}/mask/approve", headers=auth, json={**body, "check_version": check + 1}).status_code == 409
    assert client.post(f"{path}/mask/approve", headers=auth, json=body).status_code == 200
    assert client.post(f"{path}/extract", headers=auth, json={"check_version": check}).status_code == 202
    assert client.post(f"{path}/extract", headers=auth, json={"check_version": check}).status_code == 202
    assert run_worker(client, settings)[0]
    assert not run_worker(client, settings)[0]

    fields_reply = client.get(f"{path}/fields", headers=auth)
    assert fields_reply.status_code == 200, fields_reply.text
    data = fields_reply.json()["data"]
    assert data["fields"]["deposit"] == 20000000 and data["confirmed"] is False
    assert len(data["field_evidence"]) == 1
    update = {"version": data["version"], "fields": {**data["fields"], "deposit": 19000000}, "confirmed": True}
    assert client.put(f"{path}/fields", headers=auth,
                      json={**update, "fields": {**update["fields"], "name": "private"}}).status_code == 422
    updated = client.put(f"{path}/fields", headers=auth, json=update).json()["data"]
    assert updated["confirmed"] is True and updated["field_evidence"] == []
    assert client.put(f"{path}/fields", headers=auth, json=update).status_code == 409

    deleted = client.delete(path, headers=auth)
    assert deleted.status_code == 204 and not deleted.content and not owner_file.exists()
    assert client.get(f"{path}/status", headers=auth).status_code == 404


def test_upload_validation_and_document_ownership(contract_client):
    client, auth, _, root, upload = contract_client
    assert local_processor_base(replace(client.app.state.settings, contract_processor_url="https://external.test")) is None
    assert upload({"consent": '{"accepted":1,"version":"v1"}'}).status_code == 422
    assert upload({"item_id": str(uuid4())}).status_code == 404
    assert upload(content=b"bad PDF").status_code == 415
    assert upload(content=PDF + b"0" * (10 * 1024 * 1024)).status_code == 413
    assert not list(root.iterdir())
    doc_id = upload().json()["data"]["document_id"]
    other = bearer(login(client, "456")["tokens"])
    assert client.get(f"{URL}/{doc_id}/mask", headers=other).status_code == 404
    assert client.delete(f"{URL}/{doc_id}", headers=other).status_code == 404
    assert upload({"replace_document_id": doc_id}, headers=other).status_code == 404
    replacement = upload({"replace_document_id": doc_id})
    assert replacement.status_code == 202
    assert not (root / f"{doc_id}.bin").exists()
    assert client.get(f"{URL}/{doc_id}/status", headers=auth).json()["data"]["document_status"] == "EXPIRED_DELETED"


@pytest.mark.parametrize(("findings", "rejection"), [
    ([], True),
    ([{"kind": "PHONE", "page_no": 1, "bbox": BOX}], False),
    ([{"kind": "NAME", "page_no": 1, "bbox": BOX, "raw_text": "forbidden"}], False),
])
def test_worker_rejects_and_purges_unreadable_or_sensitive_documents(contract_client, findings, rejection):
    client, auth, settings, root, upload = contract_client
    doc_id = upload().json()["data"]["document_id"]
    assert run_worker(client, settings, findings=findings, rejection=rejection)[0]
    assert not (root / f"{doc_id}.bin").exists()
    path = f"{URL}/{doc_id}"
    result = client.get(f"{path}/mask", headers=auth).json()["data"]
    assert result["document_status"] == "REJECTED_DELETED"
    assert result["findings"] == []
    assert client.post(f"{path}/extract", headers=auth, json={"check_version": 1}).status_code == 410


def test_review_timeout_and_delete_retry(contract_client, monkeypatch):
    client, auth, settings, root, upload = contract_client
    doc_id = upload().json()["data"]["document_id"]
    path = f"{URL}/{doc_id}"
    assert run_worker(client, settings, findings=[{"kind": "ADDRESS", "page_no": 1, "bbox": BOX}])[0]
    with client.app.state.session_factory.begin() as db:
        db.get(ContractDocument, UUID(doc_id)).review_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert client.get(f"{path}/mask", headers=auth).status_code == 410

    original = Path.unlink
    document_file = root / f"{doc_id}.bin"
    with monkeypatch.context() as override:
        def fail_unlink(path, *args, **kwargs):
            if path == document_file:
                raise PermissionError
            return original(path, *args, **kwargs)

        override.setattr(Path, "unlink", fail_unlink)
        assert run_worker(client, settings)[0]
        assert document_file.exists()
        assert client.get(f"{path}/status", headers=auth).json()["data"]["document_status"] == "DELETE_PENDING"
    with client.app.state.session_factory.begin() as db:
        db.get(ContractDocument, UUID(doc_id)).delete_retry_at = datetime.now(UTC) - timedelta(seconds=1)
    assert run_worker(client, settings)[0]
    assert not document_file.exists()
    assert client.get(f"{path}/status", headers=auth).json()["data"]["document_status"] == "EXPIRED_DELETED"


def test_pass_still_needs_approval_and_file_expiry_keeps_fields(contract_client):
    client, auth, settings, root, upload = contract_client
    doc_id = upload().json()["data"]["document_id"]
    path = f"{URL}/{doc_id}"
    assert run_worker(client, settings)[0]
    mask = client.get(f"{path}/mask", headers=auth).json()["data"]
    assert mask["document_status"] == "CHECK_PASSED"
    check = {"check_version": mask["check_version"]}
    assert client.post(f"{path}/extract", headers=auth, json=check).status_code == 409
    assert client.post(f"{path}/mask/approve", headers=auth,
                       json={**check, "decisions": [], "approved": True}).status_code == 200
    assert client.post(f"{path}/extract", headers=auth, json=check).status_code == 202
    assert run_worker(client, settings)[0]
    before = client.get(f"{path}/fields", headers=auth).json()["data"]
    with client.app.state.session_factory.begin() as db:
        db.get(ContractDocument, UUID(doc_id)).file_delete_at = datetime.now(UTC) - timedelta(seconds=1)
    assert run_worker(client, settings)[0]
    assert not (root / f"{doc_id}.bin").exists()
    assert client.get(f"{path}/fields", headers=auth).json()["data"] == before
