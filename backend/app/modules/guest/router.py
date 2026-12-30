from datetime import datetime

from anyio import fail_after, to_thread
from fastapi import APIRouter, Depends, Request, Response

from ...api.dependencies import DatabaseSession
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ..legal.guest import GuestLegalRequest, GuestLegalResponse, ask_guest_legal
from ..market_comparison.router import KST
from . import flow, service
from .schemas import (
    GuestCalculate, GuestCalculationResult, GuestChatRequest, GuestChatResponse,
    GuestLifestyleRequest, GuestLifestyleResponse, GuestMarketRequest, GuestMarketResponse,
    GuestRecommendation, GuestRecommendationResult,
)


RECOMMENDATION_TIMEOUT_SECONDS = 2


def check_guest_rate_limit(request: Request) -> None:
    host = request.client.host if request.client else "unknown"
    if not request.app.state.guest_limiter.allow(host):
        raise ApiError(429, "RATE_LIMITED", "비회원 요청이 많습니다. 잠시 후 다시 시도해 주세요.")


router = APIRouter(prefix="/guest", tags=["guest"], dependencies=[Depends(check_guest_rate_limit)],
                   responses={code: {"model": ErrorResponse} for code in (422, 429)})


@router.post("/designs/calculate", operation_id="calculateGuestDesign",
             responses={code: {"model": ErrorResponse} for code in (502, 503, 504)})
def calculate_guest_design(body: GuestCalculate, request: Request, response: Response) -> SuccessResponse[GuestCalculationResult]:
    provider = request.app.state.budget_limit_provider
    data = service.calculate(body.input, provider)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


model_errors = {code: {"model": ErrorResponse} for code in (502, 503, 504)}


@router.post("/legal/ask", operation_id="askGuestLegalQuestion", responses=model_errors)
def ask_legal(body: GuestLegalRequest, request: Request, response: Response) -> SuccessResponse[GuestLegalResponse]:
    data = ask_guest_legal(
        body, request.app.state.guest_legal_model, request.app.state.settings.guest_legal_source_registry,
        request_id=request.state.request_id, as_of=datetime.now(KST).date(),
    )
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("/chats/messages", operation_id="sendGuestChatMessage", responses=model_errors,
             response_model_exclude_unset=True)
def send_guest_message(body: GuestChatRequest, request: Request, response: Response) -> SuccessResponse[GuestChatResponse]:
    provider = request.app.state.guest_recommend_chat if body.chatbot_type == "RECOMMENDATION" else request.app.state.guest_assist_chat
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=flow.chat(body, provider), meta=response_meta(request))


@router.post("/budget/compare", operation_id="compareGuestBudget", responses={409: {"model": ErrorResponse}, **model_errors})
def compare_guest_budget(body: GuestMarketRequest, request: Request, response: Response,
                         db: DatabaseSession) -> SuccessResponse[GuestMarketResponse]:
    data = flow.compare_market(db, body, request.app.state.guest_market_commute,
                               request.app.state.settings.guest_market_min_samples, datetime.now(KST).date())
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.post("/lifestyle/analyze", operation_id="analyzeGuestLifestyle", responses=model_errors)
def analyze_guest_lifestyle(body: GuestLifestyleRequest, request: Request,
                            response: Response) -> SuccessResponse[GuestLifestyleResponse]:
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=flow.analyze_lifestyle(
        body, request.app.state.guest_lifestyle_model, request.app.state.settings.guest_lifestyle_presets,
    ),
                           meta=response_meta(request))


@router.post("/recommendations", operation_id="createGuestRecommendation", responses=model_errors)
async def create_guest_recommendation(body: GuestRecommendation, request: Request,
                                      response: Response) -> SuccessResponse[GuestRecommendationResult]:
    try:
        with fail_after(request.app.state.settings.model_timeout_seconds + RECOMMENDATION_TIMEOUT_SECONDS):
            data = await to_thread.run_sync(service.recommend, body, request.app.state.guest_recommendation_executor,
                                            abandon_on_cancel=True)
    except TimeoutError:
        raise ApiError(504, "RECOMMENDATION_TIMEOUT", "추천 계산 시간이 초과되었습니다. 다시 시도해 주세요.") from None
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))
