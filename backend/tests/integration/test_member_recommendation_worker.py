"""Integration tests: member recommendation worker."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4
import pytest
from backend.app.modules.recommendations.models import RecommendationJob
from backend.app.modules.recommendations.service import process_next_recommendation
from unittest.mock import Mock
from backend.tests.integration._support import (
    bearer,
    create_running_development_job,
    login,
    prepare_recommendation,
    run_recommendation_job,
    start_report_recommendation,
)


def test_development_recommendation_queue_isolation(client):
    from datetime import date
    from pathlib import Path

    from backend.app.modules.recommendations.housing_aggregation import HousingSamplePolicy
    from backend.app.modules.recommendations.job_snapshot import DevelopmentJobProfile
    from backend.app.modules.recommendations.parquet_provider import MappedParquetBinding, PinnedParquet
    from backend.app.modules.recommendations.scoring import RankingPolicy

    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    url = "/api/v1/recommendations"

    # 기존 Fixture Job 생성
    fixture_id = start_report_recommendation(client, owner, revision_id, weight_id)

    # 합성 Provider를 통해 개발 모드 API 및 Worker 분리를 검증한다.
    def source(name):
        return PinnedParquet(Path(name), "0" * 64)

    provider = Mock()
    provider.binding = MappedParquetBinding(
        ledger=source("ledger.parquet"),
        assignments=source("assignments.parquet"),
        price_samples=source("samples.parquet"),
        data_version="test-development-data",
    )
    provider.master = source("master.parquet")
    provider.period_start = date(2025, 12, 1)
    provider.period_end = date(2026, 11, 30)
    provider.geography_reference_date = date(2026, 10, 30)
    provider.expected_region_count = 2
    provider.policy = HousingSamplePolicy(
        include_estimated=False,
        include_unknown_cancellation=False,
        min_sample_count=30,
    )
    provider.load_regions.return_value = {
        "1162052500": "테스트 관악 A",
        "1168051000": "테스트 강남 A",
    }

    profile = DevelopmentJobProfile(
        housing_provider=provider,
        ranking_policy=RankingPolicy(
            formula_version="test-development-formula",
            min_sample_count=30,
            min_dong_matches=10,
            limit=3,
        ),
        legal_to_admin={},
    )
    client.app.state.recommendation_development_profile = profile

    preview = client.post(
        f"{url}/candidates", headers=owner,
        json={"revision_id": revision_id},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["data"]["candidate_count"] == 2
    assert preview.json()["data"]["selected_count"] == 1
    assert preview.json()["data"]["data_version"] == "test-development-data"
    assert preview.json()["data"]["warnings"][0]["code"] == "DEVELOPMENT_DATA"

    development_id = start_report_recommendation(
        client, owner, revision_id, weight_id,
    )

    with client.app.state.session_factory() as db:
        fixture = db.get(RecommendationJob, UUID(fixture_id))
        development = db.get(RecommendationJob, UUID(development_id))

        assert "execution_mode" not in fixture.snapshot
        assert development.snapshot["execution_mode"] == "MOCK"
        profile.validate_snapshot(development.snapshot)

    # 기존 Worker는 Fixture Job만 처리해야 한다.
    assert run_recommendation_job(client) is True
    assert run_recommendation_job(client) is False

    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, UUID(fixture_id)).status == "SUCCEEDED"
        assert db.get(RecommendationJob, UUID(development_id)).status == "QUEUED"

    # 신규 Worker는 개발용 Job만 처리한다.
    executor = Mock()
    executor.supports.return_value = True
    executor.execute.return_value = {
        "listing": {
            "lists": [],
            "within_limits_count": 0,
            "commute_unknown_count": 0,
            "warnings": [],
        },
        "details": {},
    }

    with client.app.state.session_factory() as db:
        assert process_next_recommendation(
            db, executor=executor, job_mode="DEVELOPMENT",
        ) is True

    executor.execute.assert_called_once()

    with client.app.state.session_factory() as db:
        development = db.get(RecommendationJob, UUID(development_id))
        assert development.status == "SUCCEEDED"

    with client.app.state.session_factory() as db:
        assert process_next_recommendation(
            db, executor=executor, job_mode="DEVELOPMENT",
        ) is False


def test_development_worker_requires_executor(client):
    with client.app.state.session_factory() as db:
        with pytest.raises(ValueError, match="Development recommendation executor is required"):
            process_next_recommendation(db, job_mode="DEVELOPMENT")


def test_development_running_job_not_reclaimed(client):
    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = start_report_recommendation(client, owner, revision_id, weight_id)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, UUID(job_id))
        job.snapshot = {**job.snapshot, "execution_mode": "MOCK"}
        job.status = "RUNNING"
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        job.claim_id = uuid4()
        db.commit()

    executor = Mock()

    with client.app.state.session_factory() as db:
        assert process_next_recommendation(
            db, executor=executor, job_mode="DEVELOPMENT",
        ) is False

    assert run_recommendation_job(client) is False
    executor.execute.assert_not_called()

    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, UUID(job_id)).status == "RUNNING"


def test_development_lease_renewal(client):
    from backend.app.modules.recommendations.lease import renew_development_claim
    owner, job_id, claim_id = create_running_development_job(client)

    with client.app.state.session_factory() as db:
        assert renew_development_claim(db, job_id, uuid4()) is False
        assert renew_development_claim(db, job_id, claim_id) is True

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        assert job.status == "RUNNING"
        assert job.claim_id == claim_id


def test_development_lease_recovery(client):
    from backend.app.modules.recommendations.lease import (
        recover_expired_development_jobs, renew_development_claim,
    )
    owner, job_id, claim_id = create_running_development_job(client)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()

    with client.app.state.session_factory() as db:
        assert renew_development_claim(db, job_id, claim_id) is False
        assert recover_expired_development_jobs(db) == 1
        assert recover_expired_development_jobs(db) == 0

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        assert job.status == "FAILED"
        assert job.error_code == "WORKER_LEASE_EXPIRED"
        assert job.claim_id is None
        assert job.result is None


def test_development_late_completion_is_rejected(client):
    from backend.app.modules.recommendations.service import (
        ClaimedRecommendation, _finish_recommendation,
    )
    owner, job_id, claim_id = create_running_development_job(client)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        snapshot = job.snapshot
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()

    claim = ClaimedRecommendation(job_id, claim_id, snapshot)

    with client.app.state.session_factory() as db:
        _finish_recommendation(db, claim, {"unexpected": True}, None)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        assert job.status == "FAILED"
        assert job.error_code == "WORKER_LEASE_EXPIRED"
        assert job.result is None


def test_development_stale_worker_cannot_overwrite_recovered_job(client):
    from backend.app.modules.recommendations.lease import recover_expired_development_jobs
    from backend.app.modules.recommendations.service import (
        ClaimedRecommendation, _finish_recommendation,
    )
    owner, job_id, claim_id = create_running_development_job(client)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        snapshot = job.snapshot
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        db.commit()

    with client.app.state.session_factory() as db:
        assert recover_expired_development_jobs(db) == 1

    claim = ClaimedRecommendation(job_id, claim_id, snapshot)

    with client.app.state.session_factory() as db:
        _finish_recommendation(db, claim, {"unexpected": True}, None)

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        assert job.status == "FAILED"
        assert job.error_code == "WORKER_LEASE_EXPIRED"
        assert job.result is None


def test_development_recovery_does_not_touch_fixture_job(client):
    from backend.app.modules.recommendations.lease import recover_expired_development_jobs

    owner = bearer(login(client)["tokens"])
    _, _, revision_id, weight_id = prepare_recommendation(client, owner)
    job_id = UUID(start_report_recommendation(client, owner, revision_id, weight_id))

    with client.app.state.session_factory() as db:
        job = db.get(RecommendationJob, job_id)
        job.status = "RUNNING"
        job.started_at = datetime.now(UTC) - timedelta(minutes=10)
        job.claim_id = uuid4()
        db.commit()

    with client.app.state.session_factory() as db:
        assert recover_expired_development_jobs(db) == 0

    with client.app.state.session_factory() as db:
        assert db.get(RecommendationJob, job_id).status == "RUNNING"
