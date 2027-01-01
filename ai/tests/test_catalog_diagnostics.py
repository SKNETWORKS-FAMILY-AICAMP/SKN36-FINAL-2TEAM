"""#193 Tool과 Engine 분리 구조 실행 검증."""
import json

import pytest

from app.core.config import load_amenity_catalog
from app.core.enums import AmenityGroup, ToolStatus
from app.engines.catalog_diagnostics import CatalogDiagnostics, summarize_catalog
from app.schemas.catalog import AmenityGroupCatalog
from app.schemas.common import ToolMeta, ToolResult
from app.tools.catalog_diagnostics import inspect_catalog, main


@pytest.fixture
def catalog():
    return load_amenity_catalog()


@pytest.fixture
def meta(catalog):
    return ToolMeta(
        request_id="req-diagnostic",
        trace_id="trace-diagnostic",
        contract_version="2.0",
        model_version="0.1.0",
        data_version=catalog.catalog_version,
    )


def test_engine_independent_with_synthetic_input():
    # 파일이나 실제 config 없이 Engine만 호출
    groups = list(AmenityGroup)
    mapping = {f"TEST_{i}": group for i, group in enumerate(groups)}
    active = list(mapping)
    mapping["INACTIVE_TEST"] = groups[0]
    catalog = AmenityGroupCatalog(
        catalog_version="synthetic-v1",
        active_group_codes=groups,
        facility_to_group=mapping,
        active_facility_codes=active,
    )
    result = summarize_catalog(catalog)
    assert result.group_count == 7
    assert result.active_facility_count == 7
    assert result.mapped_facility_count == 8
    assert result.inactive_facility_codes == ["INACTIVE_TEST"]
    assert set(result.active_facility_counts_by_group.values()) == {1}


def test_engine_actual_catalog_summary(catalog):
    result = summarize_catalog(catalog)
    assert result.catalog_version == catalog.catalog_version
    assert result.group_count == 7
    assert result.mapped_facility_count == 15
    assert result.active_facility_count == 14
    assert result.inactive_facility_codes == ["SHOPPING"]
    assert sum(result.active_facility_counts_by_group.values()) == 14


def test_engine_does_not_mutate_input(catalog):
    before = catalog.model_dump()
    first = summarize_catalog(catalog)
    second = summarize_catalog(catalog)
    assert first == second
    assert catalog.model_dump() == before


def test_tool_returns_engine_result(catalog, meta):
    result = inspect_catalog(catalog, meta=meta)
    assert result.status == ToolStatus.OK
    assert result.data == summarize_catalog(catalog)
    assert result.error is None
    assert result.warnings == []
    assert result.meta == meta


def test_tool_calls_engine(catalog, meta, monkeypatch):
    calls = []

    def spy(value):
        calls.append(value)
        return summarize_catalog(value)

    monkeypatch.setattr("app.tools.catalog_diagnostics.summarize_catalog", spy)
    inspect_catalog(catalog, meta=meta)
    assert calls == [catalog]


def test_tool_json_roundtrip(catalog, meta):
    result = inspect_catalog(catalog, meta=meta)
    restored = ToolResult[CatalogDiagnostics].model_validate_json(
        result.model_dump_json()
    )
    assert restored == result


def test_cli_smoke(capsys):
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "OK"
    assert result["data"]["active_facility_count"] == 14
    assert result["data"]["inactive_facility_codes"] == ["SHOPPING"]
