from pathlib import Path
from time import perf_counter

from data.common.manifest import (
    new_run_id, now_kst, read_json, write_json_atomic,
)
from data.common.metadata import generate_metadata
from data.common.promotion import (
    DATA, promote, require, token, safe, lock,
)
from data.common.approval import snapshot, paths, load, matches

STAGES = ("collect", "preprocess", "handle", "validate")


def report_path(root, dataset, run):
    return safe(
        root,
        f"validation/{token(dataset)}/pipeline/runs/"
        f"{token(run)}/pipeline_report.json",
    )


def run_pipeline(dataset, steps, *, run=None, root=DATA, finalize=None):
    root = Path(root).resolve()
    run = run or new_run_id()
    path = report_path(root, dataset, run)

    expected = {"handle"} if finalize is not None else set(STAGES)
    require(set(steps) == expected, "Invalid pipeline stages")

    ctx = {"dataset_id": dataset, "run_id": run, "root": root}
    report = {
        "dataset_id": dataset,
        "run_id": run,
        "status": "RUNNING",
        "started_at": now_kst(),
        "stages": [],
    }

    def save():
        write_json_atomic(path, report)

    def execute(name, fn, allowed=("PASS",)):
        start = perf_counter()
        event = {"stage": name, "status": "RUNNING"}
        report["stages"].append(event)
        save()

        try:
            result = fn(ctx)

            require(
                isinstance(result, dict)
                and result.get("status") in allowed,
                f"Stage failed: {name}",
            )

            ctx[name] = result
            event["status"] = result["status"]

        except Exception as exc:
            event.update(status="FAIL", error_type=type(exc).__name__)
            report["status"] = "FAILED"
            raise

        finally:
            event["elapsed_seconds"] = round(perf_counter() - start, 3)
            save()

    def validate(context):
        result = steps["validate"](context)

        require(result.get("status") in {"PASS", "WARNING"},
                "Validation failed")
        require(result.get("results") and all(
            r["status"] == "PASS" for r in result["results"].values()
        ), "Invalid validation results")
        require(result.get("pytest_status", "NOT_RUN")
                in {"PASS", "NOT_RUN"}, "Pytest failed")

        if result["status"] == "WARNING":
            require(result.get("warnings"), "Missing warning details")

        return result

    def finalize_existing(context):
        finalize(context)

        hashes, result, _ = snapshot(root, dataset, run)

        for key in (
            "file_integrity", "lineage_integrity",
            "pytest_status", "reproducibility",
        ):
            require(result.get(key) == "PASS", f"Failed: {key}")

        approvals = load(paths(root, dataset, run)[2])

        rows = [
            a for a in approvals["approvals"]
            if matches(a, dataset, run)
        ]

        require(rows and all(
            a["eligibility_status"] == "PENDING"
            and a["service_eligible"] is False
            and a["output_sha256"]
            and a["output_sha256"].items() <= hashes.items()
            for a in rows
        ), "Invalid approval records")

        report["blocked_dependencies"] = [
            k for k, v in result.items() if v == "BLOCKED"
        ]

        return result
    
    def metadata(context):
        result = context["validate"]

        return generate_metadata(
            dataset=dataset, run=run, root=root,
            **context["handle"]["metadata"],
            results=result["results"],
            pytest_status=result.get("pytest_status", "NOT_RUN"),
            warnings=result.get("warnings", []),
        )

    # 승인·승격 모듈과 별도의 실행 잠금 사용
    with lock(path.parents[2]):
        require(not path.exists(), "Existing pipeline run")

        try:
            if finalize is None:
                for name in STAGES[:3]:
                    execute(name, steps[name])

                execute("validate", validate, ("PASS", "WARNING"))
                execute("metadata", metadata, ("PASS", "WARNING"))

            else:
                execute("handle", steps["handle"])
                execute(
                    "validate_metadata",
                    finalize_existing,
                    ("PASS", "WARNING"),
                )

            report["status"] = "PENDING_APPROVAL"

        finally:
            report["finished_at"] = now_kst()
            save()

    return report

def publish_pipeline(dataset, run, domain=None, *, root=DATA):
    root = Path(root).resolve()
    path = report_path(root, dataset, run)

    with lock(path.parents[2]):
        report = read_json(path)
        require(report["dataset_id"] == dataset
                and report["run_id"] == run, "Run mismatch")
        require(report["status"] == "PENDING_APPROVAL",
                "Pipeline is not ready")

        start = perf_counter()
        event = {"stage": "promotion"}

        try:
            manifest = promote(dataset, run, domain, root=root)
            event["status"] = "PASS"
            report["status"] = "PROMOTED"

            return manifest

        except Exception as exc:
            event.update(
                status="BLOCKED" if isinstance(exc, ValueError) else "FAIL",
                error_type=type(exc).__name__,
            )
            raise

        finally:
            event["elapsed_seconds"] = round(perf_counter() - start, 3)
            event["finished_at"] = now_kst()
            report["stages"].append(event)
            write_json_atomic(path, report)