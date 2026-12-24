import pandas as pd
import pytest

from data.pipelines.assemble_regional_candidates import (
    KEY, HOUSING_COLS, HOUSE_SCOPES, HOUSING_TYPES, RENT_TYPES, SAFETY_COLS, assemble_features,
)


@pytest.fixture
def tables():
    ids = [f"11{i:08d}" for i in range(427)]
    region = pd.DataFrame({KEY: ids, "region_code_version": "v1", "reference_date": "2026-10-31", **{f"base_{i}": 1 for i in range(24)}})
    safety = pd.DataFrame({KEY: ids, **{c: pd.array([None] + [1]*426, dtype="Int64") for c in SAFETY_COLS}})
    housing = pd.DataFrame([{KEY: code, "housing_type": scope, "policy_status": "DRAFT", "region_code_version": "v1", **{c: 0 for c in HOUSING_COLS}} for code in ids for scope in sorted(HOUSE_SCOPES)])
    rent = pd.DataFrame([{KEY: code, "period": "2026-10", "housing_type": kind, "rent_type": rent_type, "n": 30, "estimated_n": 1, "sample_status": "SUFFICIENT", "contract_scope": "NEW", "geography_reference_date": "2026-10-31"} for code in ids for kind in sorted(HOUSING_TYPES) for rent_type in sorted(RENT_TYPES)])
    return region, safety, housing, rent


def test_assembly_preserves_null_and_grain(tables):
    result = assemble_features(*tables)
    assert result.shape == (427, 39)
    assert result[KEY].is_unique
    assert pd.isna(result.loc[0, SAFETY_COLS[0]])
    assert not any(c.startswith("security_lights") for c in result.columns)
    assert "period" not in result.columns


@pytest.mark.parametrize("index", [0, 1, 2, 3])
def test_duplicate_keys_blocked(tables, index):
    frames = list(tables)
    frames[index] = pd.concat([frames[index], frames[index].iloc[:1]], ignore_index=True)
    with pytest.raises(ValueError, match="duplicate"):
        assemble_features(*frames)


def test_excluded_lights_blocked(tables):
    tables[1]["security_lights_observed_record_count"] = 1
    with pytest.raises(ValueError, match="Excluded lighting"):
        assemble_features(*tables)


def test_incomplete_grid_blocked(tables):
    with pytest.raises(ValueError, match="Incomplete rent grid"):
        assemble_features(*tables[:3], tables[3].iloc[1:])


def test_invalid_estimated_count_blocked(tables):
    tables[3].loc[0, "estimated_n"] = 31
    with pytest.raises(ValueError, match="Invalid sample"):
        assemble_features(*tables)


def test_geography_mismatch_blocked(tables):
    tables[3].loc[0, "geography_reference_date"] = "2026-09-30"
    with pytest.raises(ValueError, match="geography date"):
        assemble_features(*tables)


def test_small_sample_not_marked_sufficient(tables):
    tables[3].loc[0, "n"] = 29
    with pytest.raises(ValueError, match="Sample status"):
        assemble_features(*tables)


def test_changed_housing_policy_blocked(tables):
    tables[2].loc[0, "policy_status"] = "APPROVED"
    with pytest.raises(ValueError, match="Housing policy"):
        assemble_features(*tables)
