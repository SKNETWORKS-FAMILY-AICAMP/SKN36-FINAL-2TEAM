"""Integration tests: member reports."""

from uuid import UUID
from backend.app.modules.reports.models import ReportJob
from backend.app.modules.reports.worker import process_next_report
from backend.tests.integration._support import (
    bearer,
    login,
    prepare_recommendation,
    recommendation_items,
    run_recommendation_job,
    start_report_recommendation,
)


def test_sample_cost_comparison_requires_owned_items_and_matching_revision(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = start_report_recommendation(client, owner, revision_id, weight_id)
    assert run_recommendation_job(client)
    _, _, other_revision, other_weight = prepare_recommendation(client, other)
    other_job_id = start_report_recommendation(client, other, other_revision, other_weight)
    assert run_recommendation_job(client)
    _, _, newer_revision, _ = prepare_recommendation(client, owner)

    listings = recommendation_items(client, owner, job_id)
    chosen = next(row for row in listings[0]["items"] if row["admin_dong_id"] == "1162052500")
    low_sample = next(row for listing in listings for row in listing["items"] if row["admin_dong_id"] == "1159053000")
    foreign = recommendation_items(client, other, other_job_id)[0]["items"][0]
    same_dong = next(row for listing in listings[1:] for row in listing["items"]
                     if row["admin_dong_id"] == chosen["admin_dong_id"])
    url = "/api/v1/comparisons"
    payload = {"revision_id": revision_id, "item_ids": [chosen["item_id"], low_sample["item_id"]]}
    response = client.post(url, headers=owner, json=payload)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert client.post(url, headers=owner, json=payload).json()["data"] == data
    actual, unknown = data["items"]
    assert actual["data_status"] == "ESTIMATED" and actual["admin_dong_id"] == "1162052500"
    assert (actual["monthly_cost"], actual["annual_cost"], actual["brokerage_fee"], actual["initial_cost"]) == (
        400_000, 4_800_000, 185_000, 9_185_000,
    )
    assert unknown["data_status"] == "INSUFFICIENT_SAMPLE" and "monthly_cost" not in unknown
    for body, status, code in (
        ({**payload, "item_ids": [foreign["item_id"]]}, 404, "ITEM_NOT_FOUND"),
        ({**payload, "revision_id": newer_revision}, 422, "INVALID_COMPARISON"),
        ({**payload, "item_ids": [chosen["item_id"], same_dong["item_id"]]}, 422, "INVALID_COMPARISON"),
        ({**payload, "item_ids": []}, 422, "INVALID_COMPARISON"),
    ):
        invalid = client.post(url, headers=owner, json=body)
        assert invalid.status_code == status and invalid.json()["error"]["code"] == code
    assert client.post(url, json=payload).status_code == 401


def test_report_worker_preserves_snapshot_and_enforces_report_sources(client):
    owner, other = (bearer(login(client, kakao_id)["tokens"]) for kakao_id in ("123", "456"))
    design, version, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = start_report_recommendation(client, owner, revision_id, weight_id)
    url = "/api/v1/reports"
    body = {"revision_id": revision_id, "job_id": job_id, "title": "관악 추천 보고서"}
    queued_source = client.post(url, headers=owner, json=body)
    assert queued_source.status_code == 422 and queued_source.json()["error"]["code"] == "INVALID_REPORT_SOURCE"
    assert run_recommendation_job(client)
    original_lists = recommendation_items(client, owner, job_id)
    original_revision = client.get(design, headers=owner).json()["data"]["active_revision"]
    _, _, foreign_revision, foreign_weight = prepare_recommendation(client, other)
    foreign_job = start_report_recommendation(client, other, foreign_revision, foreign_weight)
    assert run_recommendation_job(client)
    _, _, another_revision, _ = prepare_recommendation(client, owner)
    for invalid_body in ({**body, "job_id": foreign_job}, {**body, "revision_id": another_revision}):
        invalid = client.post(url, headers=owner, json=invalid_body)
        assert invalid.status_code == 422 and invalid.json()["error"]["code"] == "INVALID_REPORT_SOURCE"

    created = client.post(url, headers=owner, json=body)
    assert created.status_code == 202, created.text
    accepted = created.json()["data"]
    assert accepted["job"]["status"] == "QUEUED" and accepted["job"]["job_type"] == "REPORT"
    assert accepted["job"]["job_id"] != job_id
    path = f"{url}/{accepted['report_id']}"
    assert client.get(f"{path}/status", headers=owner).json()["data"]["job"] == accepted["job"]
    assert client.get(url, headers=owner).json()["data"]["items"][0]["status"] == "QUEUED"
    pending = client.get(path, headers=owner)
    assert pending.status_code == 409 and pending.json()["error"]["code"] == "REPORT_NOT_READY"
    for target in (path, f"{path}/status"):
        hidden = client.get(target, headers=other)
        assert hidden.status_code == 404 and hidden.json()["error"]["code"] == "REPORT_NOT_FOUND"
    assert client.get(url, headers=other).json()["data"]["items"] == []

    changed = client.patch(design, headers=owner, json={"version": version, "monthly_income": 3_100_000})
    assert changed.status_code == 200
    with client.app.state.session_factory() as db:
        assert process_next_report(db)
    completed = client.get(f"{path}/status", headers=owner).json()["data"]
    assert completed["job"]["status"] == "SUCCEEDED" and completed["version"] == 1
    detail = client.get(path, headers=owner)
    assert detail.status_code == 200 and detail.json()["success"] is True
    saved = detail.json()["data"]
    content = saved["content"]
    assert content["revision_id"] == revision_id and content["job_id"] == job_id
    assert content["calculation"] == original_revision["calculation"] and content["recommendations"] == original_lists
    assert client.get(path, headers=owner, params={"version": 2}).status_code == 404

    updated_after_report = client.patch(design, headers=owner, json={
        "version": changed.json()["data"]["design"]["version"], "savings_goal_won": 450_000,
    })
    assert updated_after_report.status_code == 200
    new_version = updated_after_report.json()["data"]["design"]["version"]
    revised = client.post(f"{design}/calculate", headers=owner, json={"version": new_version}).json()["data"]
    assert revised["calculation"] != content["calculation"]
    confirmed = client.post(f"{design}/revisions", headers=owner,
                            json={"version": new_version, "calculation_id": revised["calculation_id"],
                                  "budget_overrun_confirmed": True})
    assert confirmed.status_code == 201
    assert client.get(path, headers=owner, params={"version": 1}).json()["data"] == saved


def test_report_without_recommendation_and_failed_worker_job(client):
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, _ = prepare_recommendation(client, owner)
    url = "/api/v1/reports"
    first = client.post(url, headers=owner, json={"revision_id": revision_id, "title": "예산만"})
    second = client.post(url, headers=owner, json={"revision_id": revision_id, "title": "실패 확인"})
    assert first.status_code == second.status_code == 202
    first_id, second_id = (response.json()["data"]["report_id"] for response in (first, second))
    page1 = client.get(url, headers=owner, params={"limit": 1}).json()["data"]
    assert page1["items"][0]["report_id"] == second_id
    page2 = client.get(url, headers=owner, params={"limit": 1, "cursor": page1["next_cursor"]}).json()["data"]
    assert page2["items"][0]["report_id"] == first_id
    assert client.get(url, headers=owner, params={"cursor": "invalid"}).json()["error"]["code"] == "INVALID_CURSOR"

    second_job = UUID(second.json()["data"]["job"]["job_id"])
    with client.app.state.session_factory() as db:
        db.get(ReportJob, second_job).source_snapshot = {}
        db.commit()
        assert process_next_report(db) and process_next_report(db) and not process_next_report(db)
    report = client.get(f"{url}/{first_id}", headers=owner).json()["data"]["content"]
    assert report["job_id"] is None and report["recommendations"] is None
    assert report["warnings"][0]["code"] == "RECOMMENDATION_NOT_INCLUDED"
    failed = client.get(f"{url}/{second_id}/status", headers=owner).json()["data"]["job"]
    assert failed["status"] == "FAILED" and failed["error_code"] == "INVALID_REPORT_SOURCE"
    assert client.get(f"{url}/{second_id}", headers=owner).status_code == 409
