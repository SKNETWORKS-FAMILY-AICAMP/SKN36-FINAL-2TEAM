"""Stage the DH-064 SGIS–MOIS mapping and independently verified boundaries."""

import argparse
import json
import platform
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pyproj
import shapely

from data.common.manifest import file_entry, git_commit, new_run_id, now_kst, read_json, write_json_atomic
from data.common.metadata import generate_metadata
from data.common.pipeline import report_path
from data.common.promotion import DATA, digest, require, safe, staging, token
from data.common.validation import check_files, read_records, validate_rows
from data.integration import map_sgis_admin_dongs as mapping
from data.preprocessing.preprocess_seoul_sgis_boundary import geo_column


DATASET = "region_master"
MAPPING_OUTPUT = "sgis_admin_mapping.parquet"
BOUNDARY_OUTPUT = "admin_region_boundary.parquet"
MAPPING_SCHEMA = pa.schema([
    *(pa.field(n, pa.string(), nullable=False) for n in (
        "handled_record_id", "sgis_code", "sgis_code_system", "sgis_code_version", "mapping_method", "mapping_status",
    )),
    *(pa.field(n, pa.string()) for n in (
        "admin_dong_id", "candidate_admin_dong_id", "admin_code_system", "admin_code_version",
        "spatial_reason", "source_locator",
    )),
    pa.field("sgis_reference_date", pa.date32(), nullable=False),
    *(pa.field(n, pa.date32()) for n in ("admin_reference_date", "effective_from", "effective_to")),
    pa.field("overlap_share", pa.float64()),
    pa.field("code_assignment_eligible", pa.bool_(), nullable=False),
])
BOUNDARY_SCHEMA = pa.schema([
    *(pa.field(n, pa.string(), nullable=False) for n in (
        "handled_record_id", "admin_dong_id", "region_code_version", "boundary_version", "geometry_source",
    )),
    pa.field("reference_date", pa.date32(), nullable=False),
    pa.field("geometry", pa.binary(), nullable=False),
    pa.field("mapping_record_ids", pa.list_(pa.field("element", pa.string())), nullable=False),
])


def relative(root, path):
    return path.resolve().relative_to(root).as_posix()


def sgis_input(root, path):
    if path is None:
        matches = sorted((root / "storage/interim/region").glob("*/sgis_seoul_admin_boundary_cleaned.parquet"))
        require(len(matches) == 1, f"Expected one Seoul SGIS preprocessing file; specify --sgis (found {len(matches)})")
        path = matches[0]
    path = safe(root, relative(root, path))
    sidecars = [path.with_name(name) for name in ("manifest.json", "schema.json", "validation_report.json")]
    manifest, schema, report = map(read_json, sidecars)
    table = pq.ParquetFile(path).read()
    require(manifest["run_id"] == report["run_id"] and len(table) == manifest["records"] == report["accepted"],
            "SGIS preprocessing run or record count mismatch")
    require([(c["name"], c["type"], c["nullable"]) for c in schema["columns"]] ==
            [(f.name, str(f.type), f.nullable) for f in table.schema], "SGIS preprocessing schema mismatch")
    return path, table, sidecars


def admin_input(root, path):
    path = safe(root, relative(root, path))
    run = token(path.parent.name)
    require(path == root / staging(DATASET, run) / "admin_region_master.parquet",
            "--admin-master must be the validated #79 staging Parquet")
    folder = root / "validation" / DATASET / "handling" / "runs" / run
    sidecars = [folder / name for name in ("manifest.json", "schema.json", "validation_report.json")]
    manifest, schema, report = map(read_json, sidecars)
    require(manifest["run_id"] == report["run_id"] == run, "Administrative master run mismatch")
    table = pq.ParquetFile(path).read()
    test = report["results"][path.name]
    require(test["status"] == "PASS" and test["records"] == len(table) and report["file_integrity"] == "PASS",
            "Administrative master validation or file integrity was not passed")
    require(file_entry(path, root) in manifest["outputs"], "Administrative master hash mismatch")
    require(schema["files"][path.name] == [dict(column=f.name, type=str(f.type), nullable=f.nullable) for f in table.schema],
            "Administrative master schema mismatch")
    return path, table, sidecars


def validate_outputs(rows, boundaries, sgis, admin):
    result = validate_rows(
        rows, primary_key=("handled_record_id",), not_null=("sgis_code", "mapping_status"),
        references={("sgis_code",): {(code,) for code in sgis},
                    ("admin_dong_id",): {(code,) for code in admin},
                    ("candidate_admin_dong_id",): {(code,) for code in admin}},
        ranges={"overlap_share": (0.0, 1.0)},
        periods=(("effective_from", "effective_to"),),
    )
    require(result["status"] == "PASS", f"Invalid mapping output: {result['errors']}")
    require({r["sgis_code"] for r in rows} == sgis.keys(), "Incomplete SGIS input accounting")
    require(all((r["mapping_status"] == "MATCHED") == (r["admin_dong_id"] is not None) for r in rows),
            "Unverified administrative code entered the mapping")
    results = {MAPPING_OUTPUT: result}
    if boundaries:
        checked = validate_rows(boundaries, primary_key=("admin_dong_id", "region_code_version"),
                                not_null=("handled_record_id", "geometry"),
                                references={("admin_dong_id",): {(code,) for code in admin}})
        require(checked["status"] == "PASS", f"Invalid boundary output: {checked['errors']}")
        results[BOUNDARY_OUTPUT] = checked
    return results


def run_status(report, blockers, *, complete_diagnostics):
    if report["status"] == "FAIL":
        return "FAILED"
    if complete_diagnostics:
        return "DIAGNOSTICS_COMPLETE"
    if blockers:
        return "PENDING_INPUT_VALIDATION"
    return "PENDING_INTEGRATION"


def build_run(args, run, root=DATA):
    root = root.resolve()
    stage = safe(root, staging(DATASET, run).as_posix())
    folder = root / "validation" / DATASET / "handling" / "runs" / run
    pipeline_path = report_path(root, DATASET, run)
    require(not any(p.exists() for p in (stage, folder, pipeline_path)), f"Run already exists: {run}")
    pipeline = {"dataset_id": DATASET, "run_id": run, "status": "RUNNING", "started_at": now_kst(), "stages": []}
    write_json_atomic(pipeline_path, pipeline)
    try:
        sgis_path, sgis_table, sgis_sidecars = sgis_input(root, args.sgis)
        sgis, sgis_id = mapping.index_regions(sgis_table, "sgis_code", "SGIS", polygons=True)
        evidence = [sgis_path, *sgis_sidecars]
        admin, admin_path, admin_id = {}, None, None
        if args.admin_master:
            admin_path, admin_table, admin_sidecars = admin_input(root, args.admin_master)
            admin, admin_id = mapping.index_regions(admin_table, "admin_dong_id", "MOIS_ADMIN_DONG")
            evidence.extend([admin_path, *admin_sidecars])
        require(bool(args.official_mapping) == bool(args.official_source),
                "Provide --official-mapping CSV and --official-source evidence together")
        require(admin or not (args.official_mapping or args.admin_boundaries),
                "Official relations or administrative boundaries require --admin-master")
        official_paths, official = [], {}
        if args.official_mapping:
            csv_path = safe(root, relative(root, args.official_mapping))
            source_path = safe(root, relative(root, args.official_source))
            require(csv_path.suffix.lower() == ".csv" and source_path.is_file() and csv_path != source_path,
                    "Provide a normalized CSV and a separate official source file")
            official_paths = [csv_path, source_path]
            evidence.extend(official_paths)
            official = mapping.official_pairs(read_records(csv_path), sgis, admin)
        admin_boundaries, shape_path, shape_id, boundary_provenance = {}, None, None, None
        if args.admin_boundaries:
            shape_path = safe(root, relative(root, args.admin_boundaries))
            table = pq.ParquetFile(shape_path).read()
            raw_provenance = (table.schema.metadata or {}).get(b"dh064_boundary_provenance")
            if raw_provenance is not None:
                boundary_provenance = json.loads(raw_provenance)
                require(boundary_provenance["status"] == mapping.PROVISIONAL_BOUNDARY_DATE
                        and boundary_provenance["source_observations"]["effective_date"] is None,
                        "Unknown DH-064 boundary provenance")
                source = boundary_provenance["source_zip"]
                source_path = safe(root, source["path"])
                require(file_entry(source_path, root) == source, "Boundary source ZIP differs from GeoParquet provenance")
                evidence.append(source_path)
            admin_boundaries, shape_id = mapping.index_regions(
                table, "admin_dong_id", "MOIS_ADMIN_DONG", polygons=True)
            evidence.append(shape_path)
        require(len(set(evidence)) == len(evidence), "Duplicate input evidence paths")
        entries = [file_entry(p, root) for p in evidence]
        rows, boundaries, audit = mapping.build_mapping(
            sgis, admin, official, admin_boundaries, provisional_boundaries=boundary_provenance is not None)
        if boundary_provenance is not None:
            audit["admin_boundary_source_provenance"] = boundary_provenance
        results = validate_outputs(rows, boundaries, sgis, admin)
        shapes = {r["admin_dong_id"]: r for r in boundaries}
        tables = {MAPPING_OUTPUT: pa.Table.from_pylist(rows, schema=MAPPING_SCHEMA)}
        if boundaries:
            geo = {"version": "1.1.0", "primary_column": "geometry", "columns": {
                "geometry": geo_column(boundaries, "geometry", pyproj.CRS.from_epsg(4326), shapely),
            }}
            tables[BOUNDARY_OUTPUT] = pa.Table.from_pylist(boundaries, schema=BOUNDARY_SCHEMA.with_metadata(
                {b"geo": json.dumps(geo, sort_keys=True).encode("utf-8")}))

        context = {"dataset_id": DATASET, "run_id": run, "git_commit": git_commit(root.parent),
                   "python_version": platform.python_version(), "pyarrow_version": pa.__version__,
                   "shapely_version": shapely.__version__, "pyproj_version": pyproj.__version__,
                   "implementation": [file_entry(Path(p).resolve(), root) for p in (__file__, mapping.__file__)]}
        if args.previous_run:
            previous = root / "validation" / DATASET / "handling" / "runs" / token(args.previous_run)
            prior = read_json(previous / "manifest.json")
            prior_context = read_json(previous / "run_context.json")
            require(args.previous_run != run and prior["inputs"] == entries
                    and {Path(p["path"]).name for p in prior["outputs"]} == set(tables) | {"lineage.parquet"}
                    and all(prior_context.get(k) == context[k] for k in (
                        "implementation", "python_version", "pyarrow_version", "shapely_version", "pyproj_version",
                    )), "Previous run evidence, implementation, environment or outputs differ")

        pytest_status = "NOT_RUN"
        if args.run_tests:
            check = subprocess.run([sys.executable, "-m", "pytest", "-q", str(root / "tests/test_sgis_admin_mapping.py")],
                                   cwd=root.parent, check=False)
            pytest_status = "PASS" if check.returncode == 0 else "FAIL"

        stage.mkdir(parents=True, exist_ok=False)
        ids, lineage = {relative(root, sgis_path): sgis_id}, []
        if admin_path:
            ids[relative(root, admin_path)] = admin_id
        if shape_path:
            ids[relative(root, shape_path)] = shape_id
        for filename, table in tables.items():
            output = stage / filename
            pq.write_table(table, output, compression="zstd")
            require(pq.ParquetFile(output).read().equals(table, check_metadata=True), f"Parquet round trip failed: {filename}")
            ids[relative(root, output)] = "handled_record_id"

        def edge(name, rid, path, source_id, kind):
            lineage.append({"output_file": relative(root, stage / name), "handled_record_id": rid,
                            "input_file": relative(root, path), "input_record_id": source_id,
                            "relation_type": kind, "lineage_id": digest([name, rid])})

        for row in rows:
            s, a, rid = row["sgis_code"], row["admin_dong_id"] or row["candidate_admin_dong_id"], row["handled_record_id"]
            edge(MAPPING_OUTPUT, rid, sgis_path, sgis[s]["source_id"], "SGIS_BOUNDARY")
            if a:
                edge(MAPPING_OUTPUT, rid, admin_path, admin[a]["source_id"], "ADMIN_MASTER")
            if a in admin_boundaries:
                edge(MAPPING_OUTPUT, rid, shape_path, admin_boundaries[a]["source_id"], "ADMIN_BOUNDARY")
            if row["mapping_method"] == "OFFICIAL_CODE_RELATION":
                for path in official_paths:
                    edge(MAPPING_OUTPUT, rid, path, None, "PROJECT_DEFINITION")
        for code, row in shapes.items():
            for rid in row["mapping_record_ids"]:
                edge(BOUNDARY_OUTPUT, row["handled_record_id"], stage / MAPPING_OUTPUT, rid, "VERIFIED_RELATION")
            if code in admin_boundaries:
                edge(BOUNDARY_OUTPUT, row["handled_record_id"], shape_path, admin_boundaries[code]["source_id"],
                     "ADMIN_BOUNDARY")

        blockers = []
        if not admin:
            blockers.append("ADMIN_MASTER")
        if not audit["mapping_rows_by_status"].get("MATCHED"):
            blockers.append("VERIFIED_MAPPING_EVIDENCE")
        if not boundaries or audit["admin_boundary_pending_codes"]:
            blockers.append("ADMIN_BOUNDARY_COVERAGE")
        if boundary_provenance is not None:
            blockers.append("ADMIN_BOUNDARY_EFFECTIVE_DATE_UNVERIFIED")
        warnings = ["DH-064 component run; integrate with #79 before promoting the shared region_master dataset."]
        if blockers:
            warnings.append("Pending inputs or coverage: " + ", ".join(blockers))
        if audit["admin_boundary_overlap_pairs"] or audit["sgis_boundary_overlap_pairs"]:
            warnings.append("Overlapping source polygons are recorded in the mapping report.")
        require(check_files(root, entries), "Input evidence changed during handling")
        report = generate_metadata(
            DATASET, run, [entry["path"] for entry in entries], list(tables), id_columns=ids,
            relations=lineage, results=results, features={"DH-064": list(tables)}, actor=args.actor,
            previous_run=args.previous_run, pytest_status=pytest_status, root=root, warnings=warnings,
            definitions=[("overlap_share", "교차 면적 ÷ SGIS 경계 면적 (EPSG:5179)", "경계 대응 검증"),
                         ("code_assignment_eligible", "검증된 유일 대응 및 예외 조건 확인", "후속 공간 연결")],
        )
        # A standalone DH-064 run cannot replace the entire approved region_master release.
        report["integrated_release"] = "BLOCKED"
        write_json_atomic(folder / "validation_report.json", report)
        write_json_atomic(folder / "region_mapping_report.json", audit)
        write_json_atomic(folder / "run_context.json", context)
        pipeline["stages"] = [{"stage": "handle", "status": "PASS"},
                              {"stage": "validate_metadata", "status": report["status"]}]
        pipeline["blocked_dependencies"] = [*blockers, "INTEGRATED_REGION_MASTER_RELEASE"]
        complete_diagnostics = (
            boundary_provenance is not None and bool(admin)
            and admin_boundaries.keys() == admin.keys()
            and audit["sgis_coverage"]["matched"] == len(sgis)
            and audit["admin_coverage"]["matched"] == len(admin)
        )
        pipeline["status"] = run_status(report, blockers, complete_diagnostics=complete_diagnostics)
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
    parser.add_argument("--actor", required=True)
    parser.add_argument("--sgis", type=Path, help="SGIS 전처리 GeoParquet (기본값: 서울 입력 1개 자동 선택)")
    parser.add_argument("--admin-master", type=Path, help="#79 검증 완료 스테이징 행정동 마스터")
    parser.add_argument("--official-mapping", type=Path, help="UTF-8 CSV: sgis_code,admin_dong_id,sgis_reference_date,admin_reference_date,source_locator; 선택: effective_from,effective_to (종료일 포함)")
    parser.add_argument("--official-source", type=Path, help="CSV 관계를 확인한 공식 원천 파일")
    parser.add_argument("--admin-boundaries", type=Path, help="행정동 경계 GeoParquet. 효력일 미검증 입력은 진단에만 사용")
    parser.add_argument("--run-id")
    parser.add_argument("--previous-run")
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args()
    run = token(args.run_id or new_run_id())
    report = build_run(args, run)
    print(f"{DATASET} {run}: {report['status']}")
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
