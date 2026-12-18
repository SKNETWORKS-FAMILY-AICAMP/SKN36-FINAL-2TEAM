import argparse
import hashlib
import json
import re
import shutil
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from data.common.manifest import (
    now_kst, read_json, sha256_file, write_json_atomic,
)

DATA = Path(__file__).resolve().parents[1]
PROCESSED = Path("storage/processed")
DOMAINS = set("amenities demographics finance housing legal living policy price region safety transport".split())
DEFAULTS = dict.fromkeys(("finance_legal", "legal_rag", "contract_risk"), "legal")
FINANCE_FEATURES = {"기준금리 조회", "법정 전월세전환율", "중개보수 계산", "시장 비교용 전월세 환산"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def token(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]+", value), "Invalid dataset/run ID")
    return value


def safe(root, relative):
    path = Path(relative)
    target = root / path
    require(not path.is_absolute() and ".." not in path.parts
            and "\\" not in str(relative) and ":" not in str(relative)
            and target.resolve() == target, "Unsafe path")
    return target


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def verify(root, entries):
    for e in entries:
        p = safe(root, e["path"])
        require(p.is_file() and sha256_file(p) == e["sha256"], f"File/hash mismatch: {e['path']}")
        require(p.stat().st_size == e.get("bytes", p.stat().st_size), "Size mismatch")


def staging(dataset, run):
    return PROCESSED / ".staging" / dataset / "runs" / run

def check_quality(report, hashes):
    require(report.get("status") in {"PASS", "WARNING"},
            "Quality validation blocked")

    checks = ["file_integrity", "pytest_status", "reproducibility"]

    if any(Path(p).name == "lineage.parquet" for p in hashes):
        checks.append("lineage_integrity")

    for key in checks:
        require(report.get(key) == "PASS", f"Missing/failed check: {key}")

    require(not any(
        isinstance(v, str) and v in {"FAIL", "FAILED", "BLOCKED"}
        for v in report.values()
    ), "Blocked dependency")

# 승인 및 품질 검증
def validate(root, dataset, run):
    folder = Path("validation") / token(dataset) / "handling"
    meta = folder / "runs" / token(run)
    paths = [safe(root, p.as_posix()) for p in (
        meta / "manifest.json", meta / "validation_report.json",
        folder / "service_eligibility.json")]
    before = list(map(sha256_file, paths))
    manifest, report, approvals = map(read_json, paths)

    require(all(d.get("dataset_id") == dataset and d.get("run_id") == run
                for d in (manifest, report)), "Dataset/run mismatch")

    outputs = manifest["outputs"]
    hashes = {e["path"]: e["sha256"] for e in outputs}

    require(hashes and len(hashes) == len(outputs), "Empty or duplicate outputs")
    require(all(safe(root, p).is_relative_to(root / staging(dataset, run))
                for p in hashes), "Outside staging run")

    version = digest(hashes)
    selected = [a for a in approvals["approvals"] if a.get("dataset_id") == dataset and (
        a.get("run_id") == run or a.get("data_version") == version
        or hashes.keys() & a.get("output_sha256", {}).keys())]

    require(selected, "No approval for this snapshot")
    features = {}

    for a in selected:
        feature, approved = a["service_feature_id"], a["output_sha256"]

        for key, value in zip(
            ("manifest_sha256", "validation_report_sha256"), before[:2]
        ):
            require(key not in a or a[key] == value,
                    f"Approval evidence changed: {key}")
            
        require(feature and feature not in features, "Duplicate/missing feature")
        require(a.get("eligibility_status") == "APPROVED"
                and a.get("service_eligible") is True, f"Approval blocked: {feature}")
        require(a.get("run_id") == run or (
            not a.get("run_id") and a.get("data_version") == version), "Approval snapshot mismatch")
        require(a.get("reviewed_by") and a.get("approved_by")
                and a["reviewed_by"] != a["approved_by"]
                and a.get("approved_at")
                and datetime.fromisoformat(a["approved_at"]).utcoffset() is not None,
                "Independent approval missing")
        require(a.get("excluded_record_ids") in ({}, [])
                and a.get("usage_constraints") in ({}, []), "Full promotion required")
        require(approved and approved.items() <= hashes.items(), "Approval hash mismatch")
        require(not a.get("validation_report_ref")
                or safe(root, a["validation_report_ref"]) == paths[1], "Approval report mismatch")

        if report.get("status") == "WARNING":
            require(a.get("eligibility_reason")
                    and isinstance(a.get("unresolved_warnings"), list)
                    and a["unresolved_warnings"] == report.get("unresolved_warnings"),
                    "WARNING review evidence missing")

        features[feature] = approved

    required = {p for p in hashes if Path(p).name != "lineage.parquet"}

    require(required and required <= set().union(*features.values()), "Some data files are not approved")
    require(dataset != "finance_legal" or FINANCE_FEATURES <= features.keys(), "Missing finance approval")
    check_quality(report, hashes)

    verify(root, outputs)
    require(before == list(map(sha256_file, paths)), "Control files changed")

    return outputs, features, [
        *before[:2], digest(sorted(selected, key=lambda a: a["service_feature_id"]))
    ]


# 도메인별 저장 경로
def release_entries(dataset, run, domain, outputs):
    default = DEFAULTS.get(dataset)
    require(not default or domain in (None, default), "Cannot override registered domain")

    domain = domain or default
    require(domain in DOMAINS, "Specify a valid domain")
    entries = []

    for e in outputs:
        rel = Path(e["path"]).relative_to(staging(dataset, run))
        dest = PROCESSED / (
            "finance" if dataset == "finance_legal"
            and rel.name == "base_rate_history.parquet" else domain
        )

        if rel.name == "lineage.parquet":
            dest /= "_lineage"

        entries.append({
            **e, "source_path": e["path"],
            "path": (dest / dataset / "runs" / run / rel).as_posix(),
        })

    require(len({e["path"] for e in entries}) == len(entries), "Duplicate destination")
    return entries


@contextmanager
def lock(folder):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ".promotion.lock"

    try:
        path.mkdir()
    except FileExistsError as exc:
        raise ValueError("Promotion locked") from exc

    try:
        yield
    finally:
        path.rmdir()


def copy_verified(root, item):
    dest = safe(root, item["path"])

    if dest.exists():
        return verify(root, [item])

    dest.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as f:
        temp = Path(f.name)

    try:
        shutil.copyfile(safe(root, item["source_path"]), temp)
        require(sha256_file(temp) == item["sha256"], "Copied hash mismatch")
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)


# 데이터 승격 및 롤백
def promote(dataset, run, domain=None, *, root=DATA, check=False, rollback=False):
    root = Path(root).resolve()
    folder = safe(root, (PROCESSED / "_releases" / token(dataset)).as_posix())
    path = safe(root, (folder.relative_to(root) / "runs" / token(run) / "manifest.json").as_posix())

    if check:
        release_entries(dataset, run, domain, validate(root, dataset, run)[0])
        return

    with lock(folder):
        state = validate(root, dataset, run)
        entries = release_entries(dataset, run, domain, state[0])
        release = dict(dataset_id=dataset, run_id=run, outputs=entries)

        require(not rollback or path.is_file(), "Rollback release not found")

        if path.exists():
            require(read_json(path) == release, "Immutable release mismatch")
        else:
            for e in entries:
                copy_verified(root, e)
            verify(root, entries)
            write_json_atomic(path, release)

        require(state == validate(root, dataset, run), "Approval changed before activation")
        verify(root, entries)

        # 모든 검증 완료 후 활성 버전만 교체
        write_json_atomic(folder / "current.json", dict(
            dataset_id=dataset, run_id=run,
            manifest=path.relative_to(root).as_posix(),
            manifest_sha256=sha256_file(path),
            fingerprints=state[2], activated_at=now_kst(),
        ))

        return path


# 승인된 활성 데이터 조회
def resolve_current(dataset, feature_id, *, root=DATA):
    root = Path(root).resolve()
    folder = PROCESSED / "_releases" / token(dataset)
    pointer = read_json(safe(root, (folder / "current.json").as_posix()))
    run = token(pointer["run_id"])
    path = safe(root, pointer["manifest"])

    require(pointer["dataset_id"] == dataset
            and path == root / folder / "runs" / run / "manifest.json"
            and sha256_file(path) == pointer["manifest_sha256"], "Release pointer mismatch")

    release = read_json(path)
    outputs, features, fingerprints = validate(root, dataset, run)

    require(feature_id in features, "Feature is not approved")
    require(release["dataset_id"] == dataset and release["run_id"] == run
            and fingerprints == pointer["fingerprints"], "Release identity/control mismatch")
    require({e["source_path"]: e["sha256"] for e in release["outputs"]}
            == {e["path"]: e["sha256"] for e in outputs}, "Release source mismatch")

    verify(root, release["outputs"])

    return {**release, "outputs": [
        e for e in release["outputs"] if e["source_path"] in features[feature_id]
    ]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset")
    parser.add_argument("run_id")
    parser.add_argument("--domain", choices=sorted(DOMAINS))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--rollback", action="store_true")
    args = parser.parse_args()

    try:
        promote(args.dataset, args.run_id, args.domain,
                check=args.check, rollback=args.rollback)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"PROMOTION BLOCKED: {exc}\n")

    print("PROMOTION CHECK: PASS" if args.check else "PROMOTION: PASS")


if __name__ == "__main__":
    main()