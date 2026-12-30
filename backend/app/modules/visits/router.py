from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from fastapi import APIRouter, Depends, Query, Response
from starlette.requests import Request

from ...api.errors import ApiError, ErrorResponse, SuccessResponse, response_meta
from ..designs.schemas import DesignInput
from ..regions.router import check_region_rate_limit


router = APIRouter(prefix="/visits", tags=["visits"], dependencies=[Depends(check_region_rate_limit)])
VisitStage = Literal["BEFORE", "DURING", "AFTER"]
TEMPLATE_VERSION = 1

# 팀 v8.31/Flutter의 고정 방문 준비·현장·후속 점검 항목.
TEMPLATE: dict[VisitStage, tuple[tuple[str, str], ...]] = {
    "BEFORE": (
        ("schedule", "방문 시간과 이동 경로를 확인했어요"),
        ("supplies", "줄자·필기 도구 등 준비물을 챙겼어요"),
        ("questions", "궁금한 점을 미리 적었어요"),
    ),
    "DURING": (
        ("water", "수압과 물 빠짐을 확인했어요"),
        ("condition", "누수·곰팡이 흔적을 살펴봤어요"),
        ("environment", "창문·환기·주변 소음을 확인했어요"),
        ("equipment", "콘센트·보일러·잠금장치를 확인했어요"),
    ),
    "AFTER": (
        ("unchecked", "확인하지 못한 항목을 정리했어요"),
        ("followup", "다시 물어볼 질문을 적었어요"),
        ("review", "추가 확인이 필요한 내용을 정리했어요"),
    ),
}


class VisitTemplateItem(DesignInput):
    check_id: UUID
    category: str
    label: str
    status: Literal["UNCONFIRMED"] = "UNCONFIRMED"
    version: int
    stage: VisitStage


class VisitTemplate(DesignInput):
    template_version: int
    items: list[VisitTemplateItem]


@router.get("/templates", operation_id="getVisitTemplate",
            responses={404: {"model": ErrorResponse}, 429: {"model": ErrorResponse}})
def get_template(
    request: Request, response: Response, template_version: Annotated[int, Query(ge=1)] = TEMPLATE_VERSION,
) -> SuccessResponse[VisitTemplate]:
    if template_version != TEMPLATE_VERSION:
        raise ApiError(404, "VISIT_TEMPLATE_NOT_FOUND", "요청한 방문 점검표 버전을 찾을 수 없습니다.")
    items = [
        VisitTemplateItem(
            check_id=uuid5(NAMESPACE_URL, f"escape-home:visit-template:{template_version}:{stage}:{category}"),
            category=category, label=label, version=template_version, stage=stage,
        )
        for stage, rows in TEMPLATE.items() for category, label in rows
    ]
    response.headers["Cache-Control"] = "no-store"
    return SuccessResponse(data=VisitTemplate(template_version=template_version, items=items), meta=response_meta(request))
