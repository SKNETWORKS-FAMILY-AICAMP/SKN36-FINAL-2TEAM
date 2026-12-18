import hashlib
import json

import pytest

from data.common import promotion as p
from data.common.manifest import (
    file_entry, read_json, write_json_atomic,
)

DATASET = "legal_rag"
FEATURE = "legal_rag_chatbot"


def setup(root, run="r1", dataset=DATASET):
    staging = root / p.staging(dataset, run)
    staging.mkdir(parents=True)

    files = ["data.jsonl", "lineage.parquet"]

    if dataset == "finance_legal":
        files = [
            "base_rate_history.parquet",
            "legal_conversion_rules.jsonl",
            "brokerage_fee_rules.parquet",
            "lineage.parquet",
        ]

    for name in files:
        (staging / name).write_text(run + name, encoding="utf-8")

    outputs = [file_entry(staging / n, root) for n in files]
    hashes = {e["path"]: e["sha256"] for e in outputs}

    folder = root / "validation" / dataset / "handling"
    meta = folder / "runs" / run
    identity = dict(dataset_id=dataset, run_id=run)

    write_json_atomic(meta / "manifest.json", {
        **identity, "outputs": outputs,
    })

    write_json_atomic(meta / "validation_report.json", {
        **identity, "status": "PASS",
        **dict.fromkeys([
            "file_integrity", "pytest_status",
            "reproducibility", "lineage_integrity",
        ], "PASS"),
    })

    approval = {
        **identity,
        "service_feature_id": FEATURE,
        "eligibility_status": "APPROVED",
        "service_eligible": True,
        "reviewed_by": "reviewer",
        "approved_by": "approver",
        "approved_at": "2026-12-18T21:00:00+09:00",
        "excluded_record_ids": {},
        "usage_constraints": [],
        "output_sha256": hashes,
    }

    approvals = [approval]

    if dataset == "finance_legal":
        version = hashlib.sha256(
            json.dumps(hashes, sort_keys=True).encode()
        ).hexdigest()

        features = {
            "기준금리 조회": files[:1],
            "법정 전월세전환율": files[:2],
            "중개보수 계산": files[2:3],
            "시장 비교용 전월세 환산": files[1:2],
        }

        approvals = [{
            **approval, "run_id": None,
            "data_version": version,
            "service_feature_id": feature,
            "output_sha256": {
                k: v for k, v in hashes.items()
                if k.split("/")[-1] in names
            },
        } for feature, names in features.items()]

    path = folder / "service_eligibility.json"
    old = read_json(path)["approvals"] if path.exists() else []

    write_json_atomic(path, {"approvals": old + approvals})
    return staging, meta, path


def pointer(root):
    return root / "storage/processed/_releases" / DATASET / "current.json"


def update_approval(path, **changes):
    doc = read_json(path)
    doc["approvals"][0].update(changes)
    write_json_atomic(path, doc)


def test_publish(tmp_path):
    staging, _, _ = setup(tmp_path)

    p.promote(DATASET, "r1", root=tmp_path, check=True)
    assert not pointer(tmp_path).exists()

    p.promote(DATASET, "r1", root=tmp_path)

    result = p.resolve_current(DATASET, FEATURE, root=tmp_path)
    assert result["run_id"] == "r1"
    assert len(result["outputs"]) == 2
    assert staging.exists()

    with pytest.raises(ValueError):
        p.resolve_current(DATASET, "unknown", root=tmp_path)


@pytest.mark.parametrize("status", [
    "PENDING", "PARTIALLY_APPROVED",
    "CONDITIONAL", "REJECTED", "REVOKED",
])
def test_approval_blocked(tmp_path, status):
    _, _, path = setup(tmp_path)
    update_approval(path, eligibility_status=status)

    with pytest.raises(ValueError):
        p.promote(DATASET, "r1", root=tmp_path)

    assert not pointer(tmp_path).exists()


@pytest.mark.parametrize("case", [
    "tampered", "quality", "exclusions",
    "same_reviewer", "warning",
])
def test_invalid_data(tmp_path, case):
    staging, meta, approval = setup(tmp_path)
    report_path = meta / "validation_report.json"
    report = read_json(report_path)

    if case == "tampered":
        (staging / "data.jsonl").write_text("changed")
    elif case == "quality":
        report["reproducibility"] = "FAIL"
    elif case == "exclusions":
        update_approval(approval, excluded_record_ids={"data": ["id"]})
    elif case == "same_reviewer":
        update_approval(approval, approved_by="reviewer")
    elif case == "warning":
        report.update(status="WARNING", unresolved_warnings=["review"])

    write_json_atomic(report_path, report)

    with pytest.raises(ValueError):
        p.promote(DATASET, "r1", root=tmp_path)

    assert not pointer(tmp_path).exists()


def test_copy_failure(tmp_path, monkeypatch):
    setup(tmp_path)
    p.promote(DATASET, "r1", root=tmp_path)
    old = pointer(tmp_path).read_bytes()

    setup(tmp_path, "r2")
    original = p.copy_verified
    count = 0

    def fail(root, item):
        nonlocal count
        count += 1
        if count == 2:
            raise OSError("copy failed")
        original(root, item)

    monkeypatch.setattr(p, "copy_verified", fail)

    with pytest.raises(OSError):
        p.promote(DATASET, "r2", root=tmp_path)

    assert pointer(tmp_path).read_bytes() == old


def test_rollback(tmp_path):
    for run in ("r1", "r2"):
        setup(tmp_path, run)
        p.promote(DATASET, run, root=tmp_path)

    p.promote(DATASET, "r1", root=tmp_path, rollback=True)

    assert read_json(pointer(tmp_path))["run_id"] == "r1"


def test_revocation(tmp_path):
    _, _, path = setup(tmp_path)
    p.promote(DATASET, "r1", root=tmp_path)

    update_approval(path, eligibility_status="REVOKED")

    with pytest.raises(ValueError):
        p.resolve_current(DATASET, FEATURE, root=tmp_path)


def test_finance(tmp_path):
    dataset = "finance_legal"
    setup(tmp_path, dataset=dataset)
    p.promote(dataset, "r1", root=tmp_path)

    result = p.resolve_current(dataset, "기준금리 조회", root=tmp_path)

    assert len(result["outputs"]) == 1
    assert "/finance/" in result["outputs"][0]["path"]
    assert (
        tmp_path / "storage/processed/legal/finance_legal/runs/r1/"
        "legal_conversion_rules.jsonl"
    ).exists()


def test_lock(tmp_path):
    setup(tmp_path)
    (pointer(tmp_path).parent / ".promotion.lock").mkdir(parents=True)

    with pytest.raises(ValueError):
        p.promote(DATASET, "r1", root=tmp_path)


def test_traversal(tmp_path):
    with pytest.raises(ValueError):
        p.promote("../legal", "r1", root=tmp_path)