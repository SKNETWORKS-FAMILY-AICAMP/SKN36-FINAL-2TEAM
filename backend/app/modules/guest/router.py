from anyio import fail_after, to_thread
from fastapi import APIRouter, Depends, Request, Response

from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from . import service
from .schemas import GuestCalculate, GuestCalculationResult, GuestRecommendation, GuestRecommendationResult


RECOMMENDATION_TIMEOUT_SECONDS = 2


def check_guest_rate_limit(request: Request) -> None:
    host = request.client.host if request.client else "unknown"
    if not request.app.state.guest_limiter.allow(host):
        raise ApiError(429, "RATE_LIMITED", "비회원 요청이 많습니다. 잠시 후 다시 시도해 주세요.")


router = APIRouter(prefix="/guest", tags=["guest"], dependencies=[Depends(check_guest_rate_limit)],
                   responses={code: {"model": ErrorResponse} for code in (422, 429)})


@router.post("/designs/calculate", operation_id="calculateGuestDesign", responses={503: {"model": ErrorResponse}})
def calculate_guest_design(body: GuestCalculate, request: Request, response: Response) -> SuccessResponse[GuestCalculationResult]:
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=service.calculate(body.input), meta=response_meta(request))


@router.post("/recommendations", operation_id="createGuestRecommendation", responses={504: {"model": ErrorResponse}})
async def create_guest_recommendation(body: GuestRecommendation, request: Request,
                                      response: Response) -> SuccessResponse[GuestRecommendationResult]:
    try:
        with fail_after(RECOMMENDATION_TIMEOUT_SECONDS):
            data = await to_thread.run_sync(service.recommend, body, abandon_on_cancel=True)
    except TimeoutError:
        raise ApiError(504, "RECOMMENDATION_TIMEOUT", "추천 계산 시간이 초과되었습니다. 다시 시도해 주세요.") from None
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))
