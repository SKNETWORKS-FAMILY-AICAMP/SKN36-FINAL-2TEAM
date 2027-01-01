"""내부 개발 진단용 Tool: Engine 결과를 공통 ToolResult로 반환.

서비스용 18개 Tool 목록에는 등록하지 않는다. API/Agent 호출도 추가하지 않는다.
실행 예: uv run python -m app.tools.catalog_diagnostics
"""
from uuid import uuid4

from app.core.enums import ToolStatus
from app.engines.catalog_diagnostics import CatalogDiagnostics, summarize_catalog
from app.schemas.catalog import AmenityGroupCatalog
from app.schemas.common import ToolMeta, ToolResult


def inspect_catalog(
    catalog: AmenityGroupCatalog,
    *,
    meta: ToolMeta,
) -> ToolResult[CatalogDiagnostics]:
    """검증된 입력을 엔진에 전달하고 표준 성공 응답으로 변환한다."""
    return ToolResult[CatalogDiagnostics](
        status=ToolStatus.OK,
        data=summarize_catalog(catalog),
        warnings=[],
        error=None,
        meta=meta,
    )


def main() -> None:
    """로컬 진단. 설정 파일 로딩 실패 시 예외와 nonzero exit을 유지한다."""
    from app.core.config import load_amenity_catalog

    catalog = load_amenity_catalog()
    request_id = str(uuid4())
    meta = ToolMeta(
        request_id=request_id,
        trace_id=request_id,
        contract_version="2.0",
        model_version="0.1.0",
        data_version=catalog.catalog_version,
    )
    print(inspect_catalog(catalog, meta=meta).model_dump_json(indent=2))


if __name__ == "__main__":
    main()
