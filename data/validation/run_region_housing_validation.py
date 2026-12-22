"""Pin and verify #79 and #81–#85 staging handoffs for issue #86."""

import argparse
import platform
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pyarrow as pa

from data.common.approval import load, matches, snapshot
from data.common.manifest import file_entry, git_commit, new_run_id, now_kst, read_json, write_json_atomic
from data.common.metadata import get_schema
from data.common.pipeline import report_path
from data.common.promotion import DATA, lock, require, safe, staging, token, verify
from data.validation import validate_region_housing as check


DATASET = "region_housing_validation"
PAIRS = {
    "region79": ("region_master", "region79_20261219_211606_first", "region79_20261219_211606_first_repeat"),
    "sgis81": ("region_master", "sgis81_20261222_103019_release_first", "sgis81_20261222_103039_release_repeat"),
    "building82": ("navigation_building_link", "nav82_20261220_192751_first", "nav82_20261220_201336_repeat"),
    "rent83": ("rent_parcel_link", "rent83_20261222_105207_first", "rent83_20261222_114002_repeat"),
    "price84": ("regional_rent", "rent84_20261222_135632_first", "rent84_20261222_140831_repeat"),
}
ZIP_DEFAULT = "storage/processed/.staging/building_composition_age-20261222T050301Z-1-001.zip"
BUILDING85 = ("dh065_classification_v4_20261222_122902", "dh065_v4_repeat_20261222_123210")


def inspect_run(root, dataset, run_id):
    run_id = token(run_id)
    folder = root / "validation" / dataset / "handling/runs" / run_id
    names = ("manifest.json", "schema.json", "validation_report.json", "run_context.json")
    evidence = [file_entry(folder / name, root) for name in names]
    manifest, schema, validation, context = [read_json(folder / name) for name in names]
    hashes, report, _ = snapshot(root, dataset, run_id)
    require(report == validation and report["file_integrity"] == report["lineage_integrity"] == "PASS"
            and report["pytest_status"] == "PASS", f"Upstream verification is incomplete: {dataset}/{run_id}")
    files = {}
    for path, fingerprint in hashes.items():
        name = Path(path).name
        source = safe(root, path)
        require(path == (staging(dataset, run_id) / name).as_posix()
                and schema["files"][name] == get_schema(source), f"Output schema or path mismatch: {path}")
        if name != "lineage.parquet":
            require(report["results"][name]["status"] == "PASS", f"Upstream result failed: {path}")
        files[name] = (source, fingerprint)
    approvals = [{"feature": a.get("service_feature_id"), "state": a.get("eligibility_status"),
                  "recorded_hashes_match": a.get("output_sha256", {}).items() <= hashes.items()}
                 for a in load(folder.parents[1] / "service_eligibility.json")["approvals"]
                 if matches(a, dataset, run_id)]
    pipe = report_path(root, dataset, run_id)
    if pipe.is_file():
        evidence.append(file_entry(pipe, root))
    return dict(run_id=run_id, manifest=manifest, files=files, context=context, evidence=evidence,
                approvals=approvals, warnings=validation.get("unresolved_warnings", []))


def checked_pairs(root, args):
    selected, evidence, comparisons = {}, {}, {}
    for name, (dataset, _, _) in PAIRS.items():
        first_id, repeat_id = getattr(args, name)
        require(first_id != repeat_id, f"Use two distinct run IDs for {name}")
        first, repeat = (inspect_run(root, dataset, run_id) for run_id in (first_id, repeat_id))
        comparisons[name] = check.compare_runs(first, repeat)
        selected[name] = repeat
        for item in (first, repeat):
            for entry in [*item["evidence"], *item["manifest"]["outputs"]]:
                require(evidence.setdefault(entry["path"], entry) == entry, "Selected evidence changed")
        comparisons[name].update(first_run=first_id, repeat_run=repeat_id)
    return selected, evidence, comparisons


def summaries(root, bundles, zip_path, policy_path, building_runs):
    def path(label, name):
        return bundles[label]["files"][name][0]

    for consumer, producer, name in (
        ("sgis81", "region79", "admin_region_master.parquet"),
        ("rent83", "region79", "legal_admin_mapping.parquet"),
        ("rent83", "building82", "building_registry.parquet"),
        ("rent83", "building82", "navigation_building_parcel_mapping.parquet"),
        ("price84", "rent83", "rental_transactions.parquet"),
        ("price84", "region79", "admin_region_master.parquet"),
    ):
        check.verify_dependency(root, bundles[consumer]["manifest"], path(producer, name))
    region, admin = check.region_checks(
        *(path("region79", n) for n in ("admin_region_master.parquet", "legal_region_master.parquet", "legal_admin_mapping.parquet")),
        *(path("sgis81", n) for n in ("sgis_admin_mapping.parquet", "admin_region_boundary.parquet")),
    )
    building, parcel_keys = check.building_and_parcel_checks(
        *(path("building82", n) for n in ("building_registry.parquet", "navigation_buildings.parquet",
                                         "registry_navigation_mapping.parquet", "navigation_building_parcel_mapping.parquet")),
        *(path("rent83", n) for n in ("parcels.parquet", "parcel_relations.parquet")),
    )
    sources = [e for e in bundles["rent83"]["manifest"]["inputs"]
               if Path(e["path"]).name == "molit_seoul_rent_cleaned.parquet"]
    require(len(sources) == 1, "Expected exactly one #83 rent source")
    verify(root, sources)
    prices = check.price_checks(
        safe(root, sources[0]["path"]), path("rent83", "rental_transactions.parquet"),
        path("price84", "rent_price_samples.parquet"), path("price84", "regional_rent_benchmarks.parquet"),
        parcel_keys, admin,
    )
    with ZipFile(zip_path) as archive:
        preview = check.building_preview(archive, *building_runs, policy_path, admin,
                                         path("building82", "building_registry.parquet"))
    return {"region_boundary": region, "building_parcels": building, "rent_benchmarks": prices,
            "building85": preview}, sources


def handoff_text(result):
    lines = ["# 서울 지역·주거 통합 검증", "", "## 검증 실행과 기능별 승인 상태", ""]
    for name, item in result["upstream"].items():
        approvals = ", ".join(f"{a['feature']}={a['state']}" for a in item["approval"]) or "기록 확인 불가"
        lines.append(f"- {name} {item['run_id']} · 승인 {approvals}")
        lines.extend(f"  - {message}" for message in item["warnings"])
    preview = result["checks"]["building85"]
    lines.extend(["", "## #85", "", f"- 출력 대사 {preview['output_validation']}",
                  f"- 정책 {preview['policy_status']}, 검토 패키지 {preview['review_package_status']}",
                  "", "## 인계 확인 범위", "", "- DH-039 행정동 경계 판본과 좌표 배정 규칙",
                  "- DH-040/041 신규 실월세의 보증금·월세 쌍, 전세 및 제외 사유",
                  "- DH-061 행안부·SGIS 코드 관계와 용신동 분리 근거",
                  "- 담당자 수신·동의, 독립 검토, 정식 승격은 이 실행으로 수행하지 않음"])
    return "\n".join(lines) + "\n"


def run(args, run_id, root=DATA):
    root = root.resolve()
    folder = root / "validation" / DATASET / "handling/runs" / run_id
    pipeline_file = report_path(root, DATASET, run_id)
    pipeline = dict(dataset_id=DATASET, run_id=run_id, status="RUNNING", started_at=now_kst(), stages=[])
    with lock(pipeline_file.parents[2]):
        require(not folder.exists() and not pipeline_file.exists(), f"Existing verification run: {run_id}")
        write_json_atomic(pipeline_file, pipeline)
        try:
            test_file = root / "tests/test_region_housing_validation.py"
            if args.run_tests:
                tested = subprocess.run([sys.executable, "-m", "pytest", "-q", str(test_file)], cwd=root.parent, check=False)
                require(tested.returncode == 0, "Integration tests failed")
            bundles, evidence, comparisons = checked_pairs(root, args)
            zip_path, policy_path = (safe(root, path) for path in (args.building_zip, args.building_policy))
            for path in (zip_path, policy_path):
                entry = file_entry(path, root)
                evidence[entry["path"]] = entry
            checks, sources = summaries(root, bundles, zip_path, policy_path, tuple(map(token, args.building85)))
            for entry in sources:
                evidence[entry["path"]] = entry
            entries = [evidence[k] for k in sorted(evidence)]
            verify(root, entries)
            context = dict(git_commit=git_commit(root.parent), python=platform.python_version(), pyarrow=pa.__version__,
                           implementation=[file_entry(Path(path).resolve(), root)
                                           for path in (__file__, check.__file__, test_file)])
            result = dict(checks=checks, upstream_reproduction=comparisons, upstream={
                name: {"run_id": data["run_id"], "approval": data["approvals"], "warnings": data["warnings"]}
                for name, data in bundles.items()
            }, tests="PASS" if args.run_tests else "NOT_RUN", independent_review="NOT_RUN",
                          handoff_confirmation="NOT_RUN", promotion="NOT_RUN")
            if args.previous_run:
                previous = folder.parent / token(args.previous_run)
                require(args.previous_run != run_id, "Use a separate comparison run")
                prior = read_json(previous / "manifest.json")
                require(prior["inputs"] == entries and read_json(previous / "run_context.json") == context,
                        "Verification input, code or environment changed")
                verify(root, prior["outputs"])
                require(read_json(previous / "integration_results.json") == result, "Integrated verification differs")
            folder.mkdir(parents=True)
            output = folder / "integration_results.json"
            note = folder / "handling_report.md"
            write_json_atomic(output, result)
            note.write_text(handoff_text(result), encoding="utf-8")
            write_json_atomic(folder / "run_context.json", context)
            if args.previous_run:
                require(all(file_entry(folder / name, root)["sha256"] == file_entry(previous / name, root)["sha256"]
                            for name in ("integration_results.json", "handling_report.md")),
                        "Integrated verification output hash differs")
            write_json_atomic(folder / "validation_report.json", {
                "run_id": run_id, "status": "PASS", "pytest_status": result["tests"],
                "reproducibility": "PASS" if args.previous_run else "NOT_RUN",
                "independent_review": result["independent_review"], "promotion": result["promotion"],
            })
            write_json_atomic(folder / "manifest.json", {
                "dataset_id": DATASET, "run_id": run_id, "inputs": entries,
                "outputs": [file_entry(path, root) for path in (output, note)],
            })
            pipeline["stages"].append(dict(stage="validate", status="PASS"))
            pipeline["status"] = "VERIFICATION_COMPLETE"
        except Exception as exc:
            pipeline.update(status="FAILED", error_type=type(exc).__name__)
            raise
        finally:
            pipeline["finished_at"] = now_kst()
            write_json_atomic(pipeline_file, pipeline)
    return pipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name, (_, first, repeat) in PAIRS.items():
        parser.add_argument(f"--{name}", nargs=2, metavar=("FIRST", "REPEAT"), default=(first, repeat))
    parser.add_argument("--building-zip", default=ZIP_DEFAULT, help="ZIP path relative to data/")
    parser.add_argument("--building-policy", default="configs/building_composition_age.json")
    parser.add_argument("--building85", nargs=2, metavar=("FIRST", "REPEAT"), default=BUILDING85)
    parser.add_argument("--run-id")
    parser.add_argument("--previous-run")
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args()
    run_id = token(args.run_id or new_run_id())
    result = run(args, run_id)
    print(f"{DATASET} {run_id}: {result['status']}")


if __name__ == "__main__":
    main()
