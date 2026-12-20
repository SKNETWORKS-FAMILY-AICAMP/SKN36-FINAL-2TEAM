"""생활비 기준값 핸들링 실행기 (Issue #89).

MDIS 제한 폴더(root)의 청년 삶 실태조사 전처리 결과를 읽어, 같은 root 안에 staging 출력과 관리 산출물을 만든다.
원자료·개인 단위 자료·집계 금액·lineage·관리 산출물은 root 밖으로 나가지 않는다.
콘솔에는 건수와 상태만 출력하고 금액은 출력하지 않는다. 승인 전환·promote·rollback은 하지 않는다.

    python -m data.handling.living.run_living_expenses_handling --root C:/FHI_restricted/mdis --actor <name>
"""
import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from data.common.manifest import (
    LATEST_SUCCESS, file_entry, git_commit, new_run_id, now_kst, read_json, sha256_file, write_json_atomic,
)
from data.common.promotion import digest, require, safe, staging, token
from data.common.validation import check_files, validate_rows
from data.handling.living import handle_living_expenses as living
from data.handling.restricted_storage import approved_root, sync_problems
from data.handling.run_checks import compare_with_previous
from data.preprocessing.prevention_living_common import load_pointer, validate_manifest_files

REPO_DATA = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_DATA / "configs" / "living_expenses.yaml"
BENCHMARKS = "living_expense_benchmarks.parquet"
DISTRIBUTION = "living_expense_distribution.parquet"

S, I, F, B = pa.string(), pa.int64(), pa.float64(), pa.bool_()
BENCHMARK_SCHEMA = pa.schema([
    ("handled_record_id", S), ("population_id", S), ("population_label", S), ("population_role", S),
    ("population_filter", S), ("measure_id", S), ("measure_label", S), ("measure_formula", S), ("measure_role", S),
    ("weight_type", S), ("weight_role", S), ("n_population", I), ("n_valid", I), ("excluded_missing_value", I),
    ("excluded_negative_derived", I), ("excluded_invalid_weight", I), ("zero_value_count", I),
    ("items_exceed_total_count", I), ("duplicate_group_row_count", I), ("kish_n_eff", F),
    ("weighted_mean_krw", I), ("p25_krw", I), ("weighted_median_krw", I), ("p75_krw", I),
    ("items_exceed_total_impact_ratio", F), ("items_exceed_total_impact_status", S), ("unit", S), ("quantile_method", S), ("rounding_rule", S),
    ("source_dataset_id", S), ("source_run_id", S), ("survey_year", I), ("reference_year", I),
    ("expense_period", S), ("cpi_adjustment", S), ("calculation_version", S), ("disclosure_status", S),
    ("disclosure_rule_source", S), ("rse_status", S), ("official_basis_status", S), ("final_basis_status", S),
    ("service_status", S), ("service_eligible", B),
])
DISTRIBUTION_SCHEMA = pa.schema([
    ("handled_record_id", S), ("benchmark_handled_record_id", S), ("population_id", S), ("measure_id", S),
    ("weight_type", S), ("percentile", I), ("value_krw", I), ("n_valid", I), ("unit", S), ("quantile_method", S),
    ("calculation_version", S), ("disclosure_status", S), ("service_status", S), ("service_eligible", B),
])
IMPACT_STATUSES = {"COMPUTED", "NOT_APPLICABLE_NO_FLAGGED_ROWS", "NOT_COMPUTED_REMAINING_N_BELOW_THRESHOLD",
                   "NOT_COMPUTED_ZERO_BASE_MEAN", "NOT_COMPUTED_SUPPRESSED"}
DISCLOSURE = {"SUPPRESSED_SMALL_N", "INTERNAL_COMPARISON_ONLY", "REFERENCE_CANDIDATE", "INTERNAL_ONLY_BELOW_THRESHOLD"}


def load_config(path=CONFIG_PATH):
    cfg = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    token(cfg["dataset_id"])
    return cfg


def restricted_root(path, approved):
    """설정에 등록된 레포 밖·비동기화 제한 root만 허용한다."""
    return approved_root(path, approved, REPO_DATA.resolve().parent)


def prepare_input(root, cfg):
    spec = cfg["input"]
    base_rel = Path(spec["base_dir"])
    base = safe(root, base_rel.as_posix())
    require(spec["pointer"] == LATEST_SUCCESS, "latest_success.json만 사용")
    manifest = load_pointer(base, spec["pointer"])
    require(manifest is not None, "전처리 성공 포인터를 읽을 수 없음")
    require(manifest.get("sharing_status") == "restricted", "제한 공유 상태가 아닌 입력")
    validate_manifest_files(base, manifest["files"])
    expected = spec["expected_source"]
    survey = manifest.get("survey") or {}
    require(manifest.get("dataset_id") == expected["dataset_id"] and manifest.get("source_id") == expected["source_id"],
            "입력이 2024 청년 삶 실태조사 전처리 결과가 아님")
    require(survey.get("survey_year") == expected["survey_year"]
            and survey.get("reference_year") == expected["reference_year"],
            "조사연도(2024)·지출 기준연도(2023) 불일치")
    run = token(manifest["run_id"])
    run_rel = base_rel / "runs" / run
    data_rel = (run_rel / spec["file"]).as_posix()
    require(sha256_file(safe(root, data_rel)) == manifest["data_file_sha256"][spec["file"]], "입력 해시 불일치")
    evidence = [(run_rel / n).as_posix() for n in spec["evidence"]]
    for rel in evidence:
        require(safe(root, rel).is_file(), f"입력 근거 없음: {rel}")
    return manifest, data_rel, evidence


def validate_outputs(benchmarks, distribution, cfg, n_expected):
    bids = {(b["handled_record_id"],) for b in benchmarks}
    pops = {p["id"] for p in cfg["populations"]}
    measures = {m["id"] for m in cfg["measures"]}
    weights = {w["field"] for w in cfg["weights"]}
    flags = {"service_eligible": {False}, "service_status": {cfg["service_status"]}}
    results = {
        BENCHMARKS: validate_rows(
            benchmarks, primary_key=("population_id", "measure_id", "weight_type"), expected_count=n_expected,
            not_null=("handled_record_id", "population_id", "measure_id", "weight_type", "n_population", "n_valid",
                      "kish_n_eff", "disclosure_status", "service_status", "service_eligible",
                      "official_basis_status", "items_exceed_total_impact_status", "source_run_id"),
            types={"service_eligible": bool},
            allowed={"population_id": pops, "measure_id": measures, "weight_type": weights,
                     "disclosure_status": DISCLOSURE, "cpi_adjustment": {"NONE"},
                     "items_exceed_total_impact_status": IMPACT_STATUSES,
                     "official_basis_status": {cfg["official_basis_status"]}, **flags},
            ranges={"n_valid": (0, 10**7), "n_population": (0, 10**7)},
        ),
        DISTRIBUTION: validate_rows(
            distribution, primary_key=("benchmark_handled_record_id", "percentile"),
            not_null=("handled_record_id", "benchmark_handled_record_id", "percentile", "value_krw",
                      "service_status", "service_eligible", "disclosure_status"),
            types={"service_eligible": bool},
            references={("benchmark_handled_record_id",): bids},
            allowed={"disclosure_status": {"INTERNAL_DISTRIBUTION_ONLY"}, **flags},
            ranges={"percentile": (1, 99)}, expected_count=len(distribution) if distribution else 0,
        ),
    }
    # 억제 규칙·통계 일관성 (금액은 검사하지 않고 존재 여부만 본다)
    bad = 0
    for b in benchmarks:
        stats = [b["weighted_mean_krw"], b["p25_krw"], b["weighted_median_krw"], b["p75_krw"]]
        if b["disclosure_status"] == "SUPPRESSED_SMALL_N":
            bad += any(v is not None for v in stats) or b["n_valid"] >= cfg["disclosure"]["suppress_below_n"]
        else:
            bad += any(v is None for v in stats) or not (b["p25_krw"] <= b["weighted_median_krw"] <= b["p75_krw"])
        bad += b["n_valid"] + b["excluded_missing_value"] + b["excluded_negative_derived"] \
            + b["excluded_invalid_weight"] != b["n_population"]
    if bad:
        results[BENCHMARKS]["status"] = "FAIL"
        results[BENCHMARKS]["errors"]["consistency"] = bad
    return results


def build_run(args, root, run, cfg):
    from data.common.metadata import generate_metadata
    from data.common.pipeline import report_path

    dataset = cfg["dataset_id"]
    require(not sync_problems(root), "동기화·공유 경로로 보여 중단")
    stage_rel = staging(dataset, run)
    stage = safe(root, stage_rel.as_posix())
    management = root / "validation" / dataset / "handling" / "runs" / run
    pipeline_path = report_path(root, dataset, run)
    require(not any(p.exists() for p in (stage, management, pipeline_path)), f"Run already exists: {run}")
    pipeline = {"dataset_id": dataset, "run_id": run, "status": "RUNNING", "started_at": now_kst(), "stages": []}
    write_json_atomic(pipeline_path, pipeline)
    try:
        manifest, data_rel, evidence = prepare_input(root, cfg)
        input_entries = [file_entry(safe(root, p), root) for p in (data_rel, *evidence)]
        rows = pq.ParquetFile(safe(root, data_rel)).read().to_pylist()
        require(len(rows) == manifest["output_record_counts"][cfg["input"]["file"]], "입력 레코드 수 불일치")
        pipeline["stages"].append({"stage": "prepare_inputs", "status": "PASS"})

        survey = manifest["survey"]
        source = {"dataset_id": manifest["dataset_id"], "run_id": manifest["run_id"],
                  "survey_year": survey["survey_year"], "reference_year": survey["reference_year"],
                  "expense_period": survey["expense_period"]}
        require(manifest["amount_unit"]["multiplier"] == 10000 and manifest["amount_unit"]["normalized_unit"] == "KRW",
                "금액 단위 근거 불일치")
        # 19~34세 모집단 근거: 전처리 설정의 연령 코드표와 실제 코드값을 확인한다
        survey_cfg_path = REPO_DATA / cfg["input"]["survey_config"]
        survey_cfg = yaml.safe_load(survey_cfg_path.read_text(encoding="utf-8"))
        age_codes = cfg["input"]["expected_source"]["age_group_codes"]
        require(survey_cfg["codes"]["age_group"] == age_codes, "전처리 설정의 연령 코드표가 19~34세 정의와 다름")
        require({r["age_group_code"] for r in rows} <= set(age_codes), "정의되지 않은 연령 코드가 있음")
        benchmarks, distribution, lineage, summary = living.compute(rows, cfg, source)
        summary["age_group_basis"] = {"codes": age_codes, "source": cfg["input"]["survey_config"],
                                      "rows_outside_codes": 0}
        n_expected = len(cfg["populations"]) * len(cfg["measures"]) * len(cfg["weights"])
        results = validate_outputs(benchmarks, distribution, cfg, n_expected)
        require(all(r["status"] == "PASS" for r in results.values()),
                f"Output validation failed: { {n: r['errors'] for n, r in results.items() if r['errors']} }")

        reproduction = living.official_reproduction(rows, survey_cfg, [w["field"] for w in cfg["weights"]])
        comparison = living.weight_comparison(benchmarks)
        pipeline["stages"].append({"stage": "handle", "status": "PASS"})

        implementation = [file_entry(Path(m.__file__).resolve(), Path(m.__file__).resolve().parent)
                          for m in (sys.modules[__name__], living)]
        context = {
            "dataset_id": dataset, "run_id": run, "git_commit": git_commit(REPO_DATA.parent),
            "python_version": platform.python_version(), "pyarrow_version": pa.__version__,
            "pyyaml_version": yaml.__version__,
            "handling_version": cfg["handling_version"], "calculation_version": cfg["calculation_version"],
            "config_sha256": sha256_file(args.config), "survey_config_sha256": sha256_file(survey_cfg_path),
            "implementation": implementation,
            "source_preprocessing_run_id": manifest["run_id"],
            "service_status": cfg["service_status"],
            "official_basis_status": cfg["official_basis_status"],
        }
        if args.previous_run:
            previous = root / "validation" / dataset / "handling" / "runs" / token(args.previous_run)
            prior = read_json(previous / "manifest.json")
            prior_context = read_json(previous / "run_context.json")
            require(args.previous_run != run and prior["inputs"] == input_entries
                    and all(prior_context[k] == context[k] for k in (
                        "implementation", "python_version", "pyarrow_version", "config_sha256",
                        "survey_config_sha256", "handling_version", "calculation_version")),
                    "Previous run has different evidence, code, environment, or configuration")

        test_status = "NOT_RUN"
        if args.run_tests:
            ret = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                  "data/tests/test_living_expenses_handling.py"], cwd=REPO_DATA.parent, check=False)
            test_status = "PASS" if ret.returncode == 0 else "FAIL"

        stage.mkdir(parents=True, exist_ok=False)
        tables = {BENCHMARKS: pa.Table.from_pylist(benchmarks, schema=BENCHMARK_SCHEMA),
                  DISTRIBUTION: pa.Table.from_pylist(distribution, schema=DISTRIBUTION_SCHEMA)}
        ids = {data_rel: "record_id"}
        for name, table in tables.items():
            pq.write_table(table, stage / name, compression="zstd")
            require(pq.ParquetFile(stage / name).read().equals(table), f"Parquet round trip failed: {name}")
            ids[(stage_rel / name).as_posix()] = "handled_record_id"
        relations = []
        for out, rid, source_id, kind in lineage:
            src = (stage_rel / BENCHMARKS).as_posix() if out == DISTRIBUTION else data_rel
            out_path = (stage_rel / out).as_posix()
            relations.append(dict(output_file=out_path, handled_record_id=rid, input_file=src,
                                  input_record_id=source_id, relation_type=kind,
                                  lineage_id=digest([out_path, rid, src, source_id, kind])))

        require(check_files(root, input_entries), "Input evidence changed during handling")
        warnings = [
            "서비스 사용 차단: MDIS 이용조건 확인 전 (BLOCKED_PENDING_MDIS_TERMS).",
            "공식 기준 미확정: 결과보고서의 가중치 종류를 공식 문서로 확정하지 못했습니다.",
            "설계 기반 RSE를 계산할 수 없어 근사값으로 대체하지 않았습니다.",
            "공개 억제 규칙(n<10 미제공, n·n_eff≥30 참고 후보)은 프로젝트 내부 잠정 규칙입니다.",
            "전국/서울 최종 기준은 정해지지 않았습니다.",
        ]
        report = generate_metadata(
            dataset, run, [e["path"] for e in input_entries], list(tables), id_columns=ids, relations=relations,
            results=results, features={"INTERNAL_REVIEW_living_expense_benchmark": list(tables)},
            actor=args.actor, previous_run=args.previous_run, pytest_status=test_status,
            warnings=warnings, root=root,
            definitions=[(m["id"], f"{m['label']} = {m['formula']}", m["role"]) for m in cfg["measures"]] + [
                ("kish_n_eff", "(Σw)² / Σw²", "가중치 쏠림에 따른 유효 표본 크기"),
                ("disclosure_status", "n<10 억제, n·n_eff≥30 참고 후보 (내부 잠정 규칙)", "소표본 보호"),
            ],
        )
        write_json_atomic(management / "run_context.json", context)
        write_json_atomic(management / "living_expenses_summary.json", {
            **summary,
            "official_table_reproduction": reproduction,
            "official_table_reproduction_note": "전체/서울 표에 한정된 대조. 공식 기준 확정 근거가 아님.",
            "weight_comparison_relative": comparison,
            "disclosure_counts": {s: sum(b["disclosure_status"] == s for b in benchmarks) for s in sorted(DISCLOSURE)},
        })
        if args.previous_run:
            check = compare_with_previous(root, dataset, args.previous_run, run)
            write_json_atomic(management / "reproducibility_check.json", check)
            pipeline["reproducibility_check"] = {k: check[k] for k in ("manifest_hashes_verified", "data_files", "lineage")}
        pipeline["stages"].append({"stage": "validate_metadata", "status": report["status"]})
        if report["status"] == "FAIL":
            pipeline["status"] = "FAILED"
        elif (test_status == report["reproducibility"] == "PASS"
              and pipeline.get("reproducibility_check", {}).get("lineage") == "PASS"):
            pipeline["status"] = "PENDING_APPROVAL"  # 승인 대기 표시일 뿐 승인 전환이 아님
        else:
            pipeline["status"] = "PENDING_VALIDATION"
        pipeline["summary"] = {"benchmarks": len(benchmarks), "distribution": len(distribution),
                               "lineage_edges": len(relations)}
        return pipeline
    except Exception as exc:
        pipeline["status"] = "FAILED"
        pipeline["error_type"] = type(exc).__name__
        raise
    finally:
        pipeline["finished_at"] = now_kst()
        write_json_atomic(pipeline_path, pipeline)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", required=True, type=Path, help="MDIS 제한 root (레포 밖)")
    parser.add_argument("--actor", required=True)
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--previous-run")
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    root = restricted_root(args.root, cfg["approved_restricted_roots"])
    run = token(args.run_id or new_run_id())
    report = build_run(args, root, run, cfg)
    print(f"{cfg['dataset_id']} {run}: {report['status']}")  # 금액은 출력하지 않는다
    print(json.dumps(report["summary"]))
    if report.get("reproducibility_check"):
        print("reproducibility:", json.dumps(report["reproducibility_check"]))
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
