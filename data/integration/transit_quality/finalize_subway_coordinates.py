"""Issue #98 Step 1: build a coordinate-only master from verified correction artifacts."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import tempfile

import pandas as pd
from .apply_subway_coordinate_policy import CODES, POLICY, REFERENCE_SHA, REFERENCE_URL, meters, sha, station_name

SEVEN_POLICY = "SEOUL_TAIMS_SEVEN_PROJECT_V1"
# Source and TAIMS codes intentionally remain separate.
TARGETS = {
    ("2호선", "0244", "용답"): ("0244", "IDENTITY_MATCH_NO_NAMED_BUS_SUPPORT"),
    ("2호선", "0217", "잠실새내"): ("0217", "IDENTITY_MATCH_BUS_SUPPORT"),
    ("2호선", "0245", "신답"): ("0245", "IDENTITY_MATCH_BUS_SUPPORT"),
    ("5호선", "2516", "발산"): ("2516", "IDENTITY_MATCH_BUS_SUPPORT"),
    ("1호선", "0155", "동대문"): ("0155", "IDENTITY_MATCH_BUS_SUPPORT"),
    ("공항철도선", "A05", "김포공항"): ("4207", "PROJECT_NAME_LINE_LOCATION_MATCH"),
    ("9호선", "0935", "한성백제"): ("4135", "PROJECT_NAME_LINE_LOCATION_MATCH"),
}
ALIASES = {"공항철도1호선": "공항철도선", "9호선(연장)": "9호선"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def close(a, b):
    return math.isclose(float(a), float(b), rel_tol=0, abs_tol=1e-9)


def load_report(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_csv(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def apply_decisions(stations, decisions):
    """Only add overlay columns; preserve all original columns and station identity."""
    require(stations.handled_record_id.notna().all() and stations.handled_record_id.is_unique,
            "Invalid station keys")
    require(decisions.station_key.is_unique and decisions.station_key.isin(stations.handled_record_id).all(),
            "Duplicate or unknown correction key")
    out = stations.copy()
    out["effective_lat"] = out.lat
    out["effective_lon"] = out.lon
    out["coordinate_policy"] = "ORIGINAL_UNCHANGED"
    out["reference_station_code"] = pd.Series(pd.NA, index=out.index, dtype="string")
    out["reference_mapping_status"] = pd.Series(pd.NA, index=out.index, dtype="string")
    for row in decisions.itertuples(index=False):
        idx = out.index[out.handled_record_id.eq(row.station_key)][0]
        s = out.loc[idx]
        require(close(s.lat, row.original_lat) and close(s.lon, row.original_lon),
                f"Original coordinate mismatch: {row.station_key}")
        require(37 <= row.effective_lat <= 38 and 126 <= row.effective_lon <= 128,
                f"Invalid TAIMS coordinate: {row.station_key}")
        out.loc[idx, ["effective_lat", "effective_lon"]] = [row.effective_lat, row.effective_lon]
        out.loc[idx, ["coordinate_policy", "reference_station_code", "reference_mapping_status"]] = [
            row.coordinate_policy, row.reference_station_code, row.mapping_status]
    pd.testing.assert_frame_equal(out[stations.columns], stations)
    changed = out.coordinate_policy.ne("ORIGINAL_UNCHANGED")
    require(set(out.loc[changed, "handled_record_id"]) == set(decisions.station_key), "Correction coverage mismatch")
    for raw, effective in (("lat", "effective_lat"), ("lon", "effective_lon")):
        pd.testing.assert_series_equal(out.loc[~changed, raw], out.loc[~changed, effective], check_names=False)
    return out


def run(stations, reference, prior, reviewed, out, approve_seven=False):
    require(approve_seven, "Confirm all seven project-level decisions with --approve-seven")
    if out.exists():
        raise FileExistsError("Choose a new run directory")
    paths = dict(stations=stations, reference=reference,
                 prior_report=prior/"subway_coordinate_policy_validation_report.json",
                 prior_corrections=prior/"subway_station_coordinate_corrections.csv",
                 review_report=reviewed/"subway_seven_coordinate_validation_report.json",
                 seven_review=reviewed/"subway_seven_coordinate_review.csv",
                 bus_evidence=reviewed/"subway_seven_bus_location_evidence.csv")
    hashes = {k: sha(v) for k, v in paths.items()}
    require(hashes["reference"] == REFERENCE_SHA, "Reference version mismatch")
    p, q = load_report(paths["prior_report"]), load_report(paths["review_report"])
    require(p["status"] == "STAGING_VALIDATED" and p["policy"] == POLICY and
            p["coordinate_corrections_applied"] == 34, "Invalid prior Line 6 report")
    require(q["status"] == "REVIEW_PENDING" and q["reviewed_stations"] == 7 and
            q["corrections_applied"] == 0, "Invalid seven-record report")
    for report in (p, q):
        for k in ("stations", "reference"):
            require(report["input_sha256"][k] == hashes[k], f"Report input mismatch: {k}")
    for report, k in ((p, "prior_corrections"), (q, "seven_review"), (q, "bus_evidence")):
        require(report["output_sha256"][paths[k].name] == hashes[k], f"Report output mismatch: {k}")

    s = pd.read_parquet(stations)
    require(len(s) == 445 and s.handled_record_id.notna().all() and s.handled_record_id.is_unique,
            "Expected 445 unique station records")
    master = s.set_index("handled_record_id")
    ref = read_csv(reference)
    ref["normalized_line"] = ref["호선명칭"].map(lambda v: ALIASES.get(v, v))
    old, seven, bus = (read_csv(paths[k]) for k in ("prior_corrections", "seven_review", "bus_evidence"))
    require(len(old) == 34 and set(old.station_code) == CODES and old.line_name.eq("6호선").all()
            and old.coordinate_policy.eq(POLICY).all(), "Unexpected prior correction coverage")
    require(len(seven) == 7 and set(zip(seven.line_name, seven.station_code, seven.station_name)) == set(TARGETS),
            "Seven target coverage mismatch")
    require(len(set(old.station_key) | set(seven.station_key)) == 41, "Overlapping or duplicate correction keys")
    require(seven.correction_applied.str.lower().eq("false").all(), "Unexpected prior seven correction")

    decisions = []
    for prior_line6, table in ((True, old), (False, seven)):
        for r in table.to_dict("records"):
            m = master.loc[r["station_key"]]
            key = (r["line_name"], r["station_code"], r["station_name"])
            require((m.line_name, m.station_code, m.station_name) == key, f"Source identity mismatch: {key}")
            require(close(m.lat, r["original_lat"]) and close(m.lon, r["original_lon"]), f"Source coordinate mismatch: {key}")
            nm = station_name(m.station_name)
            if prior_line6:
                require(m.operator == "서울교통공사", "Unexpected Line 6 operator")
                target_code, reason = key[1], "VERIFIED_LINE6_SHIFT"
                lat, lon = float(r["effective_lat"]), float(r["effective_lon"])
                support = None
            else:
                target_code, reason = TARGETS[key]
                require(r["reference_station_code"] == target_code and r["road_address"] == m.road_address,
                        f"Reviewed identity mismatch: {key}")
                lat, lon = float(r["proposed_lat"]), float(r["proposed_lon"])
                b = bus[bus.station_key.eq(r["station_key"])]
                support = int(((b.reference_distance_m.astype(float) <= 300) &
                               (b.original_distance_m.astype(float)-b.reference_distance_m.astype(float) >= 300)).sum())
                require(support == int(r["named_bus_stop_support_count"]), f"Bus evidence mismatch: {key}")
                if reason != "IDENTITY_MATCH_NO_NAMED_BUS_SUPPORT":
                    require(support > 0, f"Missing supporting bus locality evidence: {key}")
            hit = ref[(ref.normalized_line == m.line_name) & ref["외구간_역_수"].eq(target_code) &
                      ref["역한글명칭"].map(station_name).eq(nm)]
            require(len(hit) == 1, f"Missing/ambiguous TAIMS identity: {key}")
            rr = hit.iloc[0]
            require(close(lat, rr["환승역Y좌표"]) and close(lon, rr["환승역X좌표"]),
                    f"TAIMS coordinate mismatch: {key}")
            mapping = "CODE_NAME_LINE_MATCH" if key[1] == target_code else "PROJECT_MATCH_NOT_OFFICIAL_CROSSWALK"
            decisions.append(dict(station_key=r["station_key"], operator=m.operator, line_name=m.line_name,
                                  station_code=m.station_code, station_name=m.station_name,
                                  reference_line_name=rr["호선명칭"], reference_station_code=target_code,
                                  mapping_status=mapping, decision_reason=reason,
                                  named_bus_stop_support_count=support, road_address=m.road_address,
                                  original_lat=m.lat, original_lon=m.lon, effective_lat=lat, effective_lon=lon,
                                  difference_m=meters(m.lat, m.lon, lat, lon), source_url=REFERENCE_URL,
                                  coordinate_policy=POLICY if prior_line6 else SEVEN_POLICY,
                                  correction_applied=True))
    decisions = pd.DataFrame(decisions)
    final = apply_decisions(s, decisions)
    # Paired nulls are unchanged, even when original location is invalid.
    changed = ~((final.effective_lat.eq(s.lat) | (final.effective_lat.isna() & s.lat.isna())) &
                (final.effective_lon.eq(s.lon) | (final.effective_lon.isna() & s.lon.isna())))
    require(int(changed.sum()) == 41, "Expected exactly 41 changed coordinate pairs")
    crosswalk = decisions[["station_key", "operator", "line_name", "station_code", "station_name",
                           "reference_line_name", "reference_station_code", "mapping_status", "source_url"]]
    require(len(crosswalk[crosswalk.mapping_status.eq("PROJECT_MATCH_NOT_OFFICIAL_CROSSWALK")]) == 2,
            "Expected two project-only cross-system code matches")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".subway_final_") as tmp:
        folder = Path(tmp)
        final.to_parquet(folder/"subway_station_master_final.parquet", index=False)
        pd.testing.assert_frame_equal(pd.read_parquet(folder/"subway_station_master_final.parquet"), final)
        decisions.to_csv(folder/"subway_coordinate_decision.csv", index=False, encoding="utf-8-sig")
        crosswalk.to_csv(folder/"subway_station_code_crosswalk.csv", index=False, encoding="utf-8-sig")
        require(all(sha(v) == hashes[k] for k, v in paths.items()), "Input changed during processing")
        report = dict(status="STEP1_VALIDATED", service_approval="PENDING_STEP2",
                      station_records=len(s), prior_line6_corrections=34, additional_corrections=7,
                      coordinate_corrections_total=41, unchanged_station_records=404,
                      project_only_cross_system_matches=2, original_columns_preserved=True,
                      identifier_keys_preserved=True, spatial_and_transfer_updated=False,
                      input_sha256=hashes, output_sha256={f.name: sha(f) for f in folder.iterdir()},
                      limitations=["The five direct code/name/line matches use project representative points, not surveyed entrances.",
                                   "Yongdap has no named bus locality support in the reviewed file.",
                                   "Gimpo Airport (AREX) and Hanseong Baekje have project-level code matches, not official equivalence.",
                                   "Other coordinate discrepancies, missing locations, spatial assignment and transfers are not resolved here."])
        (folder/"subway_coordinate_final_validation_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        folder.rename(out)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("stations", "reference", "prior", "reviewed", "out"):
        p.add_argument("--"+k, required=True, type=Path)
    p.add_argument("--approve-seven", action="store_true")
    print(json.dumps(run(**vars(p.parse_args())), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
