"""Build the issue #79 Seoul region dataset in staging from explicit input editions."""

import argparse
import platform
import subprocess
import sys
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import file_entry, git_commit, new_run_id, now_kst, read_json, write_json_atomic
from data.common.promotion import DATA, digest, require, safe, staging, token
from data.common.validation import check_files, validate_rows
from data.integration import map_legal_admin_dongs as mapping


DATASET = "region_master"
HANDLING_VERSION = "1.0.0"
MAPPING_DATE = date(2026, 10, 30)
EDITION = "20261026"
ADMIN_OUTPUT = "admin_region_master.parquet"
LEGAL_OUTPUT = "legal_region_master.parquet"
MAPPING_OUTPUT = "legal_admin_mapping.parquet"
LEVELS = {"SIDO", "SIGUNGU", "EUP_MYEON_DONG", "RI"}
MAPPING_SCHEMA = pa.schema([
    *(pa.field(name, pa.string(), nullable=False) for name in (
        "handled_record_id", "admin_dong_id", "legal_dong_code", "admin_region_code_version",
        "legal_region_code_version", "source_edition", "source_file_name", "source_version",
        "source_locator", "mapping_method", "mapping_status",
    )),
    *(pa.field(name, pa.int64(), nullable=False) for name in (
        "source_row_number", "official_admin_row_number", "official_legal_row_number",
    )),
    pa.field("reference_date", pa.date32(), nullable=False),
    pa.field("relation_created_date", pa.date32(), nullable=False),
    pa.field("relation_abolished_date", pa.date32()),
    pa.field("effective_from", pa.date32()),
    pa.field("effective_to", pa.date32()),
])


def build_master(table, key, system):
    rows = table.to_pylist()
    columns = (key, "region_code_version", "reference_date", "record_id", "region_level",
               "region_code_system", "sigungu_code", "sido_code", "created_date", "quality_status")
    result = validate_rows(
        rows, required=columns, not_null=[c for c in columns if c != "sigungu_code"],
        types={key: str, "record_id": str, "region_code_version": str},
        primary_key=(key, "region_code_version"),
        allowed={"region_code_system": {system}, "region_level": LEVELS, "quality_status": {"PASS", "WARNING"}},
        dates=("reference_date", "created_date"), periods=(("created_date", "reference_date"),),
    )
    require(result["status"] == "PASS", f"Invalid {key} master input: {result['errors']}")
    require(len({row["record_id"] for row in rows}) == len(rows), f"Duplicate {key} input record_id")
    require(len({row["reference_date"] for row in rows}) == 1, f"Mixed {key} reference dates")
    for row in rows:
        code, level = row[key], row["region_level"]
        require(mapping.CODE.fullmatch(code) and code.startswith("11") and row["sido_code"] == "11",
                f"Invalid Seoul {key}: {code}")
        require(row["region_code_version"] == row["reference_date"].isoformat(), f"Version mismatch: {code}")
        require(level == "SIDO" or row["sigungu_code"] == code[:5], f"District mismatch: {code}")
        if key == "admin_dong_id":
            end = row.get("abolished_date")
            require(level == "EUP_MYEON_DONG" and (end is None or end > row["reference_date"]),
                    f"Inactive or unsupported administrative code: {code}")

    master = table.append_column(pa.field("handled_record_id", pa.string(), nullable=False), pa.array(
        [digest([system, row[key], row["region_code_version"]]) for row in rows], type=pa.string(),
    )).append_column(pa.field("handling_version", pa.string(), nullable=False),
                     pa.array([HANDLING_VERSION] * len(rows)))
    return master.sort_by([(key, "ascending"), ("region_code_version", "ascending")]), result


def read_master_input(path, evidence):
    manifest, schema, report = [read_json(p) for p in evidence]
    require(manifest["run_id"] == report["run_id"], f"Preprocessing run mismatch: {path.name}")
    table = pq.ParquetFile(path).read()
    declared = schema.get("fields", schema.get("columns"))
    require([(f["name"], f["type"], f["nullable"]) for f in declared] ==
            [(f.name, str(f.type), f.nullable) for f in table.schema],
            f"Preprocessing schema mismatch: {path.name}")
    require(len(table) == manifest["records"] == report.get("accepted_rows", report.get("accepted")),
            f"Preprocessing count mismatch: {path.name}")
    declared_hash = manifest.get("artifacts", {}).get(path.name, {}).get("sha256")
    if declared_hash:
        require(file_entry(path, path.parent)["sha256"] == declared_hash, f"Preprocessing hash mismatch: {path.name}")
    return table, manifest


def input_path(root, supplied, directory, pattern):
    if supplied is not None:
        relative = supplied.resolve().relative_to(root).as_posix()
        return safe(root, relative)
    matches = sorted((root / directory).glob(pattern))
    require(len(matches) == 1, f"Expected one {pattern} in {directory}; found {len(matches)}. Specify the input path.")
    return matches[0]


def build_run(args, root, run):
    # Load the optional XLSX dependency before writing any data output.
    from data.common.metadata import generate_metadata
    from data.common.pipeline import report_path

    stage = safe(root, staging(DATASET, run).as_posix())
    management = root / "validation" / DATASET / "handling" / "runs" / run
    pipeline_path = report_path(root, DATASET, run)
    require(not any(p.exists() for p in (stage, management, pipeline_path)), f"Run already exists: {run}")
    pipeline = {"dataset_id": DATASET, "run_id": run, "status": "RUNNING", "started_at": now_kst(), "stages": []}
    write_json_atomic(pipeline_path, pipeline)
    try:
        paths = {
            ADMIN_OUTPUT: input_path(root, args.admin, "storage/interim/region", "*/mois_seoul_admin_dong_cleaned.parquet"),
            LEGAL_OUTPUT: input_path(root, args.legal, "storage/interim/region", "*/molit_seoul_legal_dong_cleaned.parquet"),
        }
        nav = input_path(root, args.navigation, "storage/interim/housing", "*/juso_seoul_navigation_building_cleaned.parquet")
        sidecars = {name: [p.with_name(f) for f in ("manifest.json", "schema.json", "validation_report.json")]
                    for name, p in paths.items()}
        official = {k: root / "storage" / "raw" / f"{name}.{EDITION}"
                    for k, name in (("mix", "KIKmix"), ("H", "KIKcd_H"), ("B", "KIKcd_B"))}
        missing = [p.name for p in official.values() if not p.is_file()]
        evidence = [nav, *paths.values(), *(p for group in sidecars.values() for p in group)]
        if not missing:
            evidence.extend(official.values())
        input_entries = [file_entry(p, root) for p in evidence]
        input_hashes = {entry["path"]: entry["sha256"] for entry in input_entries}

        tables, results, inputs = {}, {}, {}
        for name, key, system in ((ADMIN_OUTPUT, "admin_dong_id", "MOIS_ADMIN_DONG"),
                                  (LEGAL_OUTPUT, "legal_dong_code", "MOLIT_LEGAL_DONG")):
            source, manifest = read_master_input(paths[name], sidecars[name])
            tables[name], results[name] = build_master(source, key, system)
            inputs[name] = {row[key]: row for row in source.to_pylist()}
            if name == ADMIN_OUTPUT:
                admin_manifest = manifest

        admins, legals = inputs[ADMIN_OUTPUT], inputs[LEGAL_OUTPUT]
        mappings = []
        warnings = []
        if missing:
            audit = {"status": "BLOCKED", "missing_official_files": missing}
            warnings.append("Official crosswalk not run; missing inputs: " + ", ".join(missing))
        else:
            h_sha = input_hashes[official["H"].relative_to(root).as_posix()]
            expected_h = admin_manifest.get("sources", {}).get("national_txt", {}).get("sha256")
            require(expected_h and h_sha == expected_h, "Official H file differs from preprocessing evidence")
            mappings, audit = mapping.build_crosswalk(
                official["mix"], official["H"], official["B"], admins, legals, as_of=MAPPING_DATE,
                edition=EDITION, source_sha256=input_hashes[official["mix"].relative_to(root).as_posix()],
            )
            if mappings:
                results[MAPPING_OUTPUT] = validate_rows(
                    mappings, primary_key=("admin_dong_id", "legal_dong_code", "source_edition"),
                    references={("admin_dong_id",): {(code,) for code in admins},
                                ("legal_dong_code",): {(code,) for code in legals}},
                    allowed={"mapping_status": {"MATCHED"}}, expected_count=audit["dispositions"]["MATCHED"],
                )
                require(results[MAPPING_OUTPUT]["status"] == "PASS", "Invalid crosswalk output")
                tables[MAPPING_OUTPUT] = pa.Table.from_pylist(mappings, schema=MAPPING_SCHEMA)
                warnings.append("Crosswalk is verified for the snapshot date only; legal effective dates are unconfirmed.")
            if audit["unverified_relations"] or not mappings:
                warnings.append("Unverified or missing official relations; see region_mapping_report.json.")
            coverage_gap = any(audit[k]["unmatched_codes"] for k in ("admin_coverage", "legal_coverage"))
            if coverage_gap:
                warnings.append("Some master codes have no verified official relation; see region_mapping_report.json.")
            audit["status"] = "PASS"
            if not mappings:
                audit["status"] = "BLOCKED"
            elif audit["unverified_relations"] or coverage_gap:
                audit["status"] = "WARNING"
        audit["reference_date"] = MAPPING_DATE.isoformat()
        audit["official_edition"] = EDITION
        audit["navigation"] = mapping.audit_observed_pairs(pq.ParquetFile(nav), admins, legals, mappings)
        if audit["navigation"]["district_conflict_rows"]:
            warnings.append("Navigation district conflicts were recorded as comparison evidence only.")

        context = {
            "dataset_id": DATASET, "run_id": run, "git_commit": git_commit(root.parent),
            "python_version": platform.python_version(), "pyarrow_version": pa.__version__,
            "official_edition": EDITION, "mapping_reference_date": MAPPING_DATE.isoformat(),
            "implementation": [file_entry(Path(p).resolve(), root) for p in (__file__, mapping.__file__)],
        }
        if args.previous_run:
            previous = root / "validation" / DATASET / "handling" / "runs" / token(args.previous_run)
            prior = read_json(previous / "manifest.json")
            prior_context = read_json(previous / "run_context.json")
            require(args.previous_run != run and prior["inputs"] == input_entries
                    and {Path(p["path"]).name for p in prior["outputs"]} == set(tables) | {"lineage.parquet"}
                    and all(prior_context[k] == context[k] for k in (
                        "implementation", "python_version", "pyarrow_version", "official_edition", "mapping_reference_date",
                    )), "Previous run has different evidence, code, environment, or output files")

        test_status = "NOT_RUN"
        if args.run_tests:
            ret = subprocess.run([sys.executable, "-m", "pytest", "-q", str(root / "tests/test_region_master.py")],
                                 cwd=root.parent, check=False)
            test_status = "PASS" if ret.returncode == 0 else "FAIL"

        stage.mkdir(parents=True, exist_ok=False)
        ids, relations = {}, []

        def edge(name, record_id, source, input_id, relation_type):
            relations.append(dict(output_file=(staging(DATASET, run) / name).as_posix(),
                                  handled_record_id=record_id, input_file=source.relative_to(root).as_posix(),
                                  input_record_id=input_id, relation_type=relation_type,
                                  lineage_id=digest([name, record_id])))

        for name, table in tables.items():
            path = stage / name
            pq.write_table(table, path, compression="zstd")
            require(pq.ParquetFile(path).read().equals(table), f"Parquet round trip failed: {name}")
            ids[path.relative_to(root).as_posix()] = "handled_record_id"
            if name in paths:
                ids[paths[name].relative_to(root).as_posix()] = "record_id"
                for row in table.select(["record_id", "handled_record_id"]).to_pylist():
                    edge(name, row["handled_record_id"], paths[name], row["record_id"], "SOURCE_RECORD")
        for row in mappings:
            rid = row["handled_record_id"]
            edge(MAPPING_OUTPUT, rid, paths[ADMIN_OUTPUT], admins[row["admin_dong_id"]]["record_id"], "ADMIN_MASTER")
            edge(MAPPING_OUTPUT, rid, paths[LEGAL_OUTPUT], legals[row["legal_dong_code"]]["record_id"], "LEGAL_MASTER")
            for source in official.values():
                edge(MAPPING_OUTPUT, rid, source, None, "PROJECT_DEFINITION")

        require(check_files(root, input_entries), "Input evidence changed during handling")
        features = {"UI-007": [ADMIN_OUTPUT, LEGAL_OUTPUT]}
        if MAPPING_OUTPUT in tables:
            features["DH-009"] = [ADMIN_OUTPUT, LEGAL_OUTPUT, MAPPING_OUTPUT]
        pipeline["stages"].append({"stage": "handle", "status": "PASS"})
        report = generate_metadata(
            DATASET, run, [e["path"] for e in input_entries], list(tables), id_columns=ids, relations=relations,
            results=results, features=features, actor=args.actor, previous_run=args.previous_run,
            pytest_status=test_status, warnings=warnings, root=root,
            definitions=[("handled_record_id", "코드·판본 또는 관계의 결정적 식별자", "추적성"),
                         ("reference_date", "원천 스냅샷 기준일과 효력일을 구분", "시점 검증")],
        )
        write_json_atomic(management / "region_mapping_report.json", audit)
        write_json_atomic(management / "run_context.json", context)
        pipeline["stages"].append({"stage": "validate_metadata", "status": report["status"]})
        pipeline["blocked_dependencies"] = (["legal_admin_mapping"] if audit["status"] == "BLOCKED" else [])
        if report["status"] == "FAIL":
            pipeline["status"] = "FAILED"
        elif pipeline["blocked_dependencies"]:
            pipeline["status"] = "BLOCKED"
        elif test_status == report["reproducibility"] == "PASS":
            pipeline["status"] = "PENDING_APPROVAL"
        else:
            pipeline["status"] = "PENDING_VALIDATION"
        return pipeline
    except Exception as exc:
        pipeline["status"] = "FAILED"
        pipeline["error_type"] = type(exc).__name__
        raise
    finally:
        pipeline["finished_at"] = now_kst()
        write_json_atomic(pipeline_path, pipeline)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", required=True, help="검토 대기 기록을 만드는 실행자")
    parser.add_argument("--admin", type=Path, help="행정동 전처리 Parquet")
    parser.add_argument("--legal", type=Path, help="법정동 전처리 Parquet")
    parser.add_argument("--navigation", type=Path, help="내비게이션 건물 전처리 Parquet")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--previous-run", help="동일 입력·코드·환경의 비교 실행 ID")
    parser.add_argument("--run-tests", action="store_true", help="지역 마스터 pytest를 함께 실행")
    args = parser.parse_args()
    run = token(args.run_id or new_run_id())
    report = build_run(args, DATA, run)
    print(f"{DATASET} {run}: {report['status']}")
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
