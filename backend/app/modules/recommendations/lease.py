from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from logging import getLogger
from threading import Event, Thread
from uuid import UUID

from sqlalchemy import or_, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .models import RecommendationJob

logger = getLogger(__name__)
HEARTBEAT_SECONDS = 20
LEASE_SECONDS = 120
LEASE_EXPIRED = "WORKER_LEASE_EXPIRED"


def renew_development_claim(db: Session, job_id: UUID, claim_id: UUID) -> bool:
    """현재 작업 소유자만 유효한 Lease를 갱신할 수 있다."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(seconds=LEASE_SECONDS)

    with db.begin():
        result = db.execute(
            update(RecommendationJob)
            .where(
                RecommendationJob.job_id == job_id,
                RecommendationJob.claim_id == claim_id,
                RecommendationJob.status == "RUNNING",
                RecommendationJob.snapshot["execution_mode"].as_string() == "MOCK",
                RecommendationJob.started_at > cutoff,
            )
            .values(started_at=now)
        )
        return result.rowcount == 1


def recover_expired_development_jobs(db: Session) -> int:
    """Lease가 만료된 개발용 Job을 실패 상태로 전환한다."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(seconds=LEASE_SECONDS)

    with db.begin():
        result = db.execute(
            update(RecommendationJob)
            .where(
                RecommendationJob.status == "RUNNING",
                RecommendationJob.snapshot["execution_mode"].as_string() == "MOCK",
                or_(
                    RecommendationJob.started_at <= cutoff,
                    RecommendationJob.started_at.is_(None),
                    RecommendationJob.claim_id.is_(None),
                ),
            )
            .values(
                status="FAILED",
                error_code=LEASE_EXPIRED,
                finished_at=now,
                claim_id=None,
                result=None,
            )
        )
        return result.rowcount


@contextmanager
def development_heartbeat(
    session_factory: Callable[[], Session],
    job_id: UUID,
    claim_id: UUID,
) -> Iterator[None]:
    """추천 연산과 별도 DB 세션에서 Heartbeat를 갱신한다."""
    stop = Event()

    def heartbeat_loop() -> None:
        while not stop.wait(HEARTBEAT_SECONDS):
            try:
                with session_factory() as db:
                    renewed = renew_development_claim(db, job_id, claim_id)
                if not renewed:
                    logger.warning("Recommendation lease lost: %s", job_id)
                    return
            except SQLAlchemyError:
                logger.warning("Recommendation heartbeat failed: %s", job_id)

    thread = Thread(
        target=heartbeat_loop,
        name=f"recommendation-heartbeat-{job_id}",
        daemon=True,
    )
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()