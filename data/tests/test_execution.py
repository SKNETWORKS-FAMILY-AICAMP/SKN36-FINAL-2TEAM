import subprocess
from pathlib import Path

import pytest

from data.common.execution import (
    ExecutionError,
    execute_stage,
)

from data.common.storage import STORAGE_ENV


@pytest.fixture
def stage():
    return {
        "name": "collect",
        "module": "data.collection.collect_bok_base_rate",
        "inputs": [],
        "outputs": ["raw/finance/sample.csv"],
        "timeout_seconds": 60,
    }


def test_success(stage, tmp_path, monkeypatch):

    def mock_run(args, **kwargs):
        workspace = Path(kwargs["env"][STORAGE_ENV])

        output = workspace / "raw/finance/sample.csv"
        output.write_text(
            "date,rate\n2026-12-18,0.0325",
            encoding="utf-8",
        )

        assert kwargs["shell"] is False

        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", mock_run)

    result = execute_stage(stage, tmp_path)

    assert result["status"] == "PASS"
    assert result["exit_code"] == 0
    assert len(result["outputs"]) == 1
    assert len(result["outputs"][0]["sha256"]) == 64


def test_execution_failure(stage, tmp_path, monkeypatch):

    def mock_run(args, **kwargs):
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr(subprocess, "run", mock_run)

    with pytest.raises(ExecutionError, match="Stage failed"):
        execute_stage(stage, tmp_path)


def test_timeout(stage, tmp_path, monkeypatch):

    def mock_run(args, **kwargs):
        raise subprocess.TimeoutExpired(
            cmd=args,
            timeout=60,
        )

    monkeypatch.setattr(subprocess, "run", mock_run)

    with pytest.raises(ExecutionError, match="Stage timeout"):
        execute_stage(stage, tmp_path)


def test_missing_input(stage, tmp_path):
    stage["inputs"] = ["raw/missing.csv"]

    with pytest.raises(FileNotFoundError):
        execute_stage(stage, tmp_path)


def test_missing_output(stage, tmp_path, monkeypatch):

    def mock_run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", mock_run)

    with pytest.raises(FileNotFoundError):
        execute_stage(stage, tmp_path)


def test_existing_output(stage, tmp_path):
    output = tmp_path / "raw/finance/sample.csv"

    output.parent.mkdir(parents=True)
    output.write_text("existing data", encoding="utf-8")

    with pytest.raises(
        ExecutionError,
        match="Output already exists",
    ):
        execute_stage(stage, tmp_path)

    assert output.read_text() == "existing data"


def test_invalid_module(stage, tmp_path):
    stage["module"] = "os"

    with pytest.raises(
        ExecutionError,
        match="Invalid execution module",
    ):
        execute_stage(stage, tmp_path)


@pytest.mark.parametrize("timeout", [0, -1, "60", True])
def test_invalid_timeout(stage, tmp_path, timeout):
    stage["timeout_seconds"] = timeout

    with pytest.raises(
        ExecutionError,
        match="Invalid timeout",
    ):
        execute_stage(stage, tmp_path)


def test_process_start_failure(stage, tmp_path, monkeypatch):

    def mock_run(args, **kwargs):
        raise OSError("Process start failure")

    monkeypatch.setattr(subprocess, "run", mock_run)

    with pytest.raises(
        ExecutionError,
        match="Failed to start stage",
    ):
        execute_stage(stage, tmp_path)