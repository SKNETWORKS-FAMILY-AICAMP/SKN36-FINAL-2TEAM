"""Issue #98: classify existing transfer declarations; no invented transfer edges."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import unicodedata

import pandas as pd

POLICY = "RECIPROCAL_TRANSFER_CANDIDATE_V1"
MAX_DISTANCE_M = 500.0  # review threshold only, not a physical transfer standard
POSITIVE = {"O", "가능"}
NEGATIVE = {"불가능"}
ALIASES = {
    "공항철도": "공항철도선", "수인분당선": "분당선",
    "1호선(경원선)": "1호선", "1호선(경부선)": "1호선", "1호선(경인선)": "1호선",
    "2호선(지선)": "2호선", "신도림지선(2)": "2호선",
    "성수지선(2)": "2호선", "신정지선(2)": "2호선",
    "경의선/경의중앙선": "경의중앙선",
}
READY = "RECIPROCAL_CANDIDATE"


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def station_name(value):
    if pd.isna(value):
        return ""
    v = unicodedata.normalize("NFKC", str(value))
    return re.sub(r"역$", "", re.sub(r"\s+", "", v.split("(")[0]))


def line_name(value):
    if pd.isna(value):
        return ""
    v = unicodedata.normalize("NFKC", str(value)).strip()
    return ALIASES.get(v, v)


def distance(a, b):
    vals = (a.effective_lat, a.effective_lon, b.effective_lat, b.effective_lon)
    if any(pd.isna(v) or not math.isfinite(float(v)) for v in vals):
        return None
    p, q = map(math.radians, (float(vals[0]), float(vals[2])))
    if not (-90 <= vals[0] <= 90 and -90 <= vals[2] <= 90
            and -180 <= vals[1] <= 180 and -180 <= vals[3] <= 180):
        return None
    dp = q - p
    dl = math.radians(vals[3] - vals[1])
    h = math.sin(dp / 2)**2 + math.cos(p)*math.cos(q)*math.sin(dl / 2)**2
    return 6371000 * 2 * math.asin(math.sqrt(min(1, max(0, h))))


def unique_ids(frame, key):
    if frame[key].isna().any() or frame[key].astype(str).str.strip().eq("").any() or frame[key].duplicated().any():
        raise ValueError(f"Missing or duplicated key: {key}")


def review(stations, lines, declarations, spatial):
    for x in (stations, lines, declarations, spatial):
        unique_ids(x, "handled_record_id")
    if not stations.line_key.isin(lines.handled_record_id).all():
        raise ValueError("Station line_key missing from line master")
    line_lookup = lines.set_index("handled_record_id")
    for c in ("line_name", "operator", "source_version"):
        if not stations[c].reset_index(drop=True).equals(stations.line_key.map(line_lookup[c]).reset_index(drop=True)):
            raise ValueError(f"Station / line mismatch: {c}")
    if not stations.groupby("line_key").size().sort_index().equals(
        line_lookup.station_record_count.sort_index()
    ):
        raise ValueError("Line station count mismatch")
    if not declarations.station_key.isin(stations.handled_record_id).all():
        raise ValueError("Declaration station_key missing from station master")
    station_lookup = stations.set_index("handled_record_id")
    for c in ("source_record_id", "transfer_available_raw"):
        if not declarations[c].reset_index(drop=True).equals(
            declarations.station_key.map(station_lookup[c]).reset_index(drop=True)
        ):
            raise ValueError(f"Declaration / station mismatch: {c}")
    if set(spatial.handled_record_id) != set(stations.handled_record_id):
        raise ValueError("Spatial assignment station IDs do not match master")
    # Spatial overlay belongs to this exact station master; raw coordinates unchanged.
    spa = spatial.set_index("handled_record_id")
    for c in ("lat", "lon"):
        pd.testing.assert_series_equal(
            stations[c].reset_index(drop=True),
            stations.handled_record_id.map(spa[c]).reset_index(drop=True),
            check_names=False, check_dtype=False
        )
    if not spatial.assignment_status.isin(["ASSIGNED", "UNASSIGNED"]).all():
        raise ValueError("Unexpected assignment status")
    if "included_in_observed_count" in spatial.columns:
        if not spatial.included_in_observed_count.eq(spatial.assignment_status.eq("ASSIGNED")).all():
            raise ValueError("Unexpected subway spatial inclusion status")
    s = stations.merge(spatial[["handled_record_id", "assignment_status", "effective_lat", "effective_lon"]],
                       on="handled_record_id", validate="1:1")
    s["normalized_station"] = s.station_name.map(station_name)
    s["normalized_line"] = s.line_name.map(line_name)
    by = s.set_index("handled_record_id")
    d = declarations.copy()
    d["normalized_target"] = d.target_line_raw.map(line_name)
    if set(d.connection_status) != {"DECLARED_NOT_LINKED"}:
        raise ValueError("Expected original unlinked declarations")
    if d.duplicated(["station_key", "target_line_raw"]).any():
        raise ValueError("Duplicate raw declaration")
    rows = []
    for r in d.itertuples(index=False):
        x = by.loc[r.station_key]
        candidates = s[
            (s.normalized_station == x.normalized_station)
            & (s.normalized_line == r.normalized_target)
            & (s.handled_record_id != r.station_key)
            & (s.assignment_status == "ASSIGNED")
        ]
        target = None
        dist = None
        reverse = d.iloc[0:0]
        if r.transfer_available_raw in NEGATIVE:
            status = "TRANSFER_NEGATIVE"
        elif r.transfer_available_raw not in POSITIVE:
            status = "TRANSFER_FLAG_UNKNOWN"
        elif x.assignment_status != "ASSIGNED":
            status = "SOURCE_OUT_OF_SCOPE"
        elif not x.normalized_station or not r.normalized_target:
            status = "MISSING_NAME_OR_LINE"
        elif r.normalized_target == x.normalized_line:
            status = "SAME_LINE_OR_BRANCH"
        elif len(candidates) == 0:
            status = "TARGET_NOT_FOUND"
        elif len(candidates) > 1:
            status = "AMBIGUOUS_TARGET"
        else:
            target = candidates.iloc[0]
            dist = distance(x, target)
            reverse = d[(d.station_key == target.handled_record_id) &
                        (d.normalized_target == x.normalized_line)]
            reverse_source = s[(s.normalized_station == x.normalized_station) &
                               (s.normalized_line == x.normalized_line) &
                               (s.assignment_status == "ASSIGNED")]
            if reverse.transfer_available_raw.isin(NEGATIVE).any():
                status = "RECIPROCAL_FLAG_CONFLICT"
            elif dist is None:
                status = "COORDINATE_UNAVAILABLE"
            elif dist > MAX_DISTANCE_M:
                status = "COORDINATE_DISTANCE_REVIEW"
            elif len(reverse_source) != 1:
                status = "AMBIGUOUS_REVERSE_SOURCE"
            elif reverse.transfer_available_raw.isin(POSITIVE).any():
                status = READY
            else:
                status = "ONE_SIDED_DECLARATION"
        rows.append({
            "declaration_key": r.handled_record_id,
            "source_station_key": r.station_key,
            "source_station_name": x.station_name,
            "source_line_key": x.line_key,
            "source_line_name": x.line_name,
            "source_operator": x.operator,
            "target_line_raw": r.target_line_raw,
            "normalized_target_line": r.normalized_target,
            "transfer_available_raw": r.transfer_available_raw,
            "target_station_key": target.handled_record_id if target is not None else None,
            "target_station_name": target.station_name if target is not None else None,
            "target_line_key": target.line_key if target is not None else None,
            "target_operator": target.operator if target is not None else None,
            "candidate_count": len(candidates),
            "candidate_station_keys_json": json.dumps(sorted(candidates.handled_record_id.tolist())),
            "distance_m": dist,
            "reverse_declaration_keys_json": json.dumps(sorted(reverse.handled_record_id.tolist())),
            "review_status": status,
            "routing_eligible": False,
        })
    audit = pd.DataFrame(rows).sort_values("declaration_key").reset_index(drop=True)
    ready = audit[audit.review_status.eq(READY)].copy()
    pairs = set(zip(ready.source_station_key, ready.target_station_key))
    # No reverse direction is synthesized; both must have independently passed.
    symmetric = {(src, dst) for src, dst in pairs if (dst, src) in pairs and src != dst}
    bad = ready.apply(lambda r: (r.source_station_key, r.target_station_key) not in symmetric, axis=1)
    if bad.any():
        audit.loc[audit.declaration_key.isin(ready.loc[bad, "declaration_key"]), "review_status"] = "RECIPROCAL_CANDIDATE_ASYMMETRIC"
    ready = audit[audit.review_status.eq(READY)].reset_index(drop=True)
    # Keep one row per declaration in audit. Relation file uses unique directed station pairs.
    relation = ready.drop_duplicates(["source_station_key", "target_station_key"]).copy()
    relation["transfer_relation_key"] = [
        hashlib.sha256(f"{src}|{dst}".encode()).hexdigest()
        for src, dst in zip(relation.source_station_key, relation.target_station_key)
    ]
    assert len(audit) == len(declarations)
    assert set(audit.declaration_key) == set(declarations.handled_record_id)
    assert not relation.routing_eligible.any()
    assert set(zip(relation.source_station_key, relation.target_station_key)) == symmetric
    stats = {
        "station_records": len(stations), "line_records": len(lines),
        "declaration_records": len(declarations),
        "seoul_spatial_assigned_stations": int(s.assignment_status.eq("ASSIGNED").sum()),
        "classification_counts": {k: int(v) for k, v in audit.review_status.value_counts().items()},
        "reciprocal_candidate_declarations": len(ready),
        "directed_candidate_relations": len(relation),
        "undirected_candidate_pairs": len(symmetric)//2,
        "routing_eligible_relations": 0,
        "remaining_declarations": len(audit)-len(ready),
        "candidate_distance_limit_m": MAX_DISTANCE_M,
    }
    return relation, audit, stats


def run(stations, lines, declarations, spatial, out):
    if out.exists():
        raise FileExistsError(f"Choose a new output directory: {out}")
    paths = {"stations": stations, "lines": lines, "declarations": declarations, "spatial": spatial}
    hashes = {k: sha(v) for k, v in paths.items()}
    station_df, line_df, decl_df = (pd.read_parquet(paths[k]) for k in ("stations", "lines", "declarations"))
    spatial_df = pd.read_parquet(spatial, filters=[("dataset", "=", "subway_station_master")])
    relation, audit, stats = review(station_df, line_df, decl_df, spatial_df)
    if any(sha(p) != hashes[k] for k, p in paths.items()):
        raise ValueError("Inputs changed during run")
    out.mkdir(parents=True, exist_ok=False)
    rp = out / "subway_transfer_relation_candidate.parquet"
    ap = out / "subway_transfer_declaration_review.parquet"
    ep = out / "subway_transfer_exception_review.csv"
    relation.to_parquet(rp, index=False)
    audit.to_parquet(ap, index=False)
    audit[~audit.review_status.eq(READY)].to_csv(ep, index=False, encoding="utf-8-sig")
    pd.testing.assert_frame_equal(pd.read_parquet(rp), relation.reset_index(drop=True))
    pd.testing.assert_frame_equal(pd.read_parquet(ap), audit)
    report = {
        "status": "STAGING_VALIDATED", "service_approval": "PENDING",
        "policy": POLICY, **stats,
        "input_sha256": hashes,
        "output_sha256": {p.name: sha(p) for p in (rp, ap, ep)},
        "limitations": [
            "500m is a provisional screening threshold; not walk distance or an official standard.",
            "Reciprocal declarations are reference candidates, not confirmed physical transfers.",
            "No transfer graph, transfer travel time, coordinate correction or original master modification.",
            "Same-line/branch, negative flags and all unresolved declarations remain in the audit."
        ]
    }
    (out / "subway_transfer_validation_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("stations", "lines", "declarations", "spatial", "out"):
        p.add_argument("--"+k, required=True, type=Path)
    print(json.dumps(run(**vars(p.parse_args())), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
