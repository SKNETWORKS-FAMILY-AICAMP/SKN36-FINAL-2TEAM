"""Opt-in E2E: real local Parquet + synthetic loopback HTTP model + SQLite jobs."""
import json
import os
from dataclasses import replace
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from uuid import UUID

import httpx
import pytest

from backend.app.modules.recommendations.local_housing_provider import LocalParquetHousingProvider
from backend.app.modules.recommendations.model_contract import RecommendationEvaluationRequest
from backend.app.modules.recommendations.models import RecommendationJob
from backend.app.modules.recommendations.runtime import build_development_executor, load_development_profile
from backend.app.modules.recommendations.service import process_next_recommendation
from backend.tests.integration.test_auth import (
    bearer, client, login, prepare_recommendation, run_recommendation_job,
    signing_key, start_report_recommendation,
)


def synthetic_response(payload):
    """Synthetic spatial values only; never used as production evidence."""
    codes = sorted(payload.spatial.candidate_dong_ids)
    source = {"data_version": "synthetic-e2e-v1", "method_version": "synthetic-e2e-v1"}
    regions, components = [], []
    limit = payload.spatial.max_commute_minutes
    for index, code in enumerate(codes):
        unknown, exceeds = index == 0, index == 1
        minutes = None if unknown else float(limit + 1 if exceeds else limit)
        status = "UNKNOWN" if unknown else "EXCEEDS" if exceeds else "WITHIN"
        facilities = {
            facility: {"data_status": "AVAILABLE", "walking_distance_m": 216.0,
                       "coverage_verified": True}
            for facility in payload.spatial.facility_codes
        }
        points = [] if unknown else [{
            "point_no": 1, "coordinate": payload.spatial.destination.model_dump(mode="json"),
            "trade_count": 1, "data_status": "ESTIMATED",
            "commute": {"data_status": "ESTIMATED", "minutes": minutes, "access_mode": "WALK"},
            "facilities": facilities,
        }]
        regions.append({"admin_dong_id": code, "data_status": "MISSING_DATA" if unknown else "ESTIMATED",
                        "representative_points": points})
        components.append({"admin_dong_id": code, "commute_status": status,
                           "average_commute_minutes": minutes,
                           "commute_score": 50.0 if status == "WITHIN" else None,
                           "facility_score": 100.0 if points and facilities else None})
    return {"status": "PARTIAL", "data": {
        "evaluation_id": str(payload.evaluation_id), "mode": "MOCK",
        "spatial": {"data_version": payload.housing.data_version, "representative_source": source,
                    "commute_source": source, "facility_source": source if payload.spatial.facility_codes else None,
                    "regions": regions},
        "components": {"data_version": payload.housing.data_version,
                       "formula_version": payload.formula_version, "regions": components},
    }, "warnings": [{"code": "MOCK_ONLY", "message": "Synthetic spatial evaluation for E2E only"}], "error": None}


@pytest.fixture
def loopback_model():
    requests, errors = [], []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            try:
                assert self.path == "/internal/v1/recommendations/evaluate"
                assert self.headers.get("Authorization") == "Bearer test-e2e-token"
                payload = RecommendationEvaluationRequest.model_validate_json(
                    self.rfile.read(int(self.headers["Content-Length"]))
                )
                assert payload.mode == "MOCK"
                requests.append(payload)
                data = json.dumps(synthetic_response(payload)).encode("utf-8")
                status = 200
            except Exception as exc:
                errors.append(type(exc).__name__)
                data, status = b'{}', 500
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/internal/v1/recommendations/evaluate", requests, errors
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


@pytest.mark.skipif(os.environ.get("ESCAPEHOME_REAL_PARQUET_E2E") != "1", reason="Local real-data E2E is opt-in")
def test_real_parquet_recommendation_e2e(client, loopback_model, monkeypatch):
    config = Path(os.environ.get("ESCAPEHOME_REAL_PARQUET_CONFIG", "data/storage/recommendation-development.json"))
    assert config.is_file(), "Local recommendation development JSON is required"
    endpoint, requests, errors = loopback_model
    settings = replace(client.app.state.settings, app_env="development", recommendation_job_mode="DEVELOPMENT",
                       recommendation_development_config=str(config.resolve()),
                       recommendation_evaluation_endpoint=endpoint, model_service_token="test-e2e-token")
    profile = load_development_profile(settings)
    monkeypatch.setattr(client.app.state, "recommendation_development_profile", profile)
    captured = []
    original = LocalParquetHousingProvider.load_housing_analysis

    def capture(self, request):
        analysis = original(self, request)
        captured.append(analysis)
        return analysis

    monkeypatch.setattr(LocalParquetHousingProvider, "load_housing_analysis", capture)
    owner = bearer(login(client)["tokens"])
    other = bearer(login(client, "456")["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    url = "/api/v1/recommendations"
    preview = client.post(f"{url}/candidates", headers=owner, json={"revision_id": revision_id})
    assert preview.status_code == 200, preview.text
    preview_data = preview.json()["data"]
    assert preview_data["candidate_count"] == profile.housing_provider.expected_region_count
    assert preview_data["selected_count"] > 0
    assert preview_data["data_version"] == profile.housing_provider.binding.data_version
    body = {"revision_id": revision_id, "weight_id": weight_id}
    key = {**owner, "Idempotency-Key": "real-parquet-e2e-original"}
    accepted = client.post(url, headers=key, json=body)
    assert accepted.status_code == 202, accepted.text
    first_job = accepted.json()["data"]["job"]
    assert client.post(url, headers=key, json=body).json()["data"]["job"] == first_job
    first_id = first_job["job_id"]
    assert first_job["status"] == "QUEUED"
    assert client.get(f"{url}/{first_id}/items", headers=owner).status_code == 409
    assert run_recommendation_job(client) is False  # Fixture queue cannot claim MOCK job.

    with httpx.Client(trust_env=False) as http:
        executor = build_development_executor(settings, http, profile)
        with client.app.state.session_factory() as db:
            assert process_next_recommendation(db, executor=executor, job_mode="DEVELOPMENT", fail_once=True)
        failed = client.get(f"{url}/{first_id}", headers=owner).json()["data"]["job"]
        assert failed["status"] == "FAILED" and failed["error_code"] == "INTERNAL_ERROR"
        assert requests == [] and captured == []
        retry_key = {**owner, "Idempotency-Key": "real-parquet-e2e-retry"}
        retry = client.post(f"{url}/{first_id}/retry", headers=retry_key)
        assert retry.status_code == 202, retry.text
        retry_job = retry.json()["data"]["job"]
        assert client.post(f"{url}/{first_id}/retry", headers=retry_key).json()["data"]["job"] == retry_job
        job_id = retry_job["job_id"]
        assert job_id != first_id
        with client.app.state.session_factory() as db:
            first, new = db.get(RecommendationJob, UUID(first_id)), db.get(RecommendationJob, UUID(job_id))
            assert new.snapshot == first.snapshot and new.retry_of == first.job_id
            profile.validate_snapshot(new.snapshot)
        # The shared SQLite fixture is single-connection; heartbeat concurrency is tested separately.
        with client.app.state.session_factory() as db:
            assert process_next_recommendation(db, executor=executor, job_mode="DEVELOPMENT")
        with client.app.state.session_factory() as db:
            assert not process_next_recommendation(db, executor=executor, job_mode="DEVELOPMENT")

    assert errors == [] and len(requests) == len(captured) == 1
    payload, analysis = requests[0], captured[0]
    assert payload.evaluation_id == UUID(job_id) and payload.mode == "MOCK"
    assert payload.spatial.facility_codes == ["hospital"]
    assert payload.housing.housing.max_deposit == 10_000_000
    assert payload.housing.housing.rent_limit_won == 500_000
    batch = analysis.aggregation.batch
    assert len(batch.candidates) == preview_data["candidate_count"]
    assert set(payload.spatial.candidate_dong_ids) == {row.admin_dong_id for row in batch.candidates}
    assert sum(row.housing_sample.sample_count for row in batch.candidates if row.housing_sample) > 0
    job = client.get(f"{url}/{job_id}", headers=owner).json()["data"]["job"]
    assert job["status"] == "SUCCEEDED" and job["progress"] == 100, job
    listing_response = client.get(f"{url}/{job_id}/items", headers=owner)
    assert listing_response.status_code == 200, listing_response.text
    listing = listing_response.json()["data"]
    assert listing["commute_unknown_count"] == 1
    assert "DEVELOPMENT_DATA" in {w["code"] for w in listing["warnings"]}
    assert client.get(f"{url}/{job_id}", headers=other).status_code == 404
    assert client.get(f"{url}/{job_id}/items", headers=other).status_code == 404

    # Independently derive expected ranking from actual aggregated trades and explicitly synthetic C/F.
    policy = profile.ranking_policy
    excluded = set(sorted(payload.spatial.candidate_dong_ids)[:2])
    expected = []
    for row in batch.candidates:
        sample = row.housing_sample
        if row.admin_dong_id in excluded or row.data_status != "AVAILABLE" or sample is None:
            continue
        if sample.sample_count < policy.min_sample_count:
            continue
        h = Decimal(100) * Decimal(sample.matching_count) / Decimal(sample.sample_count)
        score = Decimal("0.45") * h + Decimal("0.35") * 50 + Decimal("0.20") * 100
        expected.append((row.admin_dong_id, score, sample.dong_matching_count >= policy.min_dong_matches))
    expected.sort(key=lambda row: (-row[1], row[0]))
    assert expected, "Real trades must produce at least one eligible candidate"
    assert listing["within_limits_count"] == sum(row[2] for row in expected)
    assert len(listing["lists"]) == 4
    item_count = 0
    for group in listing["lists"]:
        wanted = [(rank, row) for rank, row in enumerate(expected, 1)
                  if (group["region_scope"] != "SELECTED" or row[0].startswith("11620"))
                  and (group["list_type"] != "WITHIN_LIMITS" or row[2])][:policy.limit]
        items = group["items"]
        assert [item["admin_dong_id"] for item in items] == [row[0] for _, row in wanted]
        for item, (rank, row) in zip(items, wanted, strict=True):
            item_count += 1
            assert item["total_rank"] == rank and item["score"] == round(float(row[1]), 2)
            detail_url = f"{url}/{job_id}/items/{item['item_id']}"
            detail = client.get(detail_url, headers=owner)
            assert detail.status_code == 200, detail.text
            data = detail.json()["data"]
            assert data["item"] == item and data["data_version"] == batch.data_version
            assert data["score_breakdown"]["total_score"] == item["score"]
            assert data["score_breakdown"]["formula_version"] == policy.formula_version
            assert client.get(detail_url, headers=other).status_code == 404
    assert item_count > 0
    with client.app.state.session_factory() as db:
        saved = db.get(RecommendationJob, UUID(job_id))
        metadata = saved.result["metadata"]
        assert metadata["execution_mode"] == "MOCK" and metadata["service_approval_verified"] is False
        assert metadata["expansion_required"] == list(analysis.expansion_required)
    print(f"REAL_DATA_MOCK_HTTP_E2E PASS | candidates={len(batch.candidates)} | scored={len(expected)} | items={item_count} | model_http_calls={len(requests)}")
