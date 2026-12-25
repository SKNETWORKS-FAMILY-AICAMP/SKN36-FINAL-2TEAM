import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from data.pipelines import plan_update_batch as p

CFG = {"version": 1, "tasks": {"a": ["raw:one"], "b": ["raw:two", "a"], "c": ["raw:three"], "d": ["a", "b"]}}


def obs(**values):
    return {"version": 1, "scope": "RAW_OBSERVATION_NOT_APPLIED_CHECKPOINT", "graph_sha256": p.digest(CFG),
            "sources": {k: {"status": "OBSERVED" if v else "RAW_MISSING", "snapshots": {x * 64: [f"run-{x}"] for x in v}}
                        for k, v in {"one": "a", "two": "b", "three": "c", **values}.items()}}


def test_no_change():
    r = p.plan(CFG, obs(), obs())
    assert r["affected_tasks"] == [] and r["proposed_batch_count"] == 0 and r["glue_invocations"] == 0


def test_duplicate_manifest_not_change():
    before, after = obs(), obs()
    after["sources"]["one"]["snapshots"]["a" * 64].append("another-run")
    assert not p.plan(CFG, before, after)["changed_sources"]


def test_multiple_sources_one_batch_and_transitive_order():
    r = p.plan(CFG, obs(), obs(one="ad", two="be"))
    assert set(r["changed_sources"]) == {"one", "two"}
    assert r["affected_tasks"] == ["a", "b", "d"]
    assert r["proposed_batch_count"] == 1 and not r["execution_ready"] and r["glue_invocations"] == 0


def test_independent_branch():
    assert p.plan(CFG, obs(), obs(three="ce"))["affected_tasks"] == ["c"]


def test_missing_not_unchanged():
    r = p.plan(CFG, obs(), obs(one=""))
    assert r["blocked_sources"] == {"one": "RAW_MISSING"}
    assert r["status"] == "NO_OBSERVED_CHANGES_WITH_UNMONITORED_SOURCES"


def test_missing_baseline_requires_review():
    assert p.plan(CFG, obs(one=""), obs())["blocked_sources"] == {"one": "NO_PRIOR_OBSERVATION"}


def test_removed_history_is_blocked():
    assert p.plan(CFG, obs(one="ae"), obs())["blocked_sources"] == {"one": "RAW_HISTORY_REMOVED_OR_CHANGED"}


def test_wrong_graph_rejected():
    r = obs()
    r["graph_sha256"] = "invalid"
    with pytest.raises(ValueError, match="OBSERVATION_SCOPE_MISMATCH"):
        p.plan(CFG, r, obs())


@pytest.mark.parametrize("tasks,reason", [({"a": ["b"], "b": ["a"]}, "CYCLIC_DEPENDENCY"),
    ({"a": ["missing"]}, "UNKNOWN_DEPENDENCY"), ({"a": ["raw:security_lights"]}, "EXCLUDED_DEPENDENCY"),
    ({"a": ["raw:street_lights"]}, "EXCLUDED_DEPENDENCY"), ({"a": ["raw:gtfs"]}, "EXCLUDED_DEPENDENCY")])
def test_invalid_graph(tasks, reason):
    with pytest.raises(ValueError, match=reason):
        p.graph({"version": 1, "tasks": tasks})


def test_real_graph():
    config = json.loads((Path(__file__).resolve().parents[1] / "configs/update_dependencies.json").read_text())
    sources, tasks = p.graph(config)
    assert len(tasks) == 21
    assert "bok_base_rate" in sources and "rtms_SH" in sources
    assert tasks.index("rent_parcel_link") < tasks.index("regional_rent") < tasks.index("admin_dong_rent_stats")
    assert tasks.index("admin_dong_rent_stats") < tasks.index("regional_recommendation_candidates")


def test_fingerprint_content_not_order_or_run():
    a = {"key": "raw/a/objects/a/data.csv", "sha256": "a" * 64, "bytes": 100}
    b = {"key": "raw/a/objects/b/other.csv", "sha256": "b" * 64, "bytes": 200}
    assert p.fingerprint([a, b]) == p.fingerprint([b, a])
    assert p.fingerprint([a]) != p.fingerprint([a, b])
    assert p.fingerprint([a]) == p.fingerprint([{**a, "key": "different/data.csv"}])
    with pytest.raises(ValueError, match="DUPLICATE_RAW_FILENAME"):
        p.fingerprint([a, a])


def test_unapproved_source_no_connection():
    assert p.capture_source("a", {"a": {"storage_policy": "review_required"}}, None, None, set())["status"] == "SOURCE_STORAGE_REVIEW_REQUIRED"
    assert p.capture_source("a", {}, None, None, set())["status"] == "SOURCE_NOT_REGISTERED"


def test_verified_snapshot_capture_and_approval():
    run = "20261224T000000Z_" + "a" * 32
    key = f"raw/finance/one/runs/{run}/manifest.json"
    ref = {"key": "raw/finance/one/objects/" + "a"*64 + "/data.csv", "sha256": "a"*64, "bytes": 10}
    manifest = {"dataset_id": "one", "run_id": run, "status": "RAW_STORED", "service_eligible": False,
                "storage_approval_ref": "review", "files": [ref]}
    audit = SimpleNamespace(RUN_RE=r"\d{8}T\d{6}Z_[0-9a-f]{32}",
        audit_dataset=lambda *_: {"status": "VERIFIED", "runs": [{"status": "VERIFIED", "manifest_key": key}]},
        read_manifest=lambda *_: manifest, check_ref=lambda *a, **k: None)
    registry = {"one": {"domain": "finance", "storage_policy": "allowed", "approval_ref": "review"}}
    result = p.capture_source("one", registry, None, audit, set())
    assert result == {"status": "OBSERVED", "snapshots": {p.fingerprint([ref]): [key]}}
    manifest["storage_approval_ref"] = "old"
    with pytest.raises(ValueError, match="RAW_STORAGE_APPROVAL_CHANGED"):
        p.capture_source("one", registry, None, audit, set())
