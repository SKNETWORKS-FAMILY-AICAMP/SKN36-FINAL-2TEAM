from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from logging import getLogger
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..designs.lifestyle_schemas import Weights
from ..designs.models import DesignRevision
from ..designs.schemas import Housing, Location, as_utc
from ..designs.service import _lock_active_owner
from ..designs.weights import normalize_weights
from . import repository
from .fixtures import CANDIDATES, DATA_VERSION, FORMULA_VERSION, SUPPORTED_VERSIONS
from .models import RecommendationJob
from .ranking import FIXTURE_WARNING, build_result, selected_candidates
from .schemas import CandidateResponse, Job, RecommendationDetail, RecommendationListResponse, RecommendationRequest


logger = getLogger(__name__)


def preview_candidates(db: Session, user_id: UUID, revision_id: UUID) -> CandidateResponse:
    revision = _require_revision(db, user_id, revision_id)
    try:
        location = Location.model_validate(revision.input.get("location") or {}).model_dump(mode="json")
    except ValidationError:
        raise ApiError(422, "INVALID_REVISION", "확정 설계의 희망 지역을 확인해 주세요.") from None
    if not CANDIDATES:
        raise ApiError(503, "DATA_UNAVAILABLE", "추천에 사용할 후보 데이터를 불러올 수 없습니다.")
    return CandidateResponse(candidate_count=len(CANDIDATES), selected_count=len(selected_candidates(location)),
                             data_version=DATA_VERSION, warnings=[FIXTURE_WARNING])


def create_recommendation(db: Session, user_id: UUID, body: RecommendationRequest, key: str | None) -> Job:
    _lock_active_owner(db, user_id)
    previous = repository.job_for_key(db, user_id, key) if key is not None else None
    requested_weight = str(body.weight_id) if body.weight_id is not None else None
    if previous is not None:
        if (previous.retry_of is not None or previous.revision_id != body.revision_id
                or previous.snapshot.get("requested_weight_id") != requested_weight):
            raise ApiError(409, "JOB_CONFLICT", "같은 요청 키가 다른 추천에 사용되었습니다.")
        return _job_data(previous)

    revision = _require_revision(db, user_id, body.revision_id)
    weight = repository.revision_weights(db, revision.revision_id, body.weight_id)
    if weight is None:
        raise ApiError(422, "INVALID_REVISION", "확정 설계에 연결된 가중치를 먼저 저장해 주세요.")
    snapshot = _recommendation_snapshot(revision.input, weight.weights, requested_weight)
    return _enqueue(db, RecommendationJob(user_id=user_id, revision_id=revision.revision_id, weight_id=weight.weight_id,
                                          idempotency_key=key, snapshot=snapshot))


def _recommendation_snapshot(revision_input: dict, weight_values: dict, requested_weight: str | None) -> dict:
    try:
        housing = Housing.model_validate(revision_input.get("housing"))
        location = Location.model_validate(revision_input.get("location") or {})
        weights = normalize_weights(Weights.model_validate(weight_values))
    except (ValidationError, ApiError):
        raise ApiError(422, "INVALID_REVISION", "추천에 필요한 확정 설계와 가중치를 확인해 주세요.") from None
    if housing.rent_limit_won is None:
        raise ApiError(422, "INVALID_REVISION", "월세 상한이 포함된 설계를 확정해 주세요.")
    return {
        "housing": housing.model_dump(mode="json"), "location": location.model_dump(mode="json"),
        "weights": weights.model_dump(mode="json"), "requested_weight_id": requested_weight,
        "data_version": DATA_VERSION, "formula_version": FORMULA_VERSION,
    }


def get_job(db: Session, user_id: UUID, job_id: UUID) -> Job:
    return _job_data(_require_job(db, user_id, job_id))


def get_items(db: Session, user_id: UUID, job_id: UUID) -> RecommendationListResponse:
    result = _completed_result(db, user_id, job_id)
    return RecommendationListResponse.model_validate(result["listing"])


def get_item(db: Session, user_id: UUID, job_id: UUID, item_id: UUID) -> RecommendationDetail:
    result = _completed_result(db, user_id, job_id)
    item = result["details"].get(str(item_id))
    if item is None:
        raise ApiError(404, "ITEM_NOT_FOUND", "추천 행정동을 찾을 수 없습니다.")
    return RecommendationDetail.model_validate(item)


def retry_recommendation(db: Session, user_id: UUID, job_id: UUID, key: str | None) -> Job:
    _lock_active_owner(db, user_id)
    original = _require_job(db, user_id, job_id)
    previous = repository.job_for_key(db, user_id, key) if key is not None else None
    if previous is not None:
        if previous.retry_of != job_id:
            raise ApiError(409, "JOB_CONFLICT", "같은 요청 키가 다른 추천에 사용되었습니다.")
        return _job_data(previous)
    if original.status != "FAILED" or original.error_code != "INTERNAL_ERROR":
        raise ApiError(409, "JOB_NOT_RETRYABLE", "재시도할 수 있는 실패 작업인지 확인해 주세요.")
    existing_retry = repository.retry_for_job(db, job_id)
    if existing_retry is not None:
        if key is not None and key != existing_retry.idempotency_key:
            raise ApiError(409, "JOB_CONFLICT", "이미 이 작업의 재시도를 접수했습니다.")
        return _job_data(existing_retry)
    return _enqueue(db, RecommendationJob(
        user_id=user_id, revision_id=original.revision_id, weight_id=original.weight_id, retry_of=job_id,
        idempotency_key=key, snapshot=original.snapshot,
    ))


def _require_revision(db: Session, user_id: UUID, revision_id: UUID) -> DesignRevision:
    revision = repository.owned_revision(db, user_id, revision_id)
    if revision is None:
        raise ApiError(422, "INVALID_REVISION", "사용할 수 있는 확정 설계를 선택해 주세요.")
    return revision


def _require_job(db: Session, user_id: UUID, job_id: UUID) -> RecommendationJob:
    job = repository.owned_job(db, user_id, job_id)
    if job is None:
        raise ApiError(404, "JOB_NOT_FOUND", "추천 작업을 찾을 수 없습니다.")
    return job


def _completed_result(db: Session, user_id: UUID, job_id: UUID) -> dict:
    job = _require_job(db, user_id, job_id)
    if job.status != "SUCCEEDED" or job.result is None:
        raise ApiError(409, "JOB_NOT_COMPLETED", "완료된 추천 결과를 확인해 주세요.")
    return job.result


def _enqueue(db: Session, job: RecommendationJob) -> Job:
    db.add(job)
    try:
        db.flush()
        result = _job_data(job)
        db.commit()
    except OperationalError:
        db.rollback()
        raise ApiError(503, "QUEUE_UNAVAILABLE", "추천 작업을 접수할 수 없습니다.") from None
    return result


def _job_data(job: RecommendationJob) -> Job:
    progress_by_status = {"QUEUED": 0, "SUCCEEDED": 100}
    return Job(job_id=job.job_id, status=job.status, progress=progress_by_status.get(job.status),
               stage="COMPUTING" if job.status == "RUNNING" else None, error_code=job.error_code,
               created_at=as_utc(job.created_at), finished_at=as_utc(job.finished_at) if job.finished_at else None)


@dataclass(frozen=True)
class ClaimedRecommendation:
    job_id: UUID
    claim_id: UUID
    snapshot: dict


def process_next_recommendation(db: Session, *, fail_once: bool = False) -> bool:
    claim = _claim_recommendation(db)
    if claim is None:
        return False
    result, error = _calculate_recommendation(claim.job_id, claim.snapshot, fail_once=fail_once)
    _finish_recommendation(db, claim, result, error)
    return True


def _claim_recommendation(db: Session) -> ClaimedRecommendation | None:
    now = datetime.now(UTC)
    with db.begin():
        job = repository.next_job_for_update(db, now - timedelta(seconds=60))
        if job is None:
            return None
        job.claim_id = uuid4()
        job.started_at = now
        job.status = "RUNNING"
        return ClaimedRecommendation(job.job_id, job.claim_id, job.snapshot)


def _calculate_recommendation(job_id: UUID, snapshot: dict, *, fail_once: bool) -> tuple[dict | None, str | None]:
    if fail_once:
        return None, "INTERNAL_ERROR"
    if not CANDIDATES or (snapshot.get("data_version"), snapshot.get("formula_version")) not in SUPPORTED_VERSIONS:
        return None, "DATA_UNAVAILABLE"
    try:
        return build_result(job_id, snapshot), None
    except (ValidationError, KeyError, TypeError):
        return None, "DATA_UNAVAILABLE"
    except Exception:
        logger.exception("Could not calculate recommendation job %s", job_id)
        return None, "INTERNAL_ERROR"


def _finish_recommendation(db: Session, claim: ClaimedRecommendation, result: dict | None, error: str | None) -> None:
    with db.begin():
        job = db.get(RecommendationJob, claim.job_id, with_for_update=True)
        if job is not None and job.claim_id == claim.claim_id:
            job.result = result
            job.error_code = error
            job.status = "FAILED" if error else "SUCCEEDED"
            job.finished_at = datetime.now(UTC)
            job.claim_id = None
