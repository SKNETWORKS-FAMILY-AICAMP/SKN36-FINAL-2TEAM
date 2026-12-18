import csv
import json
from collections import Counter
from datetime import date
from pathlib import Path

from data.common.manifest import (
    sha256_file, verify_files, write_json_atomic, now_kst,
)


def read_records(path):
    path = Path(path)

    if path.suffix == ".parquet":
        import pyarrow.parquet as pq
        return pq.ParquetFile(path).read().to_pylist()

    with path.open(encoding="utf-8-sig", newline="") as f:
        if path.suffix == ".jsonl":
            return [json.loads(line) for line in f if line.strip()]

        if path.suffix == ".csv":
            reader = csv.reader(f)
            columns = next(reader, [])

            if not columns or len(columns) != len(set(columns)):
                raise ValueError("Invalid CSV columns")

            return [dict(zip(columns, row, strict=True)) for row in reader]

    raise ValueError(f"Unsupported format: {path.suffix}")


def parse_date(value):
    if type(value) is date:
        return value

    parsed = date.fromisoformat(value)

    if parsed.isoformat() != value:
        raise ValueError("Invalid ISO date")

    return parsed


def validate_rows(
    rows, *, required=(), not_null=(), types=None,
    primary_key=(), references=None, ranges=None,
    allowed=None, dates=(), periods=(), expected_count=None,
):
    types, references = types or {}, references or {}
    ranges, allowed = ranges or {}, allowed or {}

    errors, seen = Counter(), set()

    columns = (
        set(required) | set(not_null) | set(types)
        | set(primary_key) | set(ranges) | set(allowed)
        | set(dates)
        | {c for pair in periods for c in pair}
        | {c for keys in references for c in keys}
    )

    if not rows and expected_count != 0:
        errors["empty_dataset"] += 1

    if expected_count is not None and len(rows) != expected_count:
        errors["record_count"] += 1

    for row in rows:
        if not isinstance(row, dict):
            errors["invalid_record"] += 1
            continue

        for c in columns - row.keys():
            errors[f"missing:{c}"] += 1

        for c in not_null:
            if row.get(c) is None or row.get(c) == "":
                errors[f"null:{c}"] += 1

        for c, dtype in types.items():
            v = row.get(c)
            expected = dtype if isinstance(dtype, tuple) else (dtype,)

            if v is not None and type(v) not in expected:
                errors[f"type:{c}"] += 1

        if primary_key:
            key = tuple(row.get(c) for c in primary_key)

            try:
                if None in key or "" in key:
                    errors["null_primary_key"] += 1
                elif key in seen:
                    errors["duplicate_primary_key"] += 1
                else:
                    seen.add(key)
            except TypeError:
                errors["invalid_primary_key"] += 1

        for keys, valid_keys in references.items():
            key = tuple(row.get(c) for c in keys)

            if all(v is None for v in key):
                continue

            try:
                if None in key or key not in valid_keys:
                    errors[f"foreign_key:{','.join(keys)}"] += 1
            except TypeError:
                errors[f"foreign_key:{','.join(keys)}"] += 1

        for c, (low, high) in ranges.items():
            v = row.get(c)

            if v is not None:
                try:
                    if isinstance(v, bool) or not low <= v <= high:
                        errors[f"range:{c}"] += 1
                except (TypeError, ValueError, ArithmeticError):
                    errors[f"range:{c}"] += 1

        for c, values in allowed.items():
            v = row.get(c)

            try:
                if v is not None and v not in values:
                    errors[f"allowed:{c}"] += 1
            except TypeError:
                errors[f"allowed:{c}"] += 1

        for c in dates:
            if row.get(c) is not None:
                try:
                    parse_date(row[c])
                except (TypeError, ValueError):
                    errors[f"date:{c}"] += 1

        for start, end in periods:
            try:
                a = parse_date(row[start]) if row.get(start) is not None else None
                b = parse_date(row[end]) if row.get(end) is not None else None

                if a and b and a > b:
                    errors[f"period:{start}:{end}"] += 1
            except (TypeError, ValueError):
                errors[f"period:{start}:{end}"] += 1

    return {
        "status": "FAIL" if errors else "PASS",
        "records": len(rows),
        "errors": dict(errors),
    }


def check_counts(total, **groups):
    return (
        all(type(n) is int and n >= 0 for n in [total, *groups.values()])
        and total == sum(groups.values())
    )


def check_files(root, entries):
    root = Path(root).resolve()
    paths = [e["path"] for e in entries]

    if not paths or len(paths) != len(set(paths)):
        raise ValueError("Empty or duplicate files")

    for entry in entries:
        path = Path(entry["path"])
        target = root / path

        if path.is_absolute() or ".." in path.parts or target.resolve() != target:
            raise ValueError("Unsafe file path")

    return not verify_files(root, entries)


def check_reproducibility(previous, current):
    return bool(previous) and previous.keys() == current.keys() and all(
        sha256_file(previous[k]) == sha256_file(current[k])
        for k in previous
    )


def check_quality(report, hashes):
    if report.get("status") not in {"PASS", "WARNING"}:
        raise ValueError("Quality validation blocked")

    checks = ["file_integrity", "pytest_status", "reproducibility"]

    if any(Path(p).name == "lineage.parquet" for p in hashes):
        checks.append("lineage_integrity")

    for key in checks:
        if report.get(key) != "PASS":
            raise ValueError(f"Missing/failed check: {key}")

    if any(isinstance(v, str) and v in {"FAIL", "FAILED", "BLOCKED"}
           for v in report.values()):
        raise ValueError("Blocked dependency")


def write_report(path, dataset, run, results, *, checks=None, warnings=()):
    checks = {
        **dict.fromkeys(
            ("file_integrity", "pytest_status", "reproducibility"),
            "NOT_RUN",
        ),
        **(checks or {}),
    }

    if any(v not in {"PASS", "FAIL", "NOT_RUN", "BLOCKED"}
           for v in checks.values()):
        raise ValueError("Invalid check status")

    failed = any(r["status"] != "PASS" for r in results.values())
    failed |= any(v in {"FAIL", "BLOCKED"} for v in checks.values())

    warnings = list(warnings) + [
        f"{k}: NOT_RUN" for k, v in checks.items() if v == "NOT_RUN"
    ]

    report = {
        "dataset_id": dataset,
        "run_id": run,
        "created_at": now_kst(),
        "status": "FAIL" if failed else "WARNING" if warnings else "PASS",
        "results": results,
        "unresolved_warnings": warnings,
        "service_eligibility": "PENDING",
    }

    if checks.keys() & report.keys():
        raise ValueError("Reserved report key")

    report.update(checks)
    write_json_atomic(path, report)

    return report