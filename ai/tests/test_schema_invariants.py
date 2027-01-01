"""공용 스키마의 교차 필드 검증 회귀 테스트."""
from itertools import permutations

import pytest
from pydantic import ValidationError

from app.core.config import load_amenity_catalog, load_weight_presets
from app.core.enums import AmenityGroup, ToolStatus
from app.schemas.catalog import AmenityGroupCatalog
from app.schemas.common import ToolError, ToolMeta, ToolResult
from app.schemas.weights import Upper, WeightPresets, WeightSnapshot


@pytest.mark.parametrize(
    "weights",
    [
        [0.45, 0.35, 0.20],
        [0.60, 0.25, 0.15],
        [0.30, 0.50, 0.20],
        [0.50, 0.30, 0.19],
    ],
)
def test_reject_nonfixed_rank_weights(weights):
    data = load_weight_presets().model_dump(mode="json")
    data["rank_weights"] = weights
    with pytest.raises(ValidationError):
        WeightPresets.model_validate(data)


@pytest.mark.parametrize("weights", list(permutations((0.50, 0.30, 0.20))))
def test_upper_accepts_all_priority_permutations(weights):
    result = Upper(housing=weights[0], commute=weights[1], life=weights[2])
    assert (result.housing, result.commute, result.life) == weights


@pytest.mark.parametrize(
    "weights",
    [(0.45, 0.35, 0.2), (0.4, 0.3, 0.3), (0.5, 0.5, 0.5)],
)
def test_upper_rejects_unapproved_weights(weights):
    with pytest.raises(ValidationError):
        Upper(housing=weights[0], commute=weights[1], life=weights[2])


@pytest.fixture
def snapshot_data():
    return {
        "upper": {"housing": 0.5, "commute": 0.3, "life": 0.2},
        "group_weights": {g.value: 1 / 7 for g in AmenityGroup},
        "active_group_codes": [g.value for g in AmenityGroup],
        "ready": True,
        "weight_version": "test-1",
        "catalog_version": "test-1",
        "preset_version": "test-1",
        "weight_rule_version": "rank-50-30-20-v1",
        "revision_id": "rev-001",
    }


@pytest.mark.parametrize("key", ["upper", "group_weights"])
def test_ready_snapshot_requires_both_weight_objects(snapshot_data, key):
    snapshot_data[key] = None
    with pytest.raises(ValidationError):
        WeightSnapshot.model_validate(snapshot_data)


def test_not_ready_snapshot_allows_missing_weights(snapshot_data):
    snapshot_data.update(upper=None, group_weights=None, ready=False)
    assert WeightSnapshot.model_validate(snapshot_data).ready is False


@pytest.mark.parametrize("ready", [True, False])
def test_duplicate_snapshot_groups_rejected(snapshot_data, ready):
    snapshot_data["active_group_codes"] = ["health"] * 7
    snapshot_data["ready"] = ready
    with pytest.raises(ValidationError):
        WeightSnapshot.model_validate(snapshot_data)


def test_missing_snapshot_group_when_ready(snapshot_data):
    snapshot_data["active_group_codes"].remove("health")
    with pytest.raises(ValidationError):
        WeightSnapshot.model_validate(snapshot_data)


def test_group_weight_keys_must_match_catalog(snapshot_data):
    snapshot_data["group_weights"].pop("health")
    with pytest.raises(ValidationError):
        WeightSnapshot.model_validate(snapshot_data)


def test_group_weight_sum_rejected(snapshot_data):
    snapshot_data["group_weights"]["health"] = 0.5
    with pytest.raises(ValidationError):
        WeightSnapshot.model_validate(snapshot_data)


def test_not_ready_can_report_no_catalog(snapshot_data):
    snapshot_data.update(
        upper=None, group_weights=None, active_group_codes=[], ready=False
    )
    assert WeightSnapshot.model_validate(snapshot_data).active_group_codes == []


@pytest.fixture
def catalog_data():
    return load_amenity_catalog().model_dump(mode="json")


def test_catalog_rejects_duplicate_groups(catalog_data):
    catalog_data["active_group_codes"] = ["health"] * 7
    with pytest.raises(ValidationError):
        AmenityGroupCatalog.model_validate(catalog_data)


def test_catalog_rejects_duplicate_facilities(catalog_data):
    catalog_data["active_facility_codes"].append("FITNESS")
    with pytest.raises(ValidationError):
        AmenityGroupCatalog.model_validate(catalog_data)


def test_catalog_rejects_unmapped_facility(catalog_data):
    catalog_data["active_facility_codes"].append("UNKNOWN")
    with pytest.raises(ValidationError):
        AmenityGroupCatalog.model_validate(catalog_data)


def test_catalog_rejects_group_without_active_facility(catalog_data):
    catalog_data["active_facility_codes"].remove("VET")
    with pytest.raises(ValidationError):
        AmenityGroupCatalog.model_validate(catalog_data)


def test_catalog_rejects_blank_facility_code(catalog_data):
    catalog_data["facility_to_group"]["  "] = "health"
    with pytest.raises(ValidationError):
        AmenityGroupCatalog.model_validate(catalog_data)


def test_catalog_preserves_inactive_facility_mapping(catalog_data):
    catalog = AmenityGroupCatalog.model_validate(catalog_data)
    assert len(catalog.active_facility_codes) == 14
    assert catalog.facility_to_group["SHOPPING"] == AmenityGroup.LEISURE
    assert "SHOPPING" not in catalog.active_facility_codes


@pytest.fixture
def tool_meta():
    return ToolMeta(
        request_id="req-001",
        trace_id="trace-001",
        contract_version="2.0",
        model_version="0.1.0",
        data_version="1.0",
    )


def test_ok_requires_data(tool_meta):
    with pytest.raises(ValidationError):
        ToolResult[dict](
            status=ToolStatus.OK, data=None, warnings=[], error=None, meta=tool_meta
        )


def test_ok_cannot_contain_error(tool_meta):
    with pytest.raises(ValidationError):
        ToolResult[dict](
            status=ToolStatus.OK,
            data={},
            warnings=[],
            error=ToolError(code="ERROR", message="test"),
            meta=tool_meta,
        )


@pytest.mark.parametrize("data", [0, False, [], {}])
def test_ok_accepts_non_null_falsy_results(tool_meta, data):
    result = ToolResult[type(data)](
        status=ToolStatus.OK, data=data, warnings=[], error=None, meta=tool_meta
    )
    assert result.data == data


@pytest.mark.parametrize(
    "status",
    [ToolStatus.PARTIAL, ToolStatus.NO_DATA, ToolStatus.NEEDS_INPUT,
     ToolStatus.REJECTED, ToolStatus.ERROR],
)
def test_non_success_preserves_existing_nullable_contract(tool_meta, status):
    result = ToolResult[dict](
        status=status, data=None, warnings=[], error=None, meta=tool_meta
    )
    assert result.data is None
