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


def next_job_for_update(db: Session, expired_at: datetime) -> RecommendationJob | None:
    return db.scalar(select(RecommendationJob).where(or_(
        RecommendationJob.status == "QUEUED",
        and_(RecommendationJob.status == "RUNNING", RecommendationJob.started_at <= expired_at),
    )).order_by(RecommendationJob.created_at, RecommendationJob.job_id).limit(1).with_for_update(skip_locked=True))
