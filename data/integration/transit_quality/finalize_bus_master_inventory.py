"""Finalize Seoul bus inventory from already validated staging snapshots.
Never overwrite input or count an unconfirmed supplemental stop.
Requires pandas, pyarrow, shapely>=2.0.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def require(condition, message):
    if not bool(condition):
        raise ValueError(message)


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def unique(df, key):
    require(df[key].notna().all() and df[key].is_unique,
            f"Missing or duplicated identifier: {key}")


def same_set(left, right, message):
    require(set(left) == set(right), message)


def same_values(left, right, key, columns):
    # Normalize only null/string representation for comparisons, not data.
    a = left.set_index(key)[columns].sort_index()
    b = right.set_index(key)[columns].sort_index()
    pd.testing.assert_frame_equal(a, b, check_dtype=False,
                                  check_index_type=False, check_exact=True)


def scope_from_boundary(candidates, boundary):
    from shapely import from_wkb, Point, STRtree, make_valid
    geoms = [make_valid(from_wkb(g)) for g in boundary.geometry]
    tree = STRtree(geoms)
    result = {}
    for row in candidates.itertuples(index=False):
        if not (pd.notna(row.national_lon) and pd.notna(row.national_lat)
                and -180 <= row.national_lon <= 180
                and -90 <= row.national_lat <= 90):
            result[row.route_node_key] = None
            continue
        indices = tree.query(Point(row.national_lon, row.national_lat),
                             predicate="covered_by")
        result[row.route_node_key] = sorted(
            set(boundary.iloc[indices].admin_dong_id.astype(str)))
    return result


def build(master, mapping, raw_routes, route_master, routes, assignment,
          corrections, official_only, national, boundary, scope_fn=scope_from_boundary):
    for frame, key in [(master, "handled_record_id"), (master, "node_id"),
                       (mapping, "route_node_key"), (raw_routes, "handled_record_id"),
                       (routes, "handled_record_id"), (route_master, "handled_record_id"),
                       (corrections, "official_stop_key"), (official_only, "handled_record_id"),
                       (national, "route_node_key"), (boundary, "admin_dong_id")]:
        unique(frame, key)
    same_set(raw_routes.handled_record_id, routes.handled_record_id,
             "Reviewed route rows differ from raw routes")
    same_values(raw_routes, routes, "handled_record_id",
                [c for c in raw_routes if c != "handled_record_id"])
    same_set(routes.route_node_key, mapping.route_node_key, "Route-node coverage mismatch")
    same_set(routes.route_key, route_master.handled_record_id, "Route FK mismatch")
    counts = routes.groupby("route_key").size()
    require(route_master.handled_record_id.map(counts).eq(route_master.stop_count).all(),
            "Route master stop counts mismatch")
    direct = mapping[mapping.identity_status.eq("OFFICIAL_NODE_MATCH")].copy()
    unmatched = mapping[mapping.identity_status.eq("NOT_IN_OFFICIAL_SNAPSHOT")].copy()
    require(len(direct) + len(unmatched) == len(mapping), "Unexpected mapping classification")
    unique(direct, "seoul_stop_key")
    require(unmatched.seoul_stop_key.isna().all(), "Unmatched route node has official key")
    require(direct.seoul_stop_key.isin(master.handled_record_id).all(), "Missing official FK")
    require(direct.seoul_stop_key.map(master.set_index("handled_record_id").node_id)
            .eq(direct.node_id).all(), "Official node ID mismatch")
    same_set(unmatched.route_node_key, national.route_node_key, "National review coverage mismatch")
    require(national.route_node_key.map(unmatched.set_index("route_node_key").node_id)
            .eq(national.node_id).all(), "National node ID mismatch")
    require(routes.route_node_key.map(mapping.set_index("route_node_key").node_id)
            .eq(routes.node_id).all(), "Route row node ID mismatch")
    same_set(direct.seoul_stop_key, master.loc[master.route_observed.eq(True),
             "handled_record_id"], "Official route_observed mismatch")
    same_set(official_only.handled_record_id,
             master.loc[master.route_observed.eq(False), "handled_record_id"],
             "Official-only review coverage mismatch")
    require(official_only.route_link_status.eq("NOT_OBSERVED_IN_SNAPSHOT").all(),
            "Official-only review contains newly linked stops; review policy first")

    assignment = assignment.loc[assignment.dataset.eq("seoul_bus_stop_master")].copy()
    unique(assignment, "handled_record_id")
    same_set(master.handled_record_id, assignment.handled_record_id, "Spatial coverage mismatch")
    a = assignment.set_index("handled_record_id")
    for row in corrections.itertuples(index=False):
        ar = a.loc[row.official_stop_key]
        require(np.isclose(ar.effective_lat, row.effective_lat, atol=1e-9, rtol=0,
                           equal_nan=True) and
                np.isclose(ar.effective_lon, row.effective_lon, atol=1e-9, rtol=0,
                           equal_nan=True), "Corrected coordinate mismatch")
        require((pd.isna(ar.admin_dong_id) and pd.isna(row.new_admin_dong_id)) or
                (pd.notna(ar.admin_dong_id) and pd.notna(row.new_admin_dong_id) and
                 str(ar.admin_dong_id) == str(row.new_admin_dong_id)),
                "Corrected admin dong mismatch")
    require(a.included_in_observed_count.isin([True, False]).all(), "Unknown spatial eligibility")
    eligible = a[a.included_in_observed_count.eq(True)]
    require(eligible.admin_dong_id.isin(boundary.admin_dong_id).all(),
            "Count-eligible stop has no valid admin dong")
    require(eligible.effective_lat.between(-90, 90).all() and
            eligible.effective_lon.between(-180, 180).all(), "Invalid effective coordinate")

    node_route_count = routes.groupby("route_node_key").route_key.nunique()
    direct_count = direct.set_index("seoul_stop_key").route_node_key.map(node_route_count)
    final = master.copy()
    key = final.handled_record_id
    for col in ["effective_lon", "effective_lat", "admin_dong_id",
                "assignment_status", "review_reason"]:
        final["final_" + col] = key.map(a[col])
    final["prior_spatial_observed"] = key.map(a.included_in_observed_count).astype(bool)
    final["observed_route_count"] = key.map(direct_count).fillna(0).astype(int)
    final["route_link_confirmed"] = final.observed_route_count.gt(0)
    final["included_in_service_count"] = final.prior_spatial_observed & final.route_link_confirmed
    final["count_disposition"] = np.select(
        [final.included_in_service_count, ~final.route_link_confirmed],
        ["COUNT_ROUTE_LINKED_SEOUL", "NO_ROUTE_LINK_IN_SNAPSHOT"],
        default="PRIOR_SPATIAL_OR_NONBUS_EXCLUSION")
    final["operational_status"] = np.where(final.route_link_confirmed,
                                            "ROUTE_OBSERVED_NOT_REALTIME", "NOT_OBSERVED")
    final["official_only_review_status"] = key.map(
        official_only.set_index("handled_record_id").route_link_status)
    pd.testing.assert_frame_equal(final[master.columns], master)

    # National links are candidate identifiers, never official foreign keys.
    candidates = national.loc[national.national_stop_id.notna() &
                               national.exclude_from_physical_stop_candidates.eq(False)].copy()
    unique(candidates, "national_stop_id")
    require(candidates.boarding_status.eq("UNKNOWN").all(),
            "New boarding evidence detected: review before changing count policy")
    scope = scope_fn(candidates, boundary)
    same_set(scope, candidates.route_node_key, "Supplemental geography coverage mismatch")
    candidates["candidate_admin_dong_ids"] = candidates.route_node_key.map(
        lambda k: json.dumps(scope[k], ensure_ascii=False))
    candidates["candidate_admin_dong_id"] = candidates.route_node_key.map(
        lambda k: scope[k][0] if scope[k] is not None and len(scope[k]) == 1 else None)
    candidates["supplemental_scope"] = candidates.route_node_key.map(
        lambda k: "COORDINATE_MISSING" if scope[k] is None else
        "OUTSIDE_SEOUL" if len(scope[k]) == 0 else
        "SEOUL_UNIQUE" if len(scope[k]) == 1 else "SEOUL_BOUNDARY_AMBIGUOUS")
    candidates["national_candidate_key"] = candidates.national_stop_id.map(
        lambda s: hashlib.sha256(("national_bus:" + str(s)).encode()).hexdigest())
    ars = master.dropna(subset=["ars_id"]).groupby("ars_id").handled_record_id.agg(list)
    candidates["same_ars_official_keys"] = candidates.route_ars_id.map(
        lambda x: json.dumps(ars.get(x, [])))
    candidates["included_in_service_count"] = False
    candidates["count_disposition"] = np.where(
        candidates.supplemental_scope.eq("SEOUL_UNIQUE"), "BOARDING_UNCONFIRMED",
        candidates.supplemental_scope)

    cross = mapping.copy()
    n = national.set_index("route_node_key")
    c = candidates.set_index("route_node_key")
    cross["official_master_key"] = cross.seoul_stop_key
    for col in ["national_stop_id", "alternate_national_stop_id",
                "effective_resolution_status", "boarding_status",
                "exclude_from_physical_stop_candidates"]:
        cross[col] = cross.route_node_key.map(n[col])
    cross["national_candidate_key"] = cross.route_node_key.map(c.national_candidate_key)
    cross["supplemental_scope"] = cross.route_node_key.map(c.supplemental_scope)
    cross["mapping_classification"] = cross.effective_resolution_status.where(
        cross.official_master_key.isna(), "OFFICIAL_NODE_MATCH")
    require(cross.mapping_classification.notna().all(), "Missing classification")
    f = final.set_index("handled_record_id")
    cross["included_in_service_count"] = cross.official_master_key.map(
        f.included_in_service_count).eq(True)
    cross["observed_route_count"] = cross.route_node_key.map(node_route_count)
    rr = routes.copy()
    lookup = cross.set_index("route_node_key")
    for col in ["official_master_key", "national_stop_id", "national_candidate_key",
                "mapping_classification", "included_in_service_count"]:
        rr[col] = rr.route_node_key.map(lookup[col])
    pd.testing.assert_frame_equal(rr[routes.columns], routes)
    require(rr.included_in_service_count.notna().all(), "Missing count flag")
    require(not cross.loc[cross.official_master_key.isna(), "included_in_service_count"].any(),
            "Unconfirmed national node counted")
    require(not final.loc[~final.route_link_confirmed, "included_in_service_count"].any(),
            "Unlinked official stop counted")
    require(final.included_in_service_count.sum() ==
            (final.prior_spatial_observed & final.route_link_confirmed).sum(),
            "Final stop count invariant")
    grouped = boundary[["admin_dong_id"]].copy()
    for col, flag in [("previous_stop_count", "prior_spatial_observed"),
                      ("bus_stop_count", "included_in_service_count")]:
        values = final.loc[final[flag]].groupby("final_admin_dong_id").size()
        grouped[col] = grouped.admin_dong_id.map(values).fillna(0).astype(int)
    grouped["count_delta"] = grouped.bus_stop_count - grouped.previous_stop_count
    require(grouped.bus_stop_count.sum() == final.included_in_service_count.sum(),
            "Admin dong totals do not reconcile")
    count_summary = final.groupby(["count_disposition", "prior_spatial_observed",
                                   "route_link_confirmed"], dropna=False).size(
                                   ).reset_index(name="stop_count")
    supplemental_summary = candidates.groupby(["supplemental_scope", "count_disposition"],
                                               dropna=False).size().reset_index(name="candidate_count")
    seoul_review = candidates.loc[~candidates.supplemental_scope.eq("OUTSIDE_SEOUL"),
        ["route_node_key", "node_id", "national_stop_id", "national_name", "national_lon",
         "national_lat", "candidate_admin_dong_ids", "boarding_status", "count_disposition"]]
    report = {
        "status": "STAGING_VALIDATED",
        "official_inventory": len(final),
        "route_linked_official": int(final.route_link_confirmed.sum()),
        "route_unlinked_official": int((~final.route_link_confirmed).sum()),
        "previous_spatial_count": int(final.prior_spatial_observed.sum()),
        "removed_from_count_for_no_route": int((final.prior_spatial_observed &
                                                ~final.route_link_confirmed).sum()),
        "final_service_bus_stop_count": int(final.included_in_service_count.sum()),
        "route_count": len(route_master), "route_stop_rows": len(rr),
        "route_node_count": len(cross), "national_review_rows": len(national),
        "national_linked_candidates": len(candidates),
        "national_scope_counts": candidates.supplemental_scope.value_counts().to_dict(),
        "national_candidates_counted": 0,
        "nonphysical_review_nodes": int(national.exclude_from_physical_stop_candidates.eq(True).sum()),
        "coordinate_policy_rows_preserved": len(corrections),
        "admin_dong_count": len(grouped),
        "seoul_supplemental_pending": json.loads(seoul_review.to_json(orient="records", force_ascii=False)),
        "policy": "Preserve official inventory; count previous spatial-eligible official stops only if route-linked in snapshot. Supplementals remain candidates pending boarding and identity confirmation.",
        "limitations": ["Route presence is snapshot-based, not live service confirmation.",
                        "No GTFS boarding verification, DB loading or graph construction.",
                        "No speculative merging by name, distance or ARS."],
    }
    outputs = {
        "bus_stop_master_final.parquet": final,
        "bus_route_master_final.parquet": route_master,
        "bus_route_stop_final.parquet": rr,
        "bus_stop_identifier_crosswalk.parquet": cross,
        "bus_stop_supplemental_candidates.parquet": candidates,
        "bus_admin_dong_count_summary.csv": grouped,
        "bus_stop_count_summary.csv": count_summary,
        "bus_supplemental_summary.csv": supplemental_summary,
        "bus_stop_supplemental_seoul_review.csv": seoul_review,
    }
    return outputs, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ["transit-run", "coordinate-run", "mapping-run", "sequence-run",
                   "official-only-run", "boundary", "out"]:
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    files = {
        "master": args.transit_run / "seoul_bus_stop_master.parquet",
        "mapping": args.transit_run / "seoul_bus_route_node_mapping.parquet",
        "routes": args.transit_run / "bus_route_stop.parquet",
        "route_master": args.transit_run / "bus_route_master.parquet",
        "reviewed": args.sequence_run / "bus_route_stop_sequence_reviewed.parquet",
        "assignment": args.coordinate_run / "facility_admin_dong_assignment.parquet",
        "corrections": args.coordinate_run / "bus_stop_coordinate_corrections.parquet",
        "official_only": args.official_only_run / "bus_official_only_review.parquet",
        "national": args.mapping_run / "bus_stop_national_resolution_final.parquet",
        "boundary": args.boundary,
    }
    manifests = [
        (args.coordinate_run / "bus_coordinate_policy_validation_report.json",
         {k: k for k in ["master", "mapping", "routes", "boundary"]}, ["assignment", "corrections"]),
        (args.mapping_run / "bus_stop_final_mapping_validation_report.json",
         {"routes": "routes"}, ["national"]),
        (args.sequence_run / "bus_route_sequence_validation_report.json",
         {"bus_route_stop.parquet": "routes"}, ["reviewed"]),
        (args.official_only_run / "bus_official_only_validation_report.json",
         {k: k for k in ["master", "mapping", "routes"]}, ["official_only"]),
    ]
    if args.out.exists():
        raise FileExistsError(f"Use a new output folder: {args.out}")
    hashes = {k: sha(p) for k, p in files.items()}
    manifest_hashes = {}
    for path, inputs, outputs in manifests:
        d = json.loads(path.read_text(encoding="utf-8-sig"))
        require(d.get("status") == "STAGING_VALIDATED", f"Unvalidated input: {path}")
        for name, key in inputs.items():
            require(d["input_sha256"][name] == hashes[key], f"Input hash mismatch: {files[key]}")
        for key in outputs:
            require(d["output_sha256"][files[key].name] == hashes[key],
                    f"Output hash mismatch: {files[key]}")
        manifest_hashes[path.name] = sha(path)
    frames = {k: pd.read_parquet(p) for k, p in files.items()}
    outputs, report = build(frames["master"], frames["mapping"], frames["routes"],
        frames["route_master"], frames["reviewed"], frames["assignment"],
        frames["corrections"], frames["official_only"], frames["national"], frames["boundary"])
    require(all(sha(p) == hashes[k] for k, p in files.items()), "Input changed during processing")
    args.out.mkdir(parents=True, exist_ok=False)
    for name, frame in outputs.items():
        path = args.out / name
        if path.suffix == ".parquet":
            frame.to_parquet(path, index=False)
        else:
            frame.to_csv(path, index=False, encoding="utf-8-sig")
    report["input_sha256"] = hashes
    report["prior_report_sha256"] = manifest_hashes
    report["output_sha256"] = {name: sha(args.out / name) for name in outputs}
    (args.out / "bus_inventory_final_validation_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"Saved: {args.out}")


if __name__ == "__main__":
    main()
