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
            for key in (AuthSession.session_id, AccountDeletion.user_id, RecommendationJob.job_id, ReportJob.job_id):
                db.execute(select(key).limit(1))

        profile = state.recommendation_development_profile
        if profile is not None:
            provider = profile.housing_provider
            sources = (provider.master, provider.binding.ledger, provider.binding.assignments, provider.binding.price_samples)
            if not all(source.path.is_file() for source in sources):
                logger.warning("Readiness recommendation data is unavailable")
                return False
        return True
    except (OSError, SQLAlchemyError) as exc:
        logger.warning("Readiness dependency check failed (%s)", type(exc).__name__)
        return False
    finally:
        state.readiness_probe_lock.release()
