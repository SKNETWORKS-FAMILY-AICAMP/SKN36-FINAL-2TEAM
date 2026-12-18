import pytest

from data.common import pipeline as p
from data.common.approval import transition
from data.common.manifest import read_json
from data.common.promotion import staging
from test_metadata import prepared


@pytest.fixture
def job(prepared):
    root = prepared["root"]
    results = prepared["results"]

    args = {
        k: v for k, v in prepared.items()
        if k not in {"dataset", "run", "root", "results"}
    }

    previous = root / staging("test", "r0") / "data.jsonl"
    previous.parent.mkdir(parents=True)
    previous.write_bytes(
        (root / staging("test", "r1") / "data.jsonl").read_bytes()
    )

    steps = {
        "collect": lambda ctx: {"status": "PASS"},
        "preprocess": lambda ctx: {"status": "PASS"},
        "handle": lambda ctx: {
            "status": "PASS",
            "metadata": {**args, "previous_run": "r0"},
        },
        "validate": lambda ctx: {
            "status": "PASS",
            "results": results,
            "pytest_status": "PASS",
        },
    }

    return root, steps


def run(job):
    root, steps = job
    return p.run_pipeline("test", steps, run="r1", root=root)


def report(job):
    return read_json(p.report_path(job[0], "test", "r1"))


def test_pending(job):
    assert run(job)["status"] == "PENDING_APPROVAL"

    with pytest.raises(ValueError):
        p.publish_pipeline("test", "r1", "legal", root=job[0])

    assert report(job)["stages"][-1]["status"] == "BLOCKED"


def test_publish(job):
    root, _ = job
    run(job)

    for status, actor in [
        ("IN_REVIEW", "reviewer"),
        ("APPROVED", "approver"),
    ]:
        transition(
            "test", "r1", "test_feature", status,
            actor=actor, reason="test", root=root,
        )

    p.publish_pipeline("test", "r1", "legal", root=root)

    assert report(job)["status"] == "PROMOTED"


@pytest.mark.parametrize("stage", p.STAGES)
def test_failed_stage(job, stage):
    job[1][stage] = lambda ctx: {"status": "FAIL"}

    with pytest.raises(ValueError):
        run(job)

    result = report(job)

    assert result["status"] == "FAILED"
    assert result["stages"][-1]["stage"] == stage


def test_invalid_results(job):
    job[1]["validate"] = lambda ctx: {
        "status": "PASS",
        "results": {"data.jsonl": {"status": "FAIL"}},
    }

    with pytest.raises(ValueError):
        run(job)

    assert report(job)["status"] == "FAILED"


def test_duplicate_run(job):
    run(job)

    with pytest.raises(ValueError, match="Existing"):
        run(job)


def test_exception(job):
    def fail(ctx):
        raise RuntimeError("simulated failure")

    job[1]["collect"] = fail

    with pytest.raises(RuntimeError):
        run(job)

    assert report(job)["stages"][-1]["error_type"] == "RuntimeError"


def test_handling_only(job):
    root, steps = job

    def finalize(ctx):
        p.generate_metadata(
            dataset="test",
            run="r1",
            root=root,
            **ctx["handle"]["metadata"],
            results=steps["validate"](ctx)["results"],
            pytest_status="PASS",
        )

    result = p.run_pipeline(
        "test",
        {"handle": steps["handle"]},
        run="r1",
        root=root,
        finalize=finalize,
    )

    assert result["status"] == "PENDING_APPROVAL"
    assert [s["stage"] for s in result["stages"]] == [
        "handle", "validate_metadata"
    ]


def test_missing_metadata(job):
    root, steps = job

    with pytest.raises(FileNotFoundError):
        p.run_pipeline(
            "test",
            {"handle": steps["handle"]},
            run="r1",
            root=root,
            finalize=lambda ctx: None,
        )

    assert report(job)["status"] == "FAILED"