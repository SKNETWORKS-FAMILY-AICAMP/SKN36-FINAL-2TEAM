"""Issue #98 STEP 2: synchronise the seven extra station coordinates, preserving prior repairs."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import tempfile

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from .apply_subway_coordinate_policy import (
    POLICY, make_lookup, patch_spatial, aggregate_counts, sha, review,
)
from .finalize_subway_coordinates import (
    SEVEN_POLICY, TARGETS, require, load_report, read_csv, close,
)
from .review_subway_transfers import READY

DATASET = "subway_station_master"
FIELDS = ("effective_lon", "effective_lat", "admin_dong_id", "spatial_status",
          "assignment_method", "resolution_status", "resolution_evidence",
          "candidate_admin_dong_ids")
PRIOR_REPAIR_STATUSES = {"CORRECTED_REVIEWED", "CORRECTED_SOURCE_FIELD_SHIFT",
                         "OUT_OF_SCOPE_CORRECTED"}


def coordinate_diff(left, right):
    """Compare coordinate pairs, treating paired nulls as equal."""
    ok = pd.Series(True, index=left.index)
    for col in ("effective_lat", "effective_lon"):
        a, b = left[col], right[col]
        ok &= a.eq(b) | (a.isna() & b.isna())
    return ~ok


def synchronize_master(step1, new_spatial, original, line6_keys, seven_keys):
    """Use assignment as the effective-coordinate source, without changing raw data."""
    final = step1.set_index("handled_record_id").copy()
    spa = new_spatial.set_index("handled_record_id").reindex(final.index)
    require(set(final.index) == set(new_spatial.handled_record_id), "Master/assignment key mismatch")
    prior_delta = coordinate_diff(final, spa)
    restored = spa.loc[prior_delta]
    require(not (set(restored.index) & (line6_keys | seven_keys)),
            "New TAIMS coordinates or earlier Line 6 data do not agree")
    require(len(restored) == 6 and restored.resolution_status.isin(PRIOR_REPAIR_STATUSES).all(),
            "Unexpected prior repairs; expected six verified DH039 coordinate repairs")
    require(final.loc[prior_delta, "coordinate_policy"].eq("ORIGINAL_UNCHANGED").all(),
            "Existing coordinate policy conflict")
    for c in ("effective_lat", "effective_lon"):
        final[c] = spa[c]
    final.loc[prior_delta, "coordinate_policy"] = "PRIOR_DH039_COORDINATE_REPAIR"
    final["admin_dong_id"] = spa.admin_dong_id
    final["spatial_assignment_status"] = spa.assignment_status
    final["spatial_resolution_status"] = spa.resolution_status
    final["spatial_resolution_evidence"] = spa.resolution_evidence
    final["included_in_observed_count"] = spa.included_in_observed_count
    result = final.reset_index()[list(step1.columns) + ["admin_dong_id", "spatial_assignment_status",
                    "spatial_resolution_status", "spatial_resolution_evidence", "included_in_observed_count"]]
    pd.testing.assert_frame_equal(result[original.columns], original)
    require(not coordinate_diff(final, spa).any(), "Effective coordinates disagree after sync")
    restored_audit = restored[["name", "lat", "lon", "effective_lat", "effective_lon",
                              "admin_dong_id", "assignment_status", "resolution_status",
                              "resolution_evidence"]].reset_index()
    return result, restored_audit


def write_spatial_copy(source_path, destination, updated, keys, expected_total):
    """Copy Parquet batches; only edit the seven selected rows. No full spatial join."""
    src = pq.ParquetFile(source_path)
    replacement = updated.set_index("handled_record_id")
    seen = set()
    total = 0
    with pq.ParquetWriter(destination, src.schema_arrow, compression="zstd") as writer:
        for batch in src.iter_batches(batch_size=20000):
            total += batch.num_rows
            ids = batch.column(batch.schema.get_field_index("handled_record_id")).to_pylist()
            datasets = batch.column(batch.schema.get_field_index("dataset")).to_pylist()
            targets = [i for i, (k, ds) in enumerate(zip(ids, datasets)) if ds == DATASET and k in keys]
            if not targets:
                writer.write_table(pa.Table.from_batches([batch], schema=src.schema_arrow))
                continue
            rows = batch.to_pylist()
            for i in targets:
                k = ids[i]
                require(k not in seen, f"Duplicated station assignment: {k}")
                seen.add(k)
                for c in FIELDS:
                    rows[i][c] = replacement.at[k, c]
            writer.write_table(pa.Table.from_pylist(rows, schema=src.schema_arrow))
    require(seen == keys and total == expected_total, "Spatial records did not reconcile")
    actual = pd.read_parquet(destination, filters=[("dataset", "=", DATASET)])
    pd.testing.assert_frame_equal(actual, updated.reset_index(drop=True), check_dtype=False)
    return total


def audit_delta(old, new):
    cols = ["declaration_key", "source_station_key", "source_station_name", "source_line_name",
            "target_line_raw", "target_station_key", "distance_m", "review_status"]
    require(set(old.declaration_key) == set(new.declaration_key), "Declaration IDs changed")
    both = old[cols].merge(new[cols], on="declaration_key", suffixes=("_before", "_after"), validate="1:1")
    changed = pd.Series(False, index=both.index)
    for col in ("target_station_key", "distance_m", "review_status"):
        a, b = both[col+"_before"], both[col+"_after"]
        if col == "distance_m":
            same = (a-b).abs().le(1e-6) | (a.isna() & b.isna())
        else:
            same = a.eq(b) | (a.isna() & b.isna())
        changed |= ~same
    return both.loc[changed].copy()


def run(stations, lines, declarations, boundary, prior, step1, out, lookup_factory=make_lookup):
    if out.exists():
        raise FileExistsError("Choose a fresh output directory")
    paths = dict(stations=stations, lines=lines, declarations=declarations, boundary=boundary,
                 prior_report=prior/"subway_coordinate_policy_validation_report.json",
                 assignment=prior/"facility_admin_dong_assignment.parquet",
                 counts=prior/"admin_dong_observed_record_counts.parquet",
                 prior_audit=prior/"subway_transfer_declaration_review.parquet",
                 prior_corrections=prior/"subway_station_coordinate_corrections.csv",
                 step1_report=step1/"subway_coordinate_final_validation_report.json",
                 master=step1/"subway_station_master_final.parquet",
                 decisions=step1/"subway_coordinate_decision.csv",
                 crosswalk=step1/"subway_station_code_crosswalk.csv")
    hashes = {k: sha(v) for k, v in paths.items()}
    p, f = load_report(paths["prior_report"]), load_report(paths["step1_report"])
    require(p["status"] == "STAGING_VALIDATED" and p["policy"] == POLICY
            and p["coordinate_corrections_applied"] == 34, "Invalid previous Line 6 output")
    require(f["status"] == "STEP1_VALIDATED" and f["coordinate_corrections_total"] == 41,
            "Invalid STEP 1 output")
    for k in ("stations", "lines", "declarations", "boundary"):
        require(p["input_sha256"][k] == hashes[k], f"Prior input mismatch: {k}")
    for k in ("stations", "prior_report", "prior_corrections"):
        require(f["input_sha256"][k] == hashes[k], f"STEP 1 input mismatch: {k}")
    for report, keys in ((p, ("assignment", "counts", "prior_audit", "prior_corrections")),
                         (f, ("master", "decisions", "crosswalk"))):
        for k in keys:
            require(report["output_sha256"][paths[k].name] == hashes[k], f"Output hash mismatch: {k}")

    s, l, d, master = (pd.read_parquet(paths[k]) for k in ("stations", "lines", "declarations", "master"))
    require(len(s) == len(master) == 445 and len(l) == 25 and len(d) == 257, "Unexpected input sizes")
    pd.testing.assert_frame_equal(master[s.columns], s)
    decisions = read_csv(paths["decisions"])
    seven = decisions[decisions.coordinate_policy.eq(SEVEN_POLICY)].copy()
    line6 = decisions[decisions.coordinate_policy.eq(POLICY)]
    keys, prev_keys = set(seven.station_key), set(line6.station_key)
    require(len(decisions) == 41 and decisions.station_key.is_unique and
            len(keys) == 7 and len(prev_keys) == 34 and keys.isdisjoint(prev_keys)
            and set(zip(seven.line_name, seven.station_code, seven.station_name)) == set(TARGETS),
            "Unexpected coordinate decisions")
    old = pd.read_parquet(paths["assignment"], filters=[("dataset", "=", DATASET)])
    require(len(old) == 445 and old.handled_record_id.is_unique, "Unexpected prior assignment")
    sp, st = old.set_index("handled_record_id"), master.set_index("handled_record_id")
    for c in ("lat", "lon"):
        pd.testing.assert_series_equal(sp[c].reindex(st.index), st[c], check_names=False)
    for key in prev_keys:
        require(sp.at[key,"resolution_status"] == "CORRECTED_POLICY_SEOUL_TAIMS"
                and all(close(sp.at[key,c], st.at[key,c]) for c in ("effective_lat","effective_lon")),
                f"Earlier Line 6 correction mismatch: {key}")
    for c in ("original_lat", "original_lon", "effective_lat", "effective_lon"):
        original = c.replace("original_", "")
        require(all(close(v, st.at[k,original]) for k,v in zip(seven.station_key, seven[c])),
                f"Seven coordinate decision mismatch: {c}")
        # Use the exact Parquet values rather than re-parsed CSV floats.
        seven[c] = seven.station_key.map(st[original])

    new, details = patch_spatial(old, seven, lookup_factory(pd.read_parquet(boundary)))
    mask = new.handled_record_id.isin(keys)
    new.loc[mask, "resolution_evidence"] = SEVEN_POLICY
    pd.testing.assert_frame_equal(new.loc[~mask], old.loc[~mask])
    pd.testing.assert_frame_equal(new[["handled_record_id","lat","lon"]], old[["handled_record_id","lat","lon"]])
    synced, restored = synchronize_master(master, new, s, prev_keys, keys)
    counts, delta = aggregate_counts(pd.read_parquet(paths["counts"]), old, new)
    require(int(counts.observed_count.sum()) == p["observed_count_records"], "Observed total changed")

    # Re-run only the small 257-declaration rail review to preserve reciprocal consistency.
    relation, audit, stats = review(s, l, d, new)
    prior_audit = pd.read_parquet(paths["prior_audit"])
    require(len(prior_audit) == p["after"]["declaration_records"], "Prior audit record count mismatch")
    changes = audit_delta(prior_audit, audit)
    require(not relation.routing_eligible.any(), "Unexpected routing activation")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".subway_sync_") as tmp:
        folder = Path(tmp)
        total = write_spatial_copy(paths["assignment"], folder/paths["assignment"].name,
                                   new, keys, p["total_records"])
        outputs = {
            "subway_station_master_synced.parquet": synced,
            paths["counts"].name: counts,
            "subway_transfer_relation_candidate.parquet": relation,
            "subway_transfer_declaration_review.parquet": audit,
        }
        for name, frame in outputs.items():
            frame.to_parquet(folder/name, index=False)
            pd.testing.assert_frame_equal(pd.read_parquet(folder/name), frame.reset_index(drop=True))
        for name, frame in {
            "subway_coordinate_spatial_sync.csv": details,
            "subway_prior_coordinate_repairs_preserved.csv": restored,
            "subway_admin_dong_count_delta.csv": delta,
            "subway_transfer_change_review.csv": changes,
            "subway_transfer_exception_review.csv": audit[audit.review_status.ne(READY)],
        }.items():
            frame.to_csv(folder/name, index=False, encoding="utf-8-sig")
        require(all(sha(v) == hashes[k] for k,v in paths.items()), "Input changed during processing")
        report = dict(status="STEP2_VALIDATED", service_approval="PENDING_STEP3",
                      station_records=445, previous_line6_corrections=34, additional_spatial_updates=7,
                      existing_DH039_repairs_restored_to_master=len(restored),
                      all_coordinate_overrides=47, original_coordinate_columns_preserved=True,
                      spatial_master_effective_coordinates_match=True,
                      reassigned_admin_dong=int(details.old_admin_dong_id.ne(details.new_admin_dong_id).sum()),
                      aggregate_groups_changed=len(delta), spatial_records=total,
                      observed_count_records=int(counts.observed_count.sum()),
                      transfer_declarations_changed=len(changes), before=p["after"], after=stats,
                      input_sha256=hashes, output_sha256={f.name: sha(f) for f in folder.iterdir()},
                      limitations=["Only seven points were spatially recalculated; other spatial rows were copied unchanged.",
                                   "Six prior DH039 repairs were copied to the synced master, including two out-of-scope stations.",
                                   "Strict interior required; ambiguous boundary points stop the run.",
                                   "All transfer declarations were reclassified for reciprocal consistency. No new routing edges enabled.",
                                   "STEP 3 must resolve or explicitly exclude remaining transfer exceptions."])
        (folder/"subway_coordinate_sync_validation_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        folder.rename(out)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("stations","lines","declarations","boundary","prior","step1","out"):
        p.add_argument("--"+k, required=True, type=Path)
    print(json.dumps(run(**vars(p.parse_args())), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
