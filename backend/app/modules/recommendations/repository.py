from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..designs.models import Design, DesignRevision, RecommendationWeights
from .models import RecommendationJob


def owned_revision(db: Session, user_id: UUID, revision_id: UUID) -> DesignRevision | None:
    return db.scalar(select(DesignRevision).join(Design, Design.design_id == DesignRevision.design_id).where(
        Design.user_id == user_id, DesignRevision.revision_id == revision_id,
    ))


def revision_weights(db: Session, revision_id: UUID, weight_id: UUID | None) -> RecommendationWeights | None:
    query = select(RecommendationWeights).where(RecommendationWeights.revision_id == revision_id)
    if weight_id is not None:
        query = query.where(RecommendationWeights.weight_id == weight_id)
    return db.scalar(query.order_by(RecommendationWeights.version.desc()).limit(1))


def owned_job(db: Session, user_id: UUID, job_id: UUID) -> RecommendationJob | None:
    return db.scalar(select(RecommendationJob).where(
        RecommendationJob.user_id == user_id, RecommendationJob.job_id == job_id,
    ))


def owned_completed_job_for_item(db: Session, user_id: UUID, item_id: UUID) -> RecommendationJob | None:
    return db.scalar(select(RecommendationJob).where(
        RecommendationJob.user_id == user_id,
        RecommendationJob.status == "SUCCEEDED",
        RecommendationJob.result["details"][str(item_id)]["item"]["item_id"].as_string() == str(item_id),
    ))


def job_for_key(db: Session, user_id: UUID, key: str) -> RecommendationJob | None:
    return db.scalar(select(RecommendationJob).where(
        RecommendationJob.user_id == user_id, RecommendationJob.idempotency_key == key,
    ))


def retry_for_job(db: Session, job_id: UUID) -> RecommendationJob | None:
    return db.scalar(select(RecommendationJob).where(RecommendationJob.retry_of == job_id))


def next_job_for_update(
    db: Session, expired_at: datetime, *, job_mode: str = "FIXTURE"
) -> RecommendationJob | None:
    execution_mode = RecommendationJob.snapshot["execution_mode"].as_string()
    contract_version = RecommendationJob.snapshot["job_contract_version"].as_string()

    if job_mode == "FIXTURE":
        mode_filter = and_(
            execution_mode.is_(None),
            contract_version.is_(None),
        )
        status_filter = or_(
            RecommendationJob.status == "QUEUED",
            and_(
                RecommendationJob.status == "RUNNING",
                RecommendationJob.started_at <= expired_at,
            ),
        )
    elif job_mode == "DEVELOPMENT":
        mode_filter = execution_mode == "MOCK"
        # 장시간 모델 실행 중 다른 Worker가 재선점하지 않도록 차단한다.
        status_filter = RecommendationJob.status == "QUEUED"
    else:
        raise ValueError("Unsupported recommendation job mode")

    query = (
        select(RecommendationJob)
        .where(mode_filter, status_filter)
        .order_by(RecommendationJob.created_at, RecommendationJob.job_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    return db.scalar(query)