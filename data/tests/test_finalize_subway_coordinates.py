import pandas as pd
import pytest
from data.integration.transit_quality.finalize_subway_coordinates import apply_decisions, run


def fixture():
    s = pd.DataFrame({"handled_record_id": ["a", "b"], "lat": [37.51, float("nan")],
                      "lon": [127.01, 127.02], "station_code": ["0244", "A05"]})
    d = pd.DataFrame([dict(station_key="a", original_lat=37.51, original_lon=127.01,
                           effective_lat=37.56, effective_lon=127.05,
                           coordinate_policy="TEST", reference_station_code="0244",
                           mapping_status="CODE_NAME_LINE_MATCH")])
    return s, d


def test_overlay_preserves_original_and_nulls():
    s, d = fixture()
    out = apply_decisions(s, d)
    pd.testing.assert_frame_equal(out[s.columns], s)
    assert out.loc[0, "effective_lat"] == 37.56
    assert pd.isna(out.loc[1, "effective_lat"])
    assert out.loc[1, "coordinate_policy"] == "ORIGINAL_UNCHANGED"
    assert out.loc[0, "reference_station_code"] == "0244"


def test_duplicate_or_stale_decision_rejected():
    s, d = fixture()
    with pytest.raises(ValueError, match="Duplicate"):
        apply_decisions(s, pd.concat([d, d]))
    d.loc[0, "original_lat"] = 37.59
    with pytest.raises(ValueError, match="Original coordinate mismatch"):
        apply_decisions(s, d)


def test_explicit_approval_required():
    with pytest.raises(ValueError, match="approve-seven"):
        run(None, None, None, None, None)
