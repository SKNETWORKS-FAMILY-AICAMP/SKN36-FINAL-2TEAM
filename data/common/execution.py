"""데이터 파이프라인 단계별 실행 및 산출물 관리."""

import os
import re
import sys
import subprocess
from pathlib import Path
from time import perf_counter

from data.common.storage import (
    safe_path,
    require_file,
    describe_file,
    STORAGE_ENV,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

MODULE_PATTERN = re.compile(r"^data(?:\.[a-zA-Z_]\w*)+$")


class ExecutionError(RuntimeError):
    """파이프라인 실행 오류."""


def execute_stage(
    stage: dict,
    workspace: Path,
) -> dict:
    """데이터셋의 개별 처리 단계를 실행한다."""

    workspace = Path(workspace).resolve()

    name = stage["name"]
    module = stage["module"]
    timeout = stage["timeout_seconds"]

    if not workspace.is_dir():
        raise ExecutionError("Workspace does not exist")

    if not MODULE_PATTERN.fullmatch(module):
        raise ExecutionError("Invalid execution module")

    if type(timeout) is not int or timeout <= 0:
        raise ExecutionError("Invalid timeout")

    inputs = stage.get("inputs", [])
    outputs = stage.get("outputs", [])

    # 필수 입력 파일 검증
    for relative in inputs:
        require_file(workspace, relative)

    # 기존 산출물을 성공 결과로 오인하지 않도록 차단
    for relative in outputs:
        path = safe_path(workspace, relative)

        if path.exists():
            raise ExecutionError(
                f"Output already exists: {relative}"
            )

        path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

    env = os.environ.copy()
    env[STORAGE_ENV] = str(workspace)
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONUTF8"] = "1"

    started = perf_counter()

    print(f"\n=== STAGE: {name.upper()} ===")

    try:
        result = subprocess.run(
            [sys.executable, "-m", module],
            cwd=REPO_ROOT,
            env=env,
            timeout=timeout,
            shell=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    except subprocess.TimeoutExpired:
        raise ExecutionError(
            f"Stage timeout: {name} ({timeout}s)"
        ) from None

    except OSError:
        raise ExecutionError(
            f"Failed to start stage: {name}"
        ) from None

    if result.returncode != 0:
        raise ExecutionError(
            f"Stage failed: {name}, "
            f"exit_code={result.returncode}"
        )

    # 프로세스 종료 성공과 실제 산출물 성공을 구분
    artifacts = [
        describe_file(workspace, relative)
        for relative in outputs
    ]

    elapsed = round(perf_counter() - started, 3)

    print(f"STATUS: PASS")
    print(f"ELAPSED: {elapsed}s")
    print(f"OUTPUT FILES: {len(artifacts)}")

    return {
        "stage": name,
        "module": module,
        "status": "PASS",
        "exit_code": result.returncode,
        "elapsed_seconds": elapsed,
        "outputs": artifacts,
    }