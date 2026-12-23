import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from data.common.manifest import file_entry
from data.common.metadata import get_schema
from data.pipelines.audit_handling_runs import audit_many, audit_one, AuditBlocked


def write(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture
def snapshot(tmp_path):
    dataset, run = "example", "run_01"
    base = tmp_path / "storage/processed/.staging" / dataset / "runs" / run
    base.mkdir(parents=True)
    source = tmp_path / "storage/raw/input.json"
    write(source, {"id": "a"})
    output, lineage = base / "data.parquet", base / "lineage.parquet"
    pq.write_table(pa.table({"id": ["a"]}), output)
    pq.write_table(pa.table({"lineage_id": ["b"]}), lineage)
    folder = tmp_path / "validation" / dataset / "handling"
    meta = folder / "runs" / run
    outputs = [file_entry(p, tmp_path) for p in (output, lineage)]
    write(meta / "manifest.json", dict(dataset_id=dataset, run_id=run, status="PENDING_APPROVAL",
                                        inputs=[file_entry(source, tmp_path)], outputs=outputs))
    write(meta / "schema.json", dict(schema_kind="observed_output_schema",
                                      files={p.name: get_schema(p) for p in (output, lineage)}))
    report = dict(dataset_id=dataset, run_id=run, status="WARNING", file_integrity="PASS",
                  lineage_integrity="PASS", reproducibility="PASS", pytest_status="PASS",
                  results={"data.parquet": {"status": "PASS"}}, unresolved_warnings=["review"],
                  service_eligibility="PENDING")
    write(meta / "validation_report.json", report)
    row = dict(dataset_id=dataset, run_id=run, service_feature_id="F01", eligibility_status="PENDING",
               service_eligible=False, output_sha256={outputs[0]["path"]: outputs[0]["sha256"]},
               validation_report_ref=(meta / "validation_report.json").relative_to(tmp_path).as_posix())
    write(folder / "service_eligibility.json", {"approvals": [row]})
    return dataset, run, source, output, meta, folder, report, row


def test_pending(snapshot, tmp_path):
    d, r, *_ = snapshot
    result = audit_one(d, r, root=tmp_path)
    assert result["status"] == "VERIFIED_PENDING_APPROVAL"
    assert result["promotion_ready"] is False
    assert result["service_release_checked"] is False
    assert result["cloud_storage_checked"] is False


def test_missing_input(snapshot, tmp_path):
    d, r, source, *_ = snapshot
    source.unlink()
    with pytest.raises(AuditBlocked, match="INPUT_MISSING"):
        audit_one(d, r, root=tmp_path)


def test_output_tampered(snapshot, tmp_path):
    d, r, _, output, *_ = snapshot
    output.write_bytes(b"changed")
    with pytest.raises(AuditBlocked, match="OUTPUT_INTEGRITY_FAILED"):
        audit_one(d, r, root=tmp_path)


def test_schema_mismatch(snapshot, tmp_path):
    d, r, _, _, meta, *_ = snapshot
    write(meta / "schema.json", {"schema_kind": "observed_output_schema", "files": {}})
    with pytest.raises(AuditBlocked, match="SCHEMA_MISMATCH"):
        audit_one(d, r, root=tmp_path)


def test_quality_blocked(snapshot, tmp_path):
    d, r, _, _, meta, _, report, _ = snapshot
    report["reproducibility"] = "NOT_RUN"
    write(meta / "validation_report.json", report)
    with pytest.raises(AuditBlocked, match="QUALITY_GATE_BLOCKED"):
        audit_one(d, r, root=tmp_path)


def test_approval_hash(snapshot, tmp_path):
    d, r, _, _, _, folder, _, row = snapshot
    row["output_sha256"] = {k: "0" * 64 for k in row["output_sha256"]}
    write(folder / "service_eligibility.json", {"approvals": [row]})
    with pytest.raises(AuditBlocked, match="APPROVAL_HASH_MISMATCH"):
        audit_one(d, r, root=tmp_path)


def test_approval_missing(snapshot, tmp_path):
    d, r, _, _, _, folder, *_ = snapshot
    write(folder / "service_eligibility.json", {"approvals": []})
    with pytest.raises(AuditBlocked, match="APPROVAL_MISSING"):
        audit_one(d, r, root=tmp_path)


def test_false_approval(snapshot, tmp_path):
    d, r, _, _, _, folder, _, row = snapshot
    row["service_eligible"] = True
    write(folder / "service_eligibility.json", {"approvals": [row]})
    with pytest.raises(AuditBlocked, match="APPROVAL_FLAG_MISMATCH"):
        audit_one(d, r, root=tmp_path)


def test_batch_continues(snapshot, tmp_path):
    d, r, *_ = snapshot
    result = audit_many({"missing": "run_01", d: r}, root=tmp_path)
    assert [x["status"] for x in result] == ["BLOCKED", "VERIFIED_PENDING_APPROVAL"]
