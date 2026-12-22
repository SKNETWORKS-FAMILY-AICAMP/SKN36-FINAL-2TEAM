"""DH-039: snapshot-based assignment and observed record counts; staging only."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import tempfile

POLICY_VERSION = "DH039_STRICT_INTERIOR_V1"
PENDING = "PENDING"
UNIQUE = "UNIQUE_INTERIOR"
REASONS = {
    "NO_COVER": "NO_COVER_SCOPE_OR_BOUNDARY_REVIEW",
    "INVALID_COORDINATE": "COORDINATE_CORRECTION_REQUIRED",
    "BOUNDARY_ONLY": "BOUNDARY_LINE_REVIEW",
    "MULTIPLE_INTERIOR": "OVERLAP_REVIEW",
    "MULTIPLE_COVER_BOUNDARY": "MULTIPLE_COVER_REVIEW",
}
BUS = "seoul_bus_stop_master"
DOCK = "한강선착장"


def apply_policy(dataset, group, status, candidates):
    """Only a unique strict interior can receive a code."""
    if status == UNIQUE:
        if len(candidates) != 1:
            raise ValueError("Unique interior must have exactly one candidate")
        dock = dataset == BUS and group == DOCK
        return candidates[0], "ASSIGNED", not dock, (
            "NON_BUS_RIVER_DOCK" if dock else None
        )
    if status not in REASONS:
        raise ValueError(f"Unknown spatial status: {status}")
    if status in ("NO_COVER", "INVALID_COORDINATE") and candidates:
        raise ValueError("Unexpected candidates for uncovered/invalid point")
    return None, "UNASSIGNED", False, REASONS[status]


def reconcile(report, actual_hashes, release, datasets):
    if report.get("diagnostic_only") is not True:
        raise ValueError("Expected a diagnostic report")
    if report.get("input_sha256") != actual_hashes:
        raise ValueError("Input hash mismatch; run diagnosis again with these inputs")
    if report.get("boundary_release") != release:
        raise ValueError("Boundary release metadata mismatch")
    if report.get("datasets") != datasets:
        raise ValueError("Spatial counts differ from diagnostic results")


def run(boundary, bus, subway, amenity, diagnostic, out):
    import pyarrow as pa
    import pyarrow.parquet as pq
    from .diagnose import SPEC, classify, read_boundaries, sha

    out = Path(out)
    if out.exists():
        raise FileExistsError(f"Output already exists; choose a new run: {out}")
    paths = dict(zip(SPEC, map(Path, (bus, subway, amenity))))
    boundary, diagnostic = Path(boundary), Path(diagnostic)
    baseline = json.loads(diagnostic.read_text(encoding="utf-8-sig"))
    hashes = {"boundary": sha(boundary), **{k: sha(v) for k, v in paths.items()}}
    codes, shapes, tree, release = read_boundaries(boundary)
    if baseline.get("input_sha256") != hashes or baseline.get("boundary_release") != release:
        raise ValueError("Input versions do not match diagnostic report. Re-run diagnosis.")
    if baseline.get("diagnostic_only") is not True:
        raise ValueError("Expected diagnostic-only baseline")

    metadata = {b"dh039_assignment_policy": POLICY_VERSION.encode(),
                b"dh039_boundary_release": json.dumps(release, sort_keys=True).encode(),
                b"dh039_service_eligibility": b"PENDING"}
    schema = pa.schema([
        ("dataset", pa.string()), ("handled_record_id", pa.string()),
        ("source_group", pa.string()), ("name", pa.string()),
        ("lon", pa.float64()), ("lat", pa.float64()),
        ("admin_dong_id", pa.string()), ("spatial_status", pa.string()),
        ("assignment_status", pa.string()), ("candidate_admin_dong_ids", pa.list_(pa.string())),
        ("included_in_observed_count", pa.bool_()), ("review_reason", pa.string()),
    ], metadata=metadata)
    count_schema = pa.schema([
        ("admin_dong_id", pa.string()), ("dataset", pa.string()),
        ("source_group", pa.string()), ("assigned_record_count", pa.int64()),
        ("observed_count", pa.int64()),
    ], metadata=metadata)
    datasets = {}
    assigned = Counter()
    observed = Counter()
    all_groups = set()
    stats = Counter()
    exception_fields = ["dataset", "handled_record_id", "source_group", "name",
                        "lon", "lat", "spatial_status", "candidate_admin_dong_ids", "review_reason"]

    out.parent.mkdir(parents=True, exist_ok=True)
    # Publish a run directory only after reconciliation and file validation.
    with tempfile.TemporaryDirectory(prefix=".dh039_", dir=out.parent) as temp:
        work = Path(temp)
        assignment_path = work / "facility_admin_dong_assignment.parquet"
        exception_path = work / "facility_admin_dong_exceptions.csv"
        counts_path = work / "admin_dong_observed_record_counts.parquet"
        with pq.ParquetWriter(assignment_path, schema, compression="zstd") as writer, \
                exception_path.open("w", encoding="utf-8-sig", newline="") as fp:
            exceptions = csv.DictWriter(fp, fieldnames=exception_fields)
            exceptions.writeheader()
            for dataset, (group_col, name_col) in SPEC.items():
                source = pq.ParquetFile(paths[dataset])
                total, groups, seen = Counter(), defaultdict(Counter), set()
                for batch in source.iter_batches(batch_size=32768, columns=[
                    "handled_record_id", "lat", "lon", group_col, name_col
                ]):
                    records = []
                    for row in batch.to_pylist():
                        rid = row["handled_record_id"]
                        if not isinstance(rid, str) or not rid or rid in seen:
                            raise ValueError(f"Null or duplicate record key in {dataset}")
                        seen.add(rid)
                        group = row[group_col] or "NULL"
                        all_groups.add((dataset, group))
                        x, y = row["lon"], row["lat"]
                        status, candidates = classify(x, y, codes, shapes, tree)
                        code, decision, include, reason = apply_policy(dataset, group, status, candidates)
                        record = dict(dataset=dataset, handled_record_id=rid, source_group=group,
                                      name=row[name_col], lon=x, lat=y, admin_dong_id=code,
                                      spatial_status=status, assignment_status=decision,
                                      candidate_admin_dong_ids=candidates,
                                      included_in_observed_count=include, review_reason=reason)
                        records.append(record)
                        total[status] += 1
                        groups[group][status] += 1
                        stats[decision] += 1
                        if code is None:
                            exception = {k: record[k] for k in exception_fields}
                            exception["candidate_admin_dong_ids"] = ";".join(candidates)
                            exceptions.writerow(exception)
                        else:
                            key = (code, dataset, group)
                            assigned[key] += 1
                            if include:
                                observed[key] += 1
                    writer.write_table(pa.Table.from_pylist(records, schema=schema))
                if len(seen) != source.metadata.num_rows or sum(total.values()) != len(seen):
                    raise ValueError(f"Input row reconciliation failed: {dataset}")
                datasets[dataset] = {"total": dict(total), "groups": {k: dict(v) for k, v in groups.items()}}

        reconcile(baseline, hashes, release, datasets)
        counts = [
            dict(admin_dong_id=code, dataset=dataset, source_group=group,
                 assigned_record_count=assigned[(code, dataset, group)],
                 observed_count=observed[(code, dataset, group)])
            for code in sorted(codes) for dataset, group in sorted(all_groups)
        ]
        pq.write_table(pa.Table.from_pylist(counts, schema=count_schema), counts_path, compression="zstd")
        total_rows = stats["ASSIGNED"] + stats["UNASSIGNED"]
        if pq.ParquetFile(assignment_path).metadata.num_rows != total_rows:
            raise ValueError("Assignment output row count mismatch")
        with exception_path.open(encoding="utf-8-sig", newline="") as fp:
            if sum(1 for _ in csv.DictReader(fp)) != stats["UNASSIGNED"]:
                raise ValueError("Exception output row count mismatch")
        if sum(assigned.values()) != stats["ASSIGNED"]:
            raise ValueError("Assigned record count mismatch")
        # Validate written data, including null-code rules and aggregate reconciliation.
        check_assigned, check_observed = Counter(), Counter()
        valid_codes = set(codes)
        for batch in pq.ParquetFile(assignment_path).iter_batches(columns=[
            "dataset", "source_group", "admin_dong_id", "spatial_status",
            "assignment_status", "candidate_admin_dong_ids",
            "included_in_observed_count", "review_reason"
        ]):
            for row in batch.to_pylist():
                expected = apply_policy(row["dataset"], row["source_group"],
                                        row["spatial_status"], row["candidate_admin_dong_ids"])
                actual = (row["admin_dong_id"], row["assignment_status"],
                          row["included_in_observed_count"], row["review_reason"])
                if actual != expected:
                    raise ValueError("Written assignment violates policy")
                code = row["admin_dong_id"]
                if code is not None:
                    if code not in valid_codes:
                        raise ValueError("Unknown administrative code")
                    key = (code, row["dataset"], row["source_group"])
                    check_assigned[key] += 1
                    if row["included_in_observed_count"]:
                        check_observed[key] += 1
        if check_assigned != assigned or check_observed != observed:
            raise ValueError("Written assignment aggregation mismatch")
        written_counts = pq.read_table(counts_path).to_pylist()
        if written_counts != counts or len(written_counts) != len(codes) * len(all_groups):
            raise ValueError("Written aggregate mismatch")

        # Ensure inputs were not modified during processing.
        if hashes != {"boundary": sha(boundary), **{k: sha(v) for k, v in paths.items()}}:
            raise ValueError("Input files changed during the run")
        result = {
            "status": "STAGING_VALIDATED", "service_eligibility": PENDING,
            "policy_version": POLICY_VERSION, "boundary_release": release,
            "input_sha256": hashes, "diagnostic_report_sha256": sha(diagnostic),
            "datasets": datasets, "total_records": total_rows,
            "assigned_records": stats["ASSIGNED"], "unassigned_records": stats["UNASSIGNED"],
            "observed_count_records": sum(observed.values()),
            "assigned_but_excluded_from_counts": stats["ASSIGNED"] - sum(observed.values()),
            "admin_dong_count": len(codes), "aggregate_rows": len(counts),
            "checks": {k: "PASS" for k in [
                "diagnostic_reconciliation", "input_integrity", "row_conservation",
                "unique_record_ids_per_dataset", "assignment_policy", "admin_code_coverage",
                "exception_count", "aggregate_reconciliation"]},
            "limitations": [
                "Counts are source records, not deduplicated physical facilities or stations.",
                "NO_COVER is not proof of being outside Seoul; review source address before labeling.",
                "River docks are assigned spatially but excluded from observed bus counts.",
                "A zero means no observed assigned record, not verified absence.",
                "Historical legal effective date and service approval remain unresolved.",
                "Duplicate review, category approval, source coverage and rights remain separate.",
            ],
            "output_sha256": {p.name: sha(p) for p in [assignment_path, exception_path, counts_path]},
        }
        (work / "spatial_assignment_validation_report.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if out.exists():
            raise FileExistsError(out)
        # Rename the result directory out of the unique temporary directory.
        work.rename(out)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("boundary", "bus", "subway", "amenity", "diagnostic", "out"):
        parser.add_argument("--" + arg, required=True, type=Path)
    result = run(**vars(parser.parse_args()))
    print(json.dumps({k: result[k] for k in (
        "status", "service_eligibility", "total_records", "assigned_records",
        "unassigned_records", "observed_count_records", "admin_dong_count"
    )}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
