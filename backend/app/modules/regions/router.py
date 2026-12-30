from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute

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


def check_region_rate_limit(request: Request) -> None:
    host = request.client.host if request.client else "unknown"
    if not request.app.state.public_region_limiter.allow(host):
        raise ApiError(429, "RATE_LIMITED", "지역·장소 조회 요청이 많습니다. 잠시 후 다시 시도해 주세요.")


router = APIRouter(tags=["regions"])
public_router = APIRouter(
    dependencies=[Depends(check_region_rate_limit)], responses={429: {"model": ErrorResponse}},
)
search_router = APIRouter(route_class=SearchRoute)
DongId = Annotated[str, Path(pattern=r"^[0-9]{10}$")]


@public_router.get("/regions", operation_id="listRegionHierarchy", responses={503: {"model": ErrorResponse}})
def list_regions(request: Request, response: Response) -> SuccessResponse[RegionHierarchy]:
    response.headers["Cache-Control"] = "no-store"
    data = service.region_hierarchy(request.app.state.recommendation_development_profile)
    return SuccessResponse(data=data, meta=response_meta(request))


@search_router.get("/regions/search", operation_id="searchRegions", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (400, 422, 503)})
def search_regions(request: Request, response: Response, q: str,
                   cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 20,
                   ) -> SuccessResponse[SearchPage[Region]]:
    data = service.search_regions(
        q, limit, cursor, request.app.state.settings.jwt_secret,
        request.app.state.recommendation_development_profile,
    )
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@search_router.get("/locations/search", operation_id="searchLocations", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (422, 502, 504)})
def search_locations(request: Request, response: Response, q: str,
                     cursor: str | None = None, limit: Annotated[int, Query(ge=1, le=PLACE_PAGE_SIZE)] = 10,
                     ) -> SuccessResponse[SearchPage[Place]]:
    data = service.search_locations(q, limit, cursor, request.app.state.settings.jwt_secret, request.app.state.kakao_local)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@public_router.get("/regions/{dong_id}/boundary", operation_id="getRegionBoundary",
            responses={code: {"model": ErrorResponse} for code in (404, 422, 503)})
def get_boundary(dong_id: DongId, request: Request, response: Response) -> SuccessResponse[BoundaryResponse]:
    data = details.get_boundary(dong_id, request.app.state.recommendation_development_profile)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@public_router.get("/regions/{dong_id}/facilities", operation_id="listRegionFacilities",
            responses={code: {"model": ErrorResponse} for code in (404, 422, 503)})
def list_facilities(dong_id: DongId, request: Request, response: Response,
                    category: str | None = None, cursor: str | None = None,
                    limit: Annotated[int, Query(ge=1, le=100)] = 20) -> SuccessResponse[FacilitiesResponse]:
    data = details.list_facilities(dong_id, category, limit, cursor, request.app.state.settings.jwt_secret,
                                   request.app.state.recommendation_development_profile)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@public_router.get("/regions/{dong_id}/price-distribution", operation_id="getPriceDistribution", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (404, 422, 503)})
def get_price_distribution(dong_id: DongId, filters: Annotated[PriceFilters, Query()], request: Request,
                           response: Response) -> SuccessResponse[PriceDistributionResponse]:
    data = details.get_price_distribution(dong_id, filters, request.app.state.recommendation_development_profile)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


@public_router.get("/regions/{dong_id}/legal-dong-prices", operation_id="listLegalDongPrices", response_model_exclude_none=True,
            responses={code: {"model": ErrorResponse} for code in (404, 422, 503)})
def get_legal_dong_prices(dong_id: DongId, filters: Annotated[PriceFilters, Query()], request: Request,
                         response: Response) -> SuccessResponse[LegalDongPricesResponse]:
    data = details.get_legal_dong_prices(dong_id, filters, request.app.state.recommendation_development_profile)
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=data, meta=response_meta(request))


public_router.include_router(search_router)
router.include_router(public_router)
