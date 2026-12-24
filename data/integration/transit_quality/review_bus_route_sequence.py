"""Review observed bus route order without inventing missing stops or edges."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import pandas as pd

ADDED = [
    "observed_sequence", "previous_source_sequence",
    "missing_source_sequence_count_before", "sequence_gap_before",
    "adjacency_status", "sequence_edge_eligible",
]
GAP_COLUMNS = [
    "route_key", "route_id", "missing_source_sequence",
    "previous_source_sequence", "next_source_sequence",
    "previous_node_id", "next_node_id", "previous_stop_name",
    "next_stop_name", "review_status",
]


def sha(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def positive_integer(values: pd.Series) -> pd.Series:
    numbers = pd.to_numeric(values, errors="raise")
    if numbers.isna().any() or not ((numbers >= 1) & (numbers <= 2**31 - 1) & (numbers % 1 == 0)).all():
        raise ValueError("Source sequence must contain positive integers")
    return numbers.astype("int64")


def verify_source(routes: pd.DataFrame, raw: pd.DataFrame, raw_hash: str) -> None:
    if routes.empty or routes["source_version"].isna().any() or set(routes["source_version"]) != {"sha256:" + raw_hash}:
        raise ValueError("Raw file hash does not match handled source_version")
    def keys(frame, rid, seq, node):
        if frame[[rid, node]].isna().any().any():
            raise ValueError("Missing route or node ID")
        return Counter(zip(frame[rid].astype(str), positive_integer(frame[seq]), frame[node].astype(str)))
    if keys(routes, "route_id", "stop_sequence", "node_id") != keys(raw, "ROUTE_ID", "순번", "NODE_ID"):
        raise ValueError("Raw and handled route/sequence/node multiset differs")


def review(routes: pd.DataFrame):
    required = {"handled_record_id", "route_key", "route_id", "stop_sequence", "node_id", "stop_name"}
    if not required.issubset(routes.columns) or routes.empty:
        raise ValueError("Missing route columns or empty input")
    if set(ADDED) & set(routes.columns):
        raise ValueError("Input already contains sequence review fields")
    for name in ("handled_record_id", "route_key", "route_id", "node_id"):
        if routes[name].isna().any() or routes[name].astype(str).str.strip().eq("").any():
            raise ValueError(f"Missing identifier: {name}")
    if routes["handled_record_id"].duplicated().any():
        raise ValueError("Duplicate handled_record_id")
    if (routes.groupby("route_key")["route_id"].nunique() != 1).any() or (routes.groupby("route_id")["route_key"].nunique() != 1).any():
        raise ValueError("route_key and route_id are not one-to-one")
    original = routes.reset_index(drop=True)
    ordered = original.assign(_source_seq=positive_integer(original["stop_sequence"]))
    if ordered.duplicated(["route_key", "_source_seq"]).any():
        raise ValueError("Duplicate source sequence within route")
    ordered = ordered.sort_values(["route_key", "_source_seq"])
    g = ordered.groupby("route_key", sort=False)
    ordered["observed_sequence"] = g.cumcount() + 1
    previous = g["_source_seq"].shift().astype("Int64")
    ordered["previous_source_sequence"] = previous
    missing = (ordered["_source_seq"] - previous - 1).fillna(0).astype("int64")
    ordered["missing_source_sequence_count_before"] = missing
    ordered["sequence_gap_before"] = missing.gt(0)
    ordered["adjacency_status"] = "SOURCE_CONSECUTIVE"
    ordered.loc[previous.isna(), "adjacency_status"] = "FIRST_OBSERVED_NODE"
    ordered.loc[missing.gt(0), "adjacency_status"] = "SOURCE_GAP_UNVERIFIED"
    # Only sequence evidence; not a claim of physical or operational adjacency.
    ordered["sequence_edge_eligible"] = previous.notna() & missing.eq(0)

    gaps = []
    for _, group in ordered.groupby("route_key", sort=False):
        before = None
        for row in group[["route_key", "route_id", "_source_seq", "node_id", "stop_name"]].itertuples(index=False, name=None):
            if before is not None:
                for slot in range(int(before[2]) + 1, int(row[2])):
                    gaps.append([row[0], row[1], slot, int(before[2]), int(row[2]),
                                 before[3], row[3], before[4], row[4], "SOURCE_GAP_UNVERIFIED"])
            before = row
    audit = pd.DataFrame(gaps, columns=GAP_COLUMNS)
    first = ordered[ordered["observed_sequence"].eq(1)]
    leading = [
        {"route_key": str(key), "route_id": str(rid), "first_source_sequence": int(seq)}
        for key, rid, seq in first.loc[first["_source_seq"].gt(1), ["route_key", "route_id", "_source_seq"]].itertuples(index=False, name=None)
    ]
    out = ordered.sort_index().drop(columns="_source_seq")
    pd.testing.assert_frame_equal(out[original.columns], original)
    if len(audit) != int(missing.sum()):
        raise AssertionError("Gap audit count mismatch")
    stats = {
        "observed_records": len(out),
        "routes": int(out["route_key"].nunique()),
        "internal_gap_routes": int(audit["route_key"].nunique()),
        "internal_gap_intervals": int(out["sequence_gap_before"].sum()),
        "internal_missing_sequence_slots": len(audit),
        "non_one_start_routes": len(leading),
        "non_one_start_details": leading,
        "sequence_edge_eligible_records": int(out["sequence_edge_eligible"].sum()),
        "source_records_added": 0,
        "source_records_removed": 0,
        "source_sequence_preserved": True,
    }
    return out, audit, stats


def run(routes: Path, route_raw: Path, out: Path):
    if out.exists():
        raise FileExistsError(f"Use a new output directory: {out}")
    routes_hash, raw_hash = sha(routes), sha(route_raw)
    source = pd.read_parquet(routes)
    raw = pd.read_excel(route_raw, dtype={"ROUTE_ID": str, "NODE_ID": str})
    verify_source(source, raw, raw_hash)
    reviewed, audit, stats = review(source)
    if sha(routes) != routes_hash or sha(route_raw) != raw_hash:
        raise ValueError("Input changed during validation")
    out.mkdir(parents=True, exist_ok=False)
    relation = out / "bus_route_stop_sequence_reviewed.parquet"
    review_csv = out / "bus_route_sequence_gap_review.csv"
    reviewed.to_parquet(relation, index=False)
    audit.to_csv(review_csv, index=False, encoding="utf-8-sig")
    pd.testing.assert_frame_equal(pd.read_parquet(relation), reviewed)
    report = {
        "status": "STAGING_VALIDATED",
        "service_approval": "PENDING",
        "policy": "PRESERVE_SOURCE_SEQUENCE_V1",
        "raw_route_sequence_node_multiset_verified": True,
        "raw_records": len(raw),
        **stats,
        "input_sha256": {routes.name: routes_hash, route_raw.name: raw_hash},
        "output_sha256": {relation.name: sha(relation), review_csv.name: sha(review_csv)},
        "limitations": [
            "Internal missing sequence numbers do not establish missing physical stops.",
            "Non-one starts are separately reported; no preceding stop is inferred.",
            "Sequence eligibility is not proof of physical adjacency or service.",
            "Trailing omissions cannot be determined from this snapshot alone.",
        ],
    }
    (out / "bus_route_sequence_validation_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("routes", "route-raw", "out"):
        parser.add_argument("--" + flag, required=True, type=Path)
    print(json.dumps(run(**vars(parser.parse_args())), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
