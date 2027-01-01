"""독립 계산 엔진의 최소 실행 예제: 활성 시설 카탈로그 집계.

추천 점수 또는 주거지 추천 산식이 아니라 개발 환경 진단용이다.
네트워크, DB, 환경변수, Tool, Agent 및 설정 파일 로딩에 의존하지 않는다.
"""
from app.core.enums import AmenityGroup
from app.core.types import Count
from app.schemas.catalog import AmenityGroupCatalog
from app.schemas.common import BaseSchema


class CatalogDiagnostics(BaseSchema):
    catalog_version: str
    group_count: Count
    mapped_facility_count: Count
    active_facility_count: Count
    inactive_facility_codes: list[str]
    active_facility_counts_by_group: dict[AmenityGroup, Count]


def summarize_catalog(catalog: AmenityGroupCatalog) -> CatalogDiagnostics:
    """검증된 카탈로그의 현황을 계산한다. 입력을 변경하지 않는다."""
    counts = {group: 0 for group in catalog.active_group_codes}
    active = set(catalog.active_facility_codes)

    for code in active:
        counts[catalog.facility_to_group[code]] += 1

    return CatalogDiagnostics(
        catalog_version=catalog.catalog_version,
        group_count=len(counts),
        mapped_facility_count=len(catalog.facility_to_group),
        active_facility_count=len(active),
        inactive_facility_codes=sorted(set(catalog.facility_to_group) - active),
        active_facility_counts_by_group=counts,
    )
