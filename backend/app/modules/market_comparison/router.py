
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi import APIRouter, Request, Response

from ...api.dependencies import (
    CurrentUser,
    DatabaseSession,
)

from ...api.errors import (
    ErrorResponse,
    SuccessResponse,
    response_meta,
)

from .schemas import (
    MarketCompareRequest,
    MarketCompareResponse,
)

from .service import compare_member_budget


router = APIRouter(
    prefix="/designs",
    tags=["designs"],
)


KST = timezone(timedelta(hours=9))


@router.post(
    "/{design_id}/budget/compare",
    operation_id="compareMemberBudget",
    summary="회원 가용 예산 및 시장 월세 비교",
    responses={
        code: {"model": ErrorResponse}
        for code in (
            401,
            404,
            409,
            422,
            500,
            502,
            503,
            504,
        )
    },
)
def compare_budget(
    design_id: UUID,
    body: MarketCompareRequest,
    request: Request,
    response: Response,
    db: DatabaseSession,
    user: CurrentUser,
) -> SuccessResponse[MarketCompareResponse]:
    """최신 예산 계산 결과를 기준으로 시장 월세를 비교한다."""

    provider = getattr(
        request.app.state,
        "market_commute_provider",
        None,
    )

    min_sample_count = getattr(
        request.app.state,
        "market_comparison_min_samples",
        None,
    )

    data = compare_member_budget(
        db,
        user.user_id,
        design_id,
        body,
        provider=provider,
        min_sample_count=min_sample_count,
        as_of_date=datetime.now(KST).date(),
    )

    response.headers["Cache-Control"] = "no-store"

    return SuccessResponse(
        data=data,
        meta=response_meta(request),
    )
