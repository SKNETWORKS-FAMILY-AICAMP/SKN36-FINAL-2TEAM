from pathlib import Path

from data.common.manifest import (
    now_kst, read_json, sha256_file, write_json_atomic,
)
from data.common.promotion import (
    DATA, PROCESSED, require, token, safe, digest,
    staging, verify, lock,
)
from data.common.validation import check_quality

TRANSITIONS = {
    "PENDING": {"IN_REVIEW"},
    "IN_REVIEW": {
        "APPROVED", "PARTIALLY_APPROVED", "CONDITIONAL", "REJECTED"
    },
    "APPROVED": {"REVOKED"},
    "PARTIALLY_APPROVED": {"REVOKED"},
    "CONDITIONAL": {"REVOKED"},
}


def paths(root, dataset, run):
    folder = Path("validation") / token(dataset) / "handling"
    meta = folder / "runs" / token(run)

    return [
        safe(root, p.as_posix()) for p in (
            meta / "manifest.json",
            meta / "validation_report.json",
            folder / "service_eligibility.json",
        )
    ]


def snapshot(root, dataset, run):
    manifest, report, _ = paths(root, dataset, run)
    fingerprints = {
        "manifest_sha256": sha256_file(manifest),
        "validation_report_sha256": sha256_file(report),
    }

    m, r = read_json(manifest), read_json(report)

    require(all(
        d["dataset_id"] == dataset and d["run_id"] == run
        for d in (m, r)
    ), "Dataset/run mismatch")

    outputs = m["outputs"]
    hashes = {e["path"]: e["sha256"] for e in outputs}

    require(hashes and len(hashes) == len(outputs),
            "Invalid outputs")
    require(all(
        safe(root, p).is_relative_to(root / staging(dataset, run))
        for p in hashes
    ), "Invalid staging path")

    verify(root, outputs)

    require(fingerprints == {
        "manifest_sha256": sha256_file(manifest),
        "validation_report_sha256": sha256_file(report),
    }, "Evidence changed")

    return hashes, r, fingerprints


def matches(row, dataset, run):
    prefix = staging(dataset, run).as_posix() + "/"

    return row.get("dataset_id") == dataset and (
        row.get("run_id") == run or (
            not row.get("run_id")
            and any(p.startswith(prefix)
                    for p in row.get("output_sha256", {}))
        )
    )


def load(path):
    return read_json(path) if path.exists() else {"approvals": []}


def event(row, status, actor, reason):
    row.setdefault("history", []).append({
        "from": row.get("eligibility_status"),
        "to": status,
        "actor": actor,
        "reason": reason,
        "changed_at": now_kst(),
    })

    row["eligibility_status"] = status
    row["service_eligible"] = status == "APPROVED"


def create_pending(dataset, run, features, *, actor, root=DATA):
    root = Path(root).resolve()
    _, _, path = paths(root, dataset, run)
    require(isinstance(actor, str) and actor.strip(), "Actor required")

    with lock(safe(root, (PROCESSED / "_releases" / dataset).as_posix())):
        hashes, report, _ = snapshot(root, dataset, run)
        doc = load(path)

        require(not any(matches(a, dataset, run)
                        for a in doc["approvals"]),
                "Approval already exists")
        require(features, "Features required")

        available = {
            Path(p).relative_to(staging(dataset, run)).as_posix(): p
            for p in hashes
        }

        for feature, names in features.items():
            require(feature.strip() and isinstance(names, list)
                    and names and set(names) <= available.keys(),
                    "Invalid feature files")

            row = {
                "approval_id": digest([dataset, run, feature]),
                "dataset_id": dataset,
                "run_id": run,
                "service_feature_id": feature,
                "output_sha256": {
                    available[n]: hashes[available[n]] for n in names
                },
                "validation_report_ref": paths(
                    root, dataset, run
                )[1].relative_to(root).as_posix(),
                "reviewed_by": None,
                "approved_by": None,
                "approved_at": None,
                "excluded_record_ids": {},
                "usage_constraints": ["운영 활용 금지"],
                "unresolved_warnings": report.get("unresolved_warnings", []),
            }

            event(row, "PENDING", actor.strip(), "승인 기록 생성")
            doc["approvals"].append(row)

        write_json_atomic(path, doc)


def transition(
    dataset, run, feature, status, *, actor, reason,
    exclusions=None, constraints=None, acknowledged=None, root=DATA,
):
    root = Path(root).resolve()
    _, _, path = paths(root, dataset, run)
    actor, reason = actor.strip(), reason.strip()

    require(actor and reason, "Actor/reason required")

    with lock(safe(root, (PROCESSED / "_releases" / dataset).as_posix())):
        doc = load(path)
        rows = [a for a in doc["approvals"]
                if matches(a, dataset, run)
                and a["service_feature_id"] == feature]

        require(len(rows) == 1, "Approval missing or duplicate")
        row = rows[0]

        require(status in TRANSITIONS.get(row["eligibility_status"], set()),
                "Invalid status transition")

        if status == "IN_REVIEW":
            hashes, _, evidence = snapshot(root, dataset, run)

            require(row["output_sha256"]
                    and row["output_sha256"].items() <= hashes.items(),
                    "Approval hash mismatch")

            row.update(evidence, reviewed_by=actor)

        elif status in {"APPROVED", "PARTIALLY_APPROVED", "CONDITIONAL"}:
            hashes, report, evidence = snapshot(root, dataset, run)

            require(row["reviewed_by"].casefold() != actor.casefold(),
                    "Reviewer cannot approve")
            require(all(row.get(k) == v for k, v in evidence.items()),
                    "Review evidence changed")
            require(row["output_sha256"].items() <= hashes.items(),
                    "Approval hash mismatch")

            check_quality(report, hashes)

            warnings = report.get("unresolved_warnings", [])
            require(not warnings or acknowledged == warnings,
                    "Warnings must be acknowledged")

            excluded = exclusions if exclusions is not None else {}
            limits = constraints if constraints is not None else []

            require(isinstance(excluded, dict)
                    and isinstance(limits, list), "Invalid restrictions")
            require(status != "APPROVED" or not (excluded or limits),
                    "Full approval cannot have restrictions")
            require(status != "PARTIALLY_APPROVED" or excluded,
                    "Exclusions required")
            require(status != "CONDITIONAL" or limits,
                    "Constraints required")

            row.update(
                approved_by=actor, approved_at=now_kst(),
                eligibility_reason=reason,
                excluded_record_ids=excluded,
                usage_constraints=limits,
                unresolved_warnings=warnings,
            )

        event(row, status, actor, reason)
        write_json_atomic(path, doc)

        return row