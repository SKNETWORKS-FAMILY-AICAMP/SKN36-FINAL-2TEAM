import pytest

from pydantic import ValidationError

from app.core.enums import ToolStatus
from app.schemas.common import ToolMeta, ToolResult

@pytest.fixture
def meta():
    return ToolMeta(
        request_id="req-001",
        trace_id="trace-001",
        contract_version="2.0",
        model_version="0.1.0",
        data_version="1.0",
    )

def test_success_result(meta):
    result = ToolResult[dict](
        status=ToolStatus.OK,
        data={"max_monthly_rent": 600000},
        warnings=[],
        error=None,
        meta=meta,
    )

    assert result.status == ToolStatus.OK
    assert result.data["max_monthly_rent"] == 600000

def test_nullable_data(meta):
    result = ToolResult[dict](
        status=ToolStatus.NO_DATA,
        data=None,
        warnings=[],
        error=None,
        meta=meta,
    )

    assert result.data is None

def test_missing_required_data(meta):
    with pytest.raises(ValidationError):
        ToolResult[dict](
            status=ToolStatus.OK,
            warnings=[],
            error=None,
            meta=meta,
        )

def test_invalid_status(meta):
    with pytest.raises(ValidationError):
        ToolResult[dict](
            status="INVALID",
            data=None,
            warnings=[],
            error=None,
            meta=meta,
        )

def test_extra_field(meta):
    with pytest.raises(ValidationError):
        ToolResult[dict](
            status=ToolStatus.OK,
            data={},
            warnings=[],
            error=None,
            meta=meta,
            unknown_field="invalid",
        )