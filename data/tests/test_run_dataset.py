import json

import pytest

from data.common.storage import describe_file

from data.pipelines import run_dataset as runner


def mock_stage(stage, workspace):
    outputs = []

    for relative in stage.get("outputs", []):
        path = workspace / relative

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        path.write_text(
            "test artifact",
            encoding="utf-8",
        )

        outputs.append(
            describe_file(workspace, relative)
        )

    return {
        "stage": stage["name"],
        "status": "PASS",
        "exit_code": 0,
        "elapsed_seconds": 0.01,
        "outputs": outputs,
    }


def test_pipeline_success(tmp_path, monkeypatch):
    monkeypatch.setattr(
        runner,
        "execute_stage",
        mock_stage,
    )

    reports = runner.run_dataset(
        "bok_base_rate",
        root=tmp_path,
    )

    assert len(reports) == 1

    report = reports[0]

    assert report["status"] == "PENDING_VALIDATION"
    assert report["file_integrity"] == "PASS"
    assert report["service_eligible"] is False
    assert len(report["stages"]) == 3
    assert len(report["outputs"]) == 3

    report_path = (
        tmp_path
        / ".runs"
        / "bok_base_rate"
        / report["run_id"]
        / "pipeline_report.json"
    )

    saved = json.loads(
        report_path.read_text(encoding="utf-8")
    )

    assert saved == report


def test_pipeline_failure(tmp_path, monkeypatch):
    executed = []

    def fail_stage(stage, workspace):
        executed.append(stage["name"])

        if stage["name"] == "preprocess":
            raise RuntimeError("Test failure")

        return mock_stage(stage, workspace)

    monkeypatch.setattr(
        runner,
        "execute_stage",
        fail_stage,
    )

    with pytest.raises(RuntimeError):
        runner.run_dataset(
            "bok_base_rate",
            root=tmp_path,
        )

    assert executed == ["collect", "preprocess"]

    reports = list(
        tmp_path.rglob("pipeline_report.json")
    )

    assert len(reports) == 1

    report = json.loads(
        reports[0].read_text(encoding="utf-8")
    )

    assert report["status"] == "FAILED"
    assert report["error"]["stage"] == "preprocess"
    assert report["service_eligible"] is False


def test_repeated_pipeline(tmp_path, monkeypatch):
    monkeypatch.setattr(
        runner,
        "execute_stage",
        mock_stage,
    )

    first = runner.run_dataset(
        "bok_base_rate",
        root=tmp_path,
    )[0]

    second = runner.run_dataset(
        "bok_base_rate",
        root=tmp_path,
    )[0]

    assert first["run_id"] != second["run_id"]

    reports = list(
        tmp_path.rglob("pipeline_report.json")
    )

    assert len(reports) == 2


def test_unknown_dataset(tmp_path):
    with pytest.raises(ValueError):
        runner.run_dataset(
            "unknown_dataset",
            root=tmp_path,
        )

    assert not (tmp_path / ".runs").exists()


def test_integrity_failure(tmp_path, monkeypatch):

    def corrupt_stage(stage, workspace):
        result = mock_stage(stage, workspace)

        if stage["name"] == "handle":
            path = workspace / result["outputs"][0]["path"]
            path.write_text("corrupted", encoding="utf-8")

        return result

    monkeypatch.setattr(
        runner,
        "execute_stage",
        corrupt_stage,
    )

    with pytest.raises(
        ValueError,
        match="Artifact integrity check failed",
    ):
        runner.run_dataset(
            "bok_base_rate",
            root=tmp_path,
        )