"""Read-only raw snapshot observation and conservative DAG impact planning (#124).

No collection, publishing, Glue, DB, service approval or applied checkpoint.
Raw observations are NOT evidence that a processed candidate used those inputs.
Python 3.12+.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
from graphlib import TopologicalSorter, CycleError

DATA = Path(__file__).resolve().parents[1]
ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_]*")
SHA = re.compile(r"[0-9a-f]{64}")
EXCLUDED = ("security_lights", "street_lights", "gtfs", "cctv", "emergency_bells")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def graph(config):
    require(config.get("version") == 1 and isinstance(config.get("tasks"), dict)
            and bool(config["tasks"]), "INVALID_GRAPH")
    tasks = config["tasks"]
    sources = set()
    for task, deps in tasks.items():
        require(isinstance(task, str) and ID.fullmatch(task) and isinstance(deps, list)
                and bool(deps) and all(isinstance(d, str) for d in deps)
                and len(set(deps)) == len(deps), "INVALID_TASK")
        require(not any(x in task.casefold() for x in EXCLUDED), "EXCLUDED_TASK")
        for dep in deps:
            require(not any(x in dep.casefold() for x in EXCLUDED), "EXCLUDED_DEPENDENCY")
            if dep.startswith("raw:"):
                name = dep[4:]
                require(ID.fullmatch(name), "INVALID_SOURCE")
                sources.add(name)
            else:
                require(dep in tasks, "UNKNOWN_DEPENDENCY")
    # Sorting both nodes and parents makes the plan stable across runs.
    try:
        order = list(TopologicalSorter({task: sorted(d for d in tasks[task] if not d.startswith("raw:"))
                                        for task in sorted(tasks)}).static_order())
    except CycleError as exc:
        raise ValueError("CYCLIC_DEPENDENCY") from exc
    return sorted(sources), order


def fingerprint(files):
    """A whole raw snapshot, not its timestamp, manifest ID, or S3 ETag."""
    require(isinstance(files, list) and bool(files), "EMPTY_RAW_FILES")
    identities = []
    for item in files:
        require(isinstance(item, dict) and isinstance(item.get("key"), str)
                and isinstance(item.get("sha256"), str) and SHA.fullmatch(item["sha256"])
                and type(item.get("bytes")) is int and item["bytes"] > 0, "INVALID_RAW_REFERENCE")
        name = PurePosixPath(item["key"]).name
        require(name and name not in {".", ".."} and "\\" not in name, "INVALID_RAW_FILENAME")
        identities.append((name, item["sha256"], item["bytes"]))
    require(len({x[0] for x in identities}) == len(identities), "DUPLICATE_RAW_FILENAME")
    return digest(sorted(identities))


def capture_source(name, registry, storage, audit, cache):
    """Reuse the existing raw audit. Never fetch or copy raw data bodies."""
    source = registry.get(name)
    if not source:
        return {"status": "SOURCE_NOT_REGISTERED", "snapshots": {}}
    if source.get("storage_policy") != "allowed" or not source.get("approval_ref"):
        return {"status": "SOURCE_STORAGE_REVIEW_REQUIRED", "snapshots": {}}
    domain = source["domain"]
    result = audit.audit_dataset(storage, name, domain, cache)
    if result.get("status") != "VERIFIED":
        return {"status": "RAW_MISSING" if result.get("status") == "MISSING" else "RAW_AUDIT_FAILED",
                "snapshots": {}}
    snapshots = {}
    prefix = f"raw/{domain}/{name}"
    for run in result["runs"]:
        key = run["manifest_key"]
        require(run["status"] == "VERIFIED" and re.fullmatch(re.escape(prefix) + f"/runs/{audit.RUN_RE}/manifest.json", key), "RAW_RUN_INVALID")
        manifest = audit.read_manifest(storage, key)
        require(manifest.get("dataset_id") == name and manifest.get("run_id") == key.split("/")[-2]
                and manifest.get("status") == "RAW_STORED" and manifest.get("service_eligible") is False,
                "RAW_MANIFEST_MISMATCH")
        approval = manifest.get("storage_approval_ref") or manifest.get("storage_approval_refs", {}).get(name)
        require(approval == source["approval_ref"], "RAW_STORAGE_APPROVAL_CHANGED")
        for ref in manifest["files"]:
            audit.check_ref(storage, ref, prefix, manifest["run_id"], cache=cache)
        fp = fingerprint(manifest["files"])
        snapshots.setdefault(fp, []).append(key)
    require(bool(snapshots), "NO_VERIFIED_RAW_SNAPSHOT")
    return {"status": "OBSERVED", "snapshots": {k: sorted(set(v)) for k, v in sorted(snapshots.items())}}


def observe(config, registry, storage, audit, *, now):
    names, _ = graph(config)
    rows, cache = {}, set()
    for name in names:
        try:
            rows[name] = capture_source(name, registry, storage, audit, cache)
        except Exception as exc:
            rows[name] = {"status": "RAW_AUDIT_FAILED", "snapshots": {}, "reason": audit.safe_error(exc)}
        print(f"{name} | {rows[name]['status']} | snapshots={len(rows[name]['snapshots'])}", flush=True)
    return {"version": 1, "scope": "RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT", "created_at": now,
            "graph_sha256": digest(config), "sources": rows}


def validate_observation(config, obs):
    sources, _ = graph(config)
    require(obs.get("version") == 1 and obs.get("scope") == "RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT"
            and obs.get("graph_sha256") == digest(config) and isinstance(obs.get("sources"), dict)
            and set(obs["sources"]) == set(sources), "OBSERVATION_SCOPE_MISMATCH")
    for row in obs["sources"].values():
        require(isinstance(row, dict) and row.get("status") in {"OBSERVED", "SOURCE_NOT_REGISTERED",
                "SOURCE_STORAGE_REVIEW_REQUIRED", "RAW_MISSING", "RAW_AUDIT_FAILED"}
                and isinstance(row.get("snapshots"), dict), "INVALID_OBSERVATION")
        require(bool(row["snapshots"]) == (row["status"] == "OBSERVED"), "INVALID_OBSERVATION_STATUS")
        for fp, keys in row["snapshots"].items():
            require(SHA.fullmatch(fp) and isinstance(keys, list) and bool(keys)
                    and all(isinstance(k, str) for k in keys), "INVALID_OBSERVATION_SNAPSHOT")


def plan(config, baseline, current):
    names, order = graph(config)
    validate_observation(config, baseline)
    validate_observation(config, current)
    changed, blocked = {}, {}
    for name in names:
        before, after = baseline["sources"][name], current["sources"][name]
        if after["status"] != "OBSERVED":
            blocked[name] = after["status"]
            continue
        if before["status"] != "OBSERVED":
            blocked[name] = "NO_PRIOR_OBSERVATION"
            continue
        old, new = set(before["snapshots"]), set(after["snapshots"])
        if old - new:
            blocked[name] = "RAW_HISTORY_REMOVED_OR_CHANGED"
            continue
        if new - old:
            changed[name] = {fp: after["snapshots"][fp] for fp in sorted(new - old)}
    impacted = set()
    tasks = config["tasks"]
    for task in order:
        if any((d[4:] in changed if d.startswith("raw:") else d in impacted) for d in tasks[task]):
            impacted.add(task)
    affected = [task for task in order if task in impacted]
    # A plan is not executable until exact input snapshots, adapters, and approvals are bound.
    status = "CHANGES_OBSERVED_REVIEW_REQUIRED" if changed else "NO_OBSERVED_CHANGES_IN_MONITORED_SCOPE"
    if not changed and blocked:
        status = "NO_OBSERVED_CHANGES_WITH_UNMONITORED_SOURCES"
    return {"version": 1, "status": status, "baseline_sha256": digest(baseline),
            "current_sha256": digest(current), "changed_sources": changed, "blocked_sources": blocked,
            "affected_tasks": affected, "proposed_batch_count": int(bool(affected)),
            "execution_ready": False, "glue_invocations": 0, "rds_written": False,
            "s3_written": False, "service_eligible": False,
            "blockers": ["OBSERVATION_IS_NOT_APPLIED_CHECKPOINT", "EXACT_INPUT_BINDING_AND_EXECUTORS_REQUIRED"]}


def main(argv=None):
    from data.common.manifest import read_json, write_json_atomic, new_run_id, now_kst
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DATA)
    parser.add_argument("--baseline", type=Path, help="Previous immutable raw observation; omission only captures a baseline")
    parser.add_argument("--current", type=Path, help="Compare an already captured observation; no AWS connection")
    args = parser.parse_args(argv)
    if args.current and not args.baseline:
        parser.error("--current requires --baseline")
    root = args.data_root.resolve()
    config = read_json(root / "configs/update_dependencies.json")
    graph(config)
    baseline = read_json(args.baseline) if args.baseline else None
    if baseline is not None:
        validate_observation(config, baseline)
    if args.current:
        current = read_json(args.current)
    else:
        from dotenv import load_dotenv
        from data.pipelines import run_local_backfill as local, audit_raw_backfill as audit
        load_dotenv(root.parent / ".env", override=False)
        current = observe(config, local.registry(), local.storage_client(), audit, now=now_kst())
    validate_observation(config, current)
    folder = root / "storage/.runs/update_planning" / new_run_id()
    folder.mkdir(parents=True, exist_ok=False)
    path = write_json_atomic(folder / "raw_observation.json", current)
    print("OBSERVATION:", path)
    print("OBSERVED SOURCES:", sum(r["status"] == "OBSERVED" for r in current["sources"].values()))
    print("UNMONITORED SOURCES:", sum(r["status"] != "OBSERVED" for r in current["sources"].values()))
    if baseline is not None:
        result = plan(config, baseline, current)
        print("PLAN STATUS:", result["status"])
        print("CHANGED SOURCES:", list(result["changed_sources"]))
        print("AFFECTED TASKS:", result["affected_tasks"])
        print("PROPOSED BATCH COUNT:", result["proposed_batch_count"])
        print("PLAN:", write_json_atomic(folder / "batch_plan.json", result))
    else:
        print("OBSERVATION BASELINE ONLY: NO APPLIED CHECKPOINT")
    print("GLUE INVOCATIONS: 0")
    print("RDS WRITES: 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
