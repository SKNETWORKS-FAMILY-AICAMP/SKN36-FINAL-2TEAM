"""Integration tests: member recommendations."""

from uuid import UUID
from sqlalchemy import select
from backend.app.modules.recommendations.models import RecommendationJob
from backend.tests.integration._support import (
    bearer,
    login,
    prepare_recommendation,
    run_recommendation_job,
)


def test_recommendation_lifecycle_freezes_inputs_and_preserves_past_results(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    path, version, revision_id, weight_id = prepare_recommendation(client, owner)
    url = "/api/v1/recommendations"
    preview = client.post(f"{url}/candidates", headers=owner, json={"revision_id": revision_id})
    assert preview.status_code == 200
    assert preview.json()["data"]["candidate_count"] == 7 and preview.json()["data"]["selected_count"] == 3
    assert preview.json()["data"]["warnings"][0]["code"] == "FIXTURE_DATA"
    assert client.post(f"{url}/candidates", headers=other, json={"revision_id": revision_id}).status_code == 422
    assert run_recommendation_job(client) is False

    body = {"revision_id": revision_id, "weight_id": weight_id}
    key = {**owner, "Idempotency-Key": "recommendation-original"}
    original = client.post(url, headers=key, json=body)
    assert original.status_code == 202, original.text
    job = original.json()["data"]["job"]
    job_path = f"{url}/{job['job_id']}"
    assert job["status"] == "QUEUED" and job["progress"] == 0
    assert client.post(url, headers=key, json=body).json()["data"]["job"] == job
    conflict = client.post(url, headers=key, json={"revision_id": revision_id})
    assert conflict.status_code == 409 and conflict.json()["error"]["code"] == "JOB_CONFLICT"
    queued = client.get(f"{job_path}/items", headers=owner)
    assert queued.status_code == 409 and queued.json()["error"]["code"] == "JOB_NOT_COMPLETED"
    assert client.get(job_path, headers=other).json()["error"]["code"] == "JOB_NOT_FOUND"
    assert client.post(f"{job_path}/retry", headers=owner).json()["error"]["code"] == "JOB_NOT_RETRYABLE"

    assert run_recommendation_job(client) is True
    assert client.get(job_path, headers=owner).json()["data"]["job"]["status"] == "SUCCEEDED"
    listing = client.get(f"{job_path}/items", headers=owner).json()["data"]
    assert len(listing["lists"]) == 4 and listing["commute_unknown_count"] == 1
    assert listing["within_limits_count"] == 2
    assert all(len(group["items"]) <= 3 for group in listing["lists"])
    assert "1162056500" not in {item["admin_dong_id"] for group in listing["lists"] for item in group["items"]}
    ranked = {}
    for group in listing["lists"]:
        for item in group["items"]:
            assert ranked.setdefault(item["admin_dong_id"], item["total_rank"]) == item["total_rank"]
    item = listing["lists"][0]["items"][0]
    item_url = f"{job_path}/items/{item['item_id']}"
    detail = client.get(item_url, headers=owner).json()["data"]
    assert detail["item"] == item and detail["score_breakdown"]["total_score"] == item["score"]
    assert detail["representative_points"] and detail["data_version"] == preview.json()["data"]["data_version"]
    assert client.get(item_url, headers=other).status_code == 404

    new_weights = client.put(f"{path}/weights", headers=owner, json={
        "version": version, "revision_id": revision_id,
        "weights": {"housing_cost_weight": 0, "commute_weight": 0, "facility_weight": 1,
                    "facility_weights": {"hospital": 1}},
    }).json()["data"]
    # The original V03 request body remains usable and picks the latest saved weights.
    new_job = client.post(url, headers=owner, json={"revision_id": revision_id}).json()["data"]["job"]
    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, UUID(job["job_id"])).weight_id == UUID(weight_id)
        assert db.get(RecommendationJob, UUID(new_job["job_id"])).weight_id == UUID(new_weights["weight_id"])
    assert run_recommendation_job(client) is True
    new_path = f"{url}/{new_job['job_id']}"
    assert client.get(f"{new_path}/items/{item['item_id']}", headers=owner).json()["error"]["code"] == "ITEM_NOT_FOUND"
    assert client.get(f"{job_path}/items", headers=owner).json()["data"] == listing


def test_failed_recommendation_retry_uses_same_snapshot_and_does_not_duplicate(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    url = "/api/v1/recommendations"
    job = client.post(url, headers=owner, json={"revision_id": revision_id, "weight_id": weight_id}).json()["data"]["job"]
    job_path = f"{url}/{job['job_id']}"
    assert run_recommendation_job(client, fail_once=True) is True
    failed = client.get(job_path, headers=owner).json()["data"]["job"]
    assert failed["status"] == "FAILED" and failed["error_code"] == "INTERNAL_ERROR"
    with client.app.state.session_factory() as db:
        snapshot = db.get(RecommendationJob, UUID(job["job_id"])).snapshot
    retry_url = f"{job_path}/retry"
    assert client.post(retry_url, headers=other).status_code == 404
    key = {**owner, "Idempotency-Key": "recommendation-retry"}
    accepted = client.post(retry_url, headers=key)
    assert accepted.status_code == 202
    new_job = accepted.json()["data"]["job"]
    assert new_job["job_id"] != job["job_id"]
    assert client.post(retry_url, headers=key).json()["data"]["job"] == new_job
    assert client.post(retry_url, headers=owner).json()["data"]["job"] == new_job
    with client.app.state.session_factory() as db:
        retried = db.get(RecommendationJob, UUID(new_job["job_id"]))
        assert retried.snapshot == snapshot and retried.retry_of == UUID(job["job_id"])
        assert len(db.scalars(select(RecommendationJob)).all()) == 2
    assert run_recommendation_job(client) is True
    assert client.get(f"{url}/{new_job['job_id']}/items", headers=owner).status_code == 200
    assert client.get(job_path, headers=owner).json()["data"]["job"] == failed
    assert client.post(f"{url}/{new_job['job_id']}/retry", headers=owner).status_code == 409


def test_recommendation_responses_are_not_cached(client):
    owner = bearer(login(client)["tokens"])

    _, _, revision_id, weight_id = prepare_recommendation(
        client, owner,
    )

    url = "/api/v1/recommendations"

    preview = client.post(
        f"{url}/candidates",
        headers=owner,
        json={"revision_id": revision_id},
    )
    assert preview.status_code == 200
    assert preview.headers["Cache-Control"] == "no-store"

    accepted = client.post(
        url,
        headers=owner,
        json={
            "revision_id": revision_id,
            "weight_id": weight_id,
        },
    )
    assert accepted.status_code == 202
    assert accepted.headers["Cache-Control"] == "no-store"

    job_id = accepted.json()["data"]["job"]["job_id"]
    job_path = f"{url}/{job_id}"

    status = client.get(job_path, headers=owner)
    assert status.status_code == 200
    assert status.headers["Cache-Control"] == "no-store"

    assert run_recommendation_job(client) is True

    listing = client.get(f"{job_path}/items", headers=owner)
    assert listing.status_code == 200
    assert listing.headers["Cache-Control"] == "no-store"

    item = next(
        item
        for group in listing.json()["data"]["lists"]
        for item in group["items"]
    )

    detail = client.get(
        f"{job_path}/items/{item['item_id']}",
        headers=owner,
    )
    assert detail.status_code == 200
    assert detail.headers["Cache-Control"] == "no-store"
