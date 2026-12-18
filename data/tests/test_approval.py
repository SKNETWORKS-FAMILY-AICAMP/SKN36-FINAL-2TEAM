import pytest

from data.common import approval as a
from data.common import promotion as p
from data.common.manifest import read_json, write_json_atomic
from test_promotion import setup, DATASET, FEATURE


@pytest.fixture
def prepared(tmp_path):
    _, meta, path = setup(tmp_path)
    path.unlink()

    a.create_pending(
        DATASET, "r1",
        {FEATURE: ["data.jsonl", "lineage.parquet"]},
        actor="owner", root=tmp_path,
    )

    return tmp_path, meta, path


def change(root, status, actor="reviewer", **kwargs):
    return a.transition(
        DATASET, "r1", FEATURE, status,
        actor=actor, reason="test", root=root, **kwargs,
    )


def test_pending(prepared):
    root, _, path = prepared
    row = read_json(path)["approvals"][0]

    assert row["eligibility_status"] == "PENDING"
    assert row["service_eligible"] is False


def test_approve_and_promote(prepared):
    root, _, _ = prepared

    change(root, "IN_REVIEW")
    row = change(root, "APPROVED", actor="approver")

    assert row["service_eligible"] is True
    assert len(row["history"]) == 3

    p.promote(DATASET, "r1", root=root)


def test_skip_review(prepared):
    with pytest.raises(ValueError):
        change(prepared[0], "APPROVED")


def test_same_reviewer(prepared):
    root = prepared[0]
    change(root, "IN_REVIEW")

    with pytest.raises(ValueError):
        change(root, "APPROVED")


def test_changed_evidence(prepared):
    root, meta, _ = prepared
    change(root, "IN_REVIEW")

    path = meta / "validation_report.json"
    report = read_json(path)
    report["extra"] = "changed"
    write_json_atomic(path, report)

    with pytest.raises(ValueError):
        change(root, "APPROVED", actor="approver")


def test_revoke(prepared):
    root = prepared[0]
    change(root, "IN_REVIEW")
    change(root, "APPROVED", actor="approver")
    p.promote(DATASET, "r1", root=root)

    row = change(root, "REVOKED", actor="approver")
    assert row["service_eligible"] is False

    with pytest.raises(ValueError):
        p.resolve_current(DATASET, FEATURE, root=root)


@pytest.mark.parametrize("status,options", [
    ("PARTIALLY_APPROVED", {"exclusions": {"data.jsonl": ["id1"]}}),
    ("CONDITIONAL", {"constraints": ["검토용"]}),
])
def test_restricted(prepared, status, options):
    root = prepared[0]
    change(root, "IN_REVIEW")
    change(root, status, actor="approver", **options)

    with pytest.raises(ValueError):
        p.promote(DATASET, "r1", root=root)