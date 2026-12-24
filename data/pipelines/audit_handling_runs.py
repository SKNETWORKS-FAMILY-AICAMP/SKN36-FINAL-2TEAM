"""Audit existing handling snapshots without collecting, uploading or promoting data."""
import argparse
import re
from pathlib import Path

from data.common import approval, promotion
from data.common.manifest import new_run_id, now_kst, read_json, sha256_file, write_json_atomic
from data.common.metadata import get_schema
from data.common.validation import check_quality

DATA = promotion.DATA
# Explicitly selected snapshots, not an implicit latest-run selection.
RUNS = {
    "amenity_reference": "amenity_handle_02",
    "loan_products": "20261221T101333_df9e",
    "public_rental_notices": "20261221T111233_ddcb",
    "transit_reference": "transit_handle_v11_06",
    "youth_policy": "20261221T101221_ca7f",
}


class AuditBlocked(ValueError):
    pass


def require(ok, code):
    if not ok:
        raise AuditBlocked(code)


def verify_entries(root, entries, kind):
    require(isinstance(entries, list) and bool(entries), f"{kind}_EMPTY")
    names = set()
    for entry in entries:
        require(isinstance(entry, dict), f"{kind}_ENTRY_INVALID")
        name, sha, size = (entry.get(k) for k in ("path", "sha256", "bytes"))
        require(isinstance(name, str) and name and name not in names,
                f"{kind}_PATH_INVALID_OR_DUPLICATE")
        require(isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha),
                f"{kind}_SHA_INVALID")
        require(type(size) is int and size >= 0, f"{kind}_SIZE_INVALID")
        path = promotion.safe(root, name)
        require(path.is_file(), f"{kind}_MISSING: {name}")
        names.add(name)
    # Reuse the project's authoritative file/hash/size verifier.
    try:
        promotion.verify(root, entries)
    except (OSError, ValueError):
        raise AuditBlocked(f"{kind}_INTEGRITY_FAILED") from None


def audit_one(dataset, run, *, root=DATA):
    root = Path(root).resolve()
    promotion.token(dataset)
    promotion.token(run)
    manifest_path, report_path, eligibility_path = approval.paths(root, dataset, run)
    schema_path = promotion.safe(root, (report_path.parent / "schema.json").relative_to(root).as_posix())
    controls = (manifest_path, report_path, schema_path, eligibility_path)
    for path in controls:
        require(path.is_file(), f"CONTROL_MISSING: {path.relative_to(root).as_posix()}")
    before = [sha256_file(p) for p in controls]
    manifest, report, schema, eligibility = map(read_json, controls)
    require(all(isinstance(d, dict) for d in (manifest, report, schema, eligibility)),
            "CONTROL_INVALID")
    require(all(d.get("dataset_id") == dataset and d.get("run_id") == run
                for d in (manifest, report)), "SNAPSHOT_ID_MISMATCH")
    require(manifest.get("status") == "PENDING_APPROVAL", "MANIFEST_STATUS_INVALID")
    inputs, outputs = manifest.get("inputs"), manifest.get("outputs")
    verify_entries(root, inputs, "INPUT")
    require(isinstance(outputs, list) and bool(outputs), "OUTPUT_EMPTY")
    base = root / promotion.staging(dataset, run)
    for entry in outputs:
        require(isinstance(entry, dict) and isinstance(entry.get("path"), str), "OUTPUT_ENTRY_INVALID")
        require(promotion.safe(root, entry["path"]).is_relative_to(base), "OUTPUT_OUTSIDE_STAGING")
    verify_entries(root, outputs, "OUTPUT")
    hashes = {e["path"]: e["sha256"] for e in outputs}
    require(not (set(hashes) & {e["path"] for e in inputs}), "INPUT_OUTPUT_OVERLAP")

    # Recompute observed schemas, including JSONL and lineage, with the existing metadata module.
    observed = {
        promotion.safe(root, e["path"]).relative_to(base).as_posix():
        get_schema(promotion.safe(root, e["path"])) for e in outputs
    }
    require(schema.get("schema_kind") == "observed_output_schema"
            and schema.get("files") == observed, "SCHEMA_MISMATCH")
    require("lineage.parquet" in observed, "LINEAGE_MISSING")
    try:
        check_quality(report, hashes)
    except (ValueError, KeyError, TypeError):
        raise AuditBlocked("QUALITY_GATE_BLOCKED") from None
    results = report.get("results")
    require(isinstance(results, dict) and bool(results)
            and all(isinstance(x, dict) and x.get("status") == "PASS" for x in results.values()),
            "RECORDED_VALIDATION_FAILED")

    rows = eligibility.get("approvals")
    require(isinstance(rows, list) and all(isinstance(a, dict) for a in rows), "APPROVAL_DOCUMENT_INVALID")
    selected = [a for a in rows if approval.matches(a, dataset, run)]
    require(bool(selected), "APPROVAL_MISSING")
    features = {}
    covered = set()
    for a in selected:
        feature = a.get("service_feature_id")
        refs = a.get("output_sha256")
        status = a.get("eligibility_status")
        eligible = a.get("service_eligible")
        require(isinstance(feature, str) and feature and feature not in features,
                "APPROVAL_FEATURE_INVALID")
        require(isinstance(refs, dict) and refs and refs.items() <= hashes.items(),
                "APPROVAL_HASH_MISMATCH")
        require(a.get("validation_report_ref") == report_path.relative_to(root).as_posix(),
                "APPROVAL_REPORT_MISMATCH")
        require(status in approval.TRANSITIONS or status in {"REJECTED", "REVOKED"},
                "APPROVAL_STATUS_INVALID")
        require(type(eligible) is bool and eligible == (status == "APPROVED"),
                "APPROVAL_FLAG_MISMATCH")
        features[feature] = status
        covered.update(refs)
    require({name for name in hashes if Path(name).name != "lineage.parquet"} <= covered,
            "APPROVAL_COVERAGE_INCOMPLETE")

    ready = False
    if set(features.values()) == {"APPROVED"}:
        # Full promotion eligibility is decided only by the existing independent approval gate.
        promotion.validate(root, dataset, run)
        ready = True
    require(before == [sha256_file(p) for p in controls], "CONTROL_CHANGED_DURING_AUDIT")
    statuses = set(features.values())
    if ready:
        state = "VERIFIED_PROMOTION_READY"
    elif statuses <= {"PENDING", "IN_REVIEW"}:
        state = "VERIFIED_PENDING_APPROVAL"
    else:
        state = "VERIFIED_APPROVAL_RESTRICTED"
    return {
        "dataset_id": dataset, "run_id": run, "status": state,
        "quality": report["status"], "inputs": len(inputs), "outputs": len(outputs),
        "file_integrity": "PASS", "schema": "PASS", "recorded_quality_gate": "PASS",
        "approval_states": features, "warning_count": len(report.get("unresolved_warnings", [])),
        "promotion_ready": ready, "service_release_checked": False,
        "cloud_storage_checked": False,
        "control_sha256": {p.name: h for p, h in zip(controls, before)},
    }


def audit_many(runs, *, root=DATA):
    results = []
    for dataset, run in runs.items():
        try:
            row = audit_one(dataset, run, root=root)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            row = {
                "dataset_id": dataset, "run_id": run, "status": "BLOCKED",
                "reason": str(exc) if isinstance(exc, AuditBlocked) else type(exc).__name__,
                "promotion_ready": False, "service_release_checked": False,
                "cloud_storage_checked": False,
            }
        results.append(row)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", help="Audit one dataset; defaults to the five pinned snapshots")
    parser.add_argument("--run-id", help="Explicit run ID for a selected dataset")
    args = parser.parse_args(argv)
    if args.run_id and not args.dataset:
        parser.error("--run-id requires --dataset")
    if args.dataset and not args.run_id and args.dataset not in RUNS:
        parser.error("Unregistered dataset requires --run-id")
    runs = ({args.dataset: args.run_id or RUNS[args.dataset]} if args.dataset else RUNS)
    results = audit_many(runs)
    for row in results:
        detail = row.get("reason") or f"quality={row['quality']} | outputs={row['outputs']}"
        print(f"{row['dataset_id']} | {row['status']} | {detail}")
    verified = sum(row["status"].startswith("VERIFIED_") for row in results)
    path = DATA / "storage" / ".runs" / "handling_audit" / new_run_id() / "integration_audit.json"
    path.parent.mkdir(parents=True, exist_ok=False)
    write_json_atomic(path, {
        "scope": "EXISTING_LOCAL_SNAPSHOTS_ONLY", "created_at": now_kst(),
        "verified": verified, "blocked": len(results) - verified, "results": results,
    })
    print(f"VERIFIED: {verified}/{len(results)} | BLOCKED: {len(results) - verified}")
    print(f"REPORT: {path}")
    return int(verified != len(results))


if __name__ == "__main__":
    raise SystemExit(main())
