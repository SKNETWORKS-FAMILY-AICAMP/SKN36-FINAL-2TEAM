"""데이터셋별 통합 파이프라인 실행 진입점."""
import subprocess
import argparse
from pathlib import Path
from time import perf_counter

from data.common.registry import DatasetRegistry
from data.common.execution import execute_stage
from data.common.storage import (
    get_storage_root,
    create_run_workspace,
    verify_file,
)
from data.common.manifest import (
    new_run_id,
    now_kst,
    write_json_atomic,
    git_commit,
)


REPO_ROOT = Path(__file__).resolve().parents[2]

def git_worktree_dirty() -> bool | None:
    """커밋되지 않은 변경사항 존재 여부를 확인한다."""

    try:
        result = subprocess.run(
            [
                "git",
                "status",
                "--porcelain",
                "--untracked-files=normal",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )

        return bool(result.stdout.strip())

    except (OSError, subprocess.SubprocessError):
        return None

def run_single_dataset(
    dataset_id: str,
    registry: DatasetRegistry,
    root: Path,
) -> dict:
    """단일 데이터셋의 전체 처리 단계를 실행한다."""

    config = registry.get(dataset_id)
    run_id = new_run_id()

    workspace = create_run_workspace(
        dataset_id,
        run_id,
        root,
    )

    report_path = workspace / "pipeline_report.json"

    report = {
        "dataset_id": dataset_id,
        "domain": config["domain"],
        "run_id": run_id,
        "git_commit": git_commit(REPO_ROOT),
        "git_worktree_dirty": git_worktree_dirty(),
        "status": "RUNNING",
        "started_at": now_kst(),
        "finished_at": None,
        "service_eligible": False,
        "eligibility_status": "PENDING",
        "stages": [],
        "outputs": [],
    }

    started = perf_counter()
    current_stage = None

    write_json_atomic(report_path, report)

    print("\n" + "=" * 60)
    print(f"DATASET: {dataset_id}")
    print(f"RUN ID: {run_id}")
    print(f"WORKSPACE: {workspace}")
    print("=" * 60)

    try:
        for stage in config["stages"]:
            current_stage = stage["name"]

            result = execute_stage(
                stage,
                workspace,
            )

            report["stages"].append(result)
            report["outputs"].extend(result["outputs"])

            write_json_atomic(report_path, report)

        current_stage = "file_integrity"

        # 전체 단계에서 생성한 산출물의 무결성 재검증
        for artifact in report["outputs"]:
            if not verify_file(
                workspace,
                artifact["path"],
                artifact["sha256"],
            ):
                raise ValueError("Artifact integrity check failed")

        report["file_integrity"] = "PASS"

        # 실행 성공과 서비스 사용 승인을 구분한다.
        report["status"] = "PENDING_VALIDATION"

    except Exception as exc:
        report["status"] = "FAILED"

        report["error"] = {
            "stage": current_stage,
            "type": type(exc).__name__,
        }

        raise

    finally:
        report["finished_at"] = now_kst()
        report["elapsed_seconds"] = round(
            perf_counter() - started,
            3,
        )

        write_json_atomic(report_path, report)

        print("\n" + "=" * 60)
        print(f"PIPELINE STATUS: {report['status']}")
        print(f"ELAPSED: {report['elapsed_seconds']}s")
        print(f"SERVICE ELIGIBLE: {report['service_eligible']}")
        print(f"REPORT: {report_path}")
        print("=" * 60)

    return report


def run_dataset(
    dataset_id: str,
    root: Path | None = None,
) -> list[dict]:
    """의존성 순서에 따라 데이터셋을 실행한다."""

    registry = DatasetRegistry()
    root = Path(root or get_storage_root()).resolve()

    execution_order = registry.resolve_dependencies(
        dataset_id
    )

    # 현재는 독립 데이터셋만 실행한다.
    # 의존 데이터 전달은 데이터 통합 단계에서 구현한다.
    if len(execution_order) != 1:
        raise NotImplementedError(
            "Cross-dataset artifact binding is not implemented"
        )

    reports = []

    for item in execution_order:
        report = run_single_dataset(
            item,
            registry,
            root,
        )

        reports.append(report)

    return reports


def main() -> int:
    parser = argparse.ArgumentParser(
        description="EscapeHome Dataset Pipeline"
    )

    parser.add_argument(
        "--dataset",
        required=True,
        help="Dataset ID registered in datasets.json",
    )

    args = parser.parse_args()

    try:
        run_dataset(args.dataset)

    except Exception as exc:
        # 원본 예외 메시지에 인증정보가 포함될 수 있다.
        print(f"PIPELINE FAILED: {type(exc).__name__}")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())