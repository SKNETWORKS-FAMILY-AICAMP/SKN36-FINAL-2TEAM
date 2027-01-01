from logging import getLogger
from typing import Literal

from anyio import fail_after, to_thread
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from ..modules.account.models import AccountDeletion, AuthSession
from ..modules.recommendations.models import RecommendationJob
from ..modules.reports.models import ReportJob
from ..db.v08 import ensure_service_role, uses_v08
from .errors import ApiError, ErrorResponse, SuccessResponse, response_meta


router = APIRouter(prefix="/health", tags=["health"])
logger = getLogger(__name__)
READY_TIMEOUT_SECONDS = 2.0


class Liveness(BaseModel):
    status: Literal["UP"] = "UP"


class Readiness(BaseModel):
    status: Literal["READY"] = "READY"


@router.get("/live", operation_id="getLiveness", responses={503: {"model": ErrorResponse}})
async def get_liveness(request: Request, response: Response) -> SuccessResponse[Liveness]:
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=Liveness(), meta=response_meta(request))


@router.get("/ready", operation_id="getReadiness", responses={503: {"model": ErrorResponse}})
async def get_readiness(request: Request, response: Response) -> SuccessResponse[Readiness]:
    try:
        with fail_after(READY_TIMEOUT_SECONDS):
            async with request.app.state.readiness_request_lock:
                ready = await to_thread.run_sync(_probe_dependencies, request, abandon_on_cancel=True)
    except TimeoutError:
        logger.warning("Readiness dependency probe timed out")
        ready = False
    if not ready:
        raise ApiError(503, "NOT_READY", "서비스를 준비 중입니다.")
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=Readiness(), meta=response_meta(request))


def _probe_dependencies(request: Request) -> bool:
    state = request.app.state
    # Keep a timed-out database operation from spawning additional blocked probes.
    if not state.readiness_probe_lock.acquire(blocking=False):
        return False
    try:
        with state.session_factory() as db:
            if db.get_bind().dialect.name == "postgresql":
                db.execute(text("SET LOCAL statement_timeout = '1000ms'"))
            db.execute(select(1))
            # These queues live in PostgreSQL. An empty queue is ready.
            if uses_v08(db):
                ensure_service_role(db, "eh_r3_api")
                for statement in (
                    "SELECT user_id FROM auth.users LIMIT 1",
                    "SELECT design_id FROM design.designs LIMIT 1",
                    "SELECT job_id FROM ops.jobs LIMIT 1",
                    "SELECT policy_id FROM policy.published LIMIT 1",
                    "SELECT document_id FROM contract.api_document_state LIMIT 1",
                    "SELECT job_id FROM contract.api_analysis_jobs LIMIT 1",
                    "SELECT job_id FROM ops.api_report_jobs LIMIT 1",
                    "SELECT job_id FROM ops.api_report_pdfs LIMIT 1",
                    "SELECT visit_id FROM life.visits LIMIT 1",
                    "SELECT run_id FROM ops.api_data_run_list LIMIT 1",
                    "SELECT retry_job_id FROM ops.api_recommendation_retries LIMIT 1",
                    "SELECT weight_id FROM design.api_preference_weights LIMIT 1",
                    "SELECT release_id FROM reco.preview_dongs LIMIT 1",
                    "SELECT revision_id FROM design.api_revision_archive LIMIT 1",
                    "SELECT item_id FROM reco.api_item_sample_archive LIMIT 1",
                    "SELECT item_id FROM reco.api_point_sample_archive LIMIT 1",
                ):
                    db.execute(text(statement))
                required = set(state.settings.v08_required_workers)
                if state.settings.database_recommendation_url:
                    required.add("recommendation")
                if required and not db.scalar(text("""
                    SELECT NOT EXISTS (
                        SELECT FROM unnest(CAST(:services AS text[])) AS required(service)
                        LEFT JOIN ops.api_worker_heartbeat h USING(service)
                        WHERE h.seen_at IS NULL OR h.seen_at<=clock_timestamp()-interval '2 minutes'
                    )
                """), {"services": sorted(required)}):
                    return False
            else:
                for key in (AuthSession.session_id, AccountDeletion.user_id, RecommendationJob.job_id, ReportJob.job_id):
                    db.execute(select(key).limit(1))
        if state.identity_sessions is not None:
            with state.identity_sessions() as identity_db:
                identity_db.execute(text("SET LOCAL statement_timeout = '1000ms'"))
                ensure_service_role(identity_db, "eh_v08_identity")
                identity_db.execute(text("SELECT session_id FROM auth.refresh_sessions LIMIT 1"))

        profile = state.recommendation_development_profile
        if profile is not None:
            provider = profile.housing_provider
            sources = (provider.master, provider.binding.ledger, provider.binding.assignments, provider.binding.price_samples)
            if not all(source.path.is_file() for source in sources):
                logger.warning("Readiness recommendation data is unavailable")
                return False
        model_readiness = getattr(state, "model_health_ready", None)
        if model_readiness is not None:
            model_readiness.probe()
        return True
    except (ApiError, OSError, SQLAlchemyError) as exc:
        logger.warning("Readiness dependency check failed (%s)", type(exc).__name__)
        return False
    finally:
        state.readiness_probe_lock.release()
