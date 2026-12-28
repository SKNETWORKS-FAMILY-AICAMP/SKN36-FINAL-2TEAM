from typing import Annotated

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

from ...api.dependencies import CurrentUser
from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ...integrations.kakao_local import PLACE_PAGE_SIZE
from . import details, service
from .schemas import (
    BoundaryResponse, FacilitiesResponse, LegalDongPricesResponse, Place, PriceDistributionResponse,
    PriceFilters, Region, RegionHierarchy, SearchPage,
)


class SearchRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def handle_search(request: Request) -> Response:
            try:
                return await handle(request)
            except RequestValidationError:
                raise ApiError(422, "INVALID_QUERY", "검색어와 페이지 입력값을 확인해 주세요.") from None

        return handle_search


router = APIRouter(tags=["regions"], responses={401: {"model": ErrorResponse}})
search_router = APIRouter(route_class=SearchRoute)
DongId = Annotated[str, Path(pattern=r"^[0-9]{10}$")]


@router.get("/regions", operation_id="listRegionHierarchy", responses={503: {"model": ErrorResponse}})
def list_regions(request: Request, response: Response, user: CurrentUser) -> SuccessResponse[RegionHierarchy]:
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=service.region_hierarchy(), meta=response_meta(request))


@search_router.get("/regions/search", operation_id="searchRegions", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (400, 422)})
def search_regions(request: Request, response: Response, user: CurrentUser, q: str,
                   cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                   ) -> SuccessResponse[SearchPage[Region]]:
    data = service.search_regions(q, limit, cursor, request.app.state.settings.jwt_secret)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@search_router.get("/locations/search", operation_id="searchLocations", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (422, 502, 504)})
def search_locations(request: Request, response: Response, user: CurrentUser, q: str,
                     cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=PLACE_PAGE_SIZE)] = 10,
                     ) -> SuccessResponse[SearchPage[Place]]:
    data = service.search_locations(q, limit, cursor, request.app.state.settings.jwt_secret, request.app.state.kakao_local)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


router.include_router(search_router)


@router.get("/regions/{dong_id}/boundary", operation_id="getRegionBoundary",
            responses={code: {"model": ErrorResponse} for code in (404, 422, 503)})
def get_boundary(dong_id: DongId, request: Request, response: Response, user: CurrentUser) -> SuccessResponse[BoundaryResponse]:
    data = details.get_boundary(dong_id)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/regions/{dong_id}/facilities", operation_id="listRegionFacilities", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (404, 422, 503)})
def list_facilities(dong_id: DongId, request: Request, response: Response, user: CurrentUser,
                    category: str | None = None, cursor: str | None = None,
                    limit: Annotated[int, Query(ge=1, le=100)] = 20) -> SuccessResponse[FacilitiesResponse]:
    data = details.list_facilities(dong_id, category, limit, cursor, request.app.state.settings.jwt_secret)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/regions/{dong_id}/price-distribution", operation_id="getPriceDistribution", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (404, 422)})
def get_price_distribution(dong_id: DongId, filters: Annotated[PriceFilters, Query()], request: Request,
                           response: Response, user: CurrentUser) -> SuccessResponse[PriceDistributionResponse]:
    data = details.get_price_distribution(dong_id, filters)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@router.get("/regions/{dong_id}/legal-dong-prices", operation_id="listLegalDongPrices", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (404, 422)})
def get_legal_dong_prices(dong_id: DongId, filters: Annotated[PriceFilters, Query()], request: Request,
                         response: Response, user: CurrentUser) -> SuccessResponse[LegalDongPricesResponse]:
    data = details.get_legal_dong_prices(dong_id, filters)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))
