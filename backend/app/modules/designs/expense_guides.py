from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field, ValidationError

from ...api.dependencies import CurrentUser
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from .schemas import ExpenseCategory


class ExpenseGuide(BaseModel):
    category: ExpenseCategory
    data_status: Literal["AVAILABLE", "INSUFFICIENT_SAMPLE", "MISSING_DATA"]
    source: str = Field(min_length=1)
    as_of: date
    monthly_amount_won: int | None = Field(default=None, ge=0)

    age_band: str | None = None
    household_size: int | None = Field(default=None, ge=1)


class GuideCatalog(BaseModel):
    data_version: str = Field(min_length=1)
    items: list[ExpenseGuide] = Field(min_length=1)


class ExpenseGuideResponse(BaseModel):
    items: list[ExpenseGuide]
    data_version: str


router = APIRouter(tags=["designs"])


@router.get("/expense-guides", operation_id="getExpenseGuides", responses={503: {"model": ErrorResponse}})
def get_expense_guides(
    request: Request, response: Response, user: CurrentUser,
    age_band: Annotated[str | None, Query(min_length=1, max_length=40)] = None,
    household_size: Annotated[int | None, Query(ge=1)] = None,
) -> SuccessResponse[ExpenseGuideResponse]:
    try:
        catalog = GuideCatalog.model_validate_json(request.app.state.settings.expense_guide_catalog)
    except ValidationError:
        raise ApiError(503, "DATA_UNAVAILABLE", "참고 생활비 자료를 확인할 수 없습니다.") from None
    items = [
        item for item in catalog.items
        if (age_band is None or item.age_band == age_band)
        and (household_size is None or item.household_size == household_size)
    ]
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=ExpenseGuideResponse(items=items, data_version=catalog.data_version),
                           meta=response_meta(request))
