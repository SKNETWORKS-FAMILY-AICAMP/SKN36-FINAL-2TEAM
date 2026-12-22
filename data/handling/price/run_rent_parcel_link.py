"""Stage DH-063 and DH-001–004 parcel and transaction relationships."""

import argparse
import json
import platform
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from data.common.manifest import file_entry, git_commit, new_run_id, now_kst, read_json, write_json_atomic
from data.common.metadata import generate_metadata
from data.common.pipeline import report_path
from data.common.promotion import DATA, digest, lock, require, safe, staging, token, verify
from data.common.validation import check_files
from data.handling.housing.run_navigation_building_link import schema_type
from data.handling.region.run_sgis_admin_mapping import ADMIN_MASTER, BOUNDARY_OUTPUT
from data.handling.region.run_sgis_admin_mapping import DATASET as REGION_DATASET, MAPPING_OUTPUT
from data.integration import link_rent_parcels as link
from data.integration.link_navigation_buildings import PARCEL_KEY, key_matches
from data.integration.map_sgis_admin_dongs import POINT_ASSIGNMENT_RULE
from data.preprocessing.prepare_seoul_building_annex_parcels import NAME as ANNEX_NAME, PERIOD


DATASET = "rent_parcel_link"
RENT = "molit_seoul_rent_cleaned.parquet"
LEDGER = "rental_transactions.parquet"
PARCELS = "parcels.parquet"
RELATIONS = "parcel_relations.parquet"
RENT_FIELDS = (
    "record_id", "source_dataset_id", "source_row_hash", "source_version", "occurrence_no", "source_locator",
    "housing_type", "housing_subtype_raw", "sido_code", "sigungu_code", "sigungu_name", "legal_dong_name",
    "contract_date", "contract_month", "jibun", "build_year", "build_year_status", "deposit_won",
    "monthly_rent_won", "rent_type", "contract_type", "cancellation_status", "quality_status",
    "exclusive_area", "gross_floor_area", "floor", "area_type", "previous_deposit_won",
    "previous_monthly_rent_won", "renewal_right_used", "contract_period_raw",
)
ADD_FIELDS = {
    **dict.fromkeys(("legal_dong_code", "admin_dong_id", "parcel_key", "legal_match_status", "admin_match_status",
                     "match_status", "match_reason", "parcel_match_status", "parcel_relation_type",
                     "building_mgmt_no"), pa.string()),
    **dict.fromkeys(("legal_candidate_count", "registry_candidate_count", "admin_candidate_count",
                     "legal_source_line"), pa.int64()),
    "price_region_scope": pa.string(),
}
RELATION_SCHEMA = pa.schema([
    *[(key, pa.string()) for key in ("handled_record_id", "parcel_key", "relation_type",
                                    "registry_pk", "building_mgmt_no")],
])
PARCEL_SCHEMA = pa.schema([
    *[(key, pa.string()) for key in ("handled_record_id", "parcel_key", "legal_dong_code")],
])


def relative(root, path):
    return path.relative_to(root).as_posix()


def reviewed_run(root, dataset, run, names):
    run = token(run)
    folder = root / "validation" / dataset / "handling/runs" / run
    paths = [folder / n for n in ("manifest.json", "schema.json", "validation_report.json")]
    manifest, schema, report = map(read_json, paths)
    require(manifest["run_id"] == report["run_id"] == run and report["file_integrity"] == "PASS",
            f"Invalid {dataset} run evidence")
    indexed = {item["path"]: item for item in manifest["outputs"]}
    files = {}
    for name in names:
        expected_path = (staging(dataset, run) / name).as_posix()
        verify(root, [indexed[expected_path]])
        path = safe(root, expected_path)
        file = pq.ParquetFile(path)
        result = report["results"][name]
        require(result["status"] == "PASS" and result["records"] == file.metadata.num_rows
                and schema["files"][name] == [dict(column=f.name, type=str(f.type), nullable=f.nullable)
                                               for f in file.schema_arrow], f"Unverified input: {name}")
        files[name] = path
    return files, [*paths, *files.values()], manifest, report


def interim_input(root, folder, name):
    folder = safe(root, folder.resolve().relative_to(root).as_posix())
    require(folder.is_relative_to(root / "storage/interim"), "Expected a preprocessed interim run directory")
    files = [folder / n for n in ("manifest.json", "schema.json", "validation_report.json", name)]
    manifest, schema, report = map(read_json, files[:3])
    require(manifest["run_id"] == report["run_id"] == folder.name, "Interim evidence run mismatch")
    parquet = pq.ParquetFile(files[-1])
    if name == ANNEX_NAME:
        verify(root, manifest["inputs"] + manifest["outputs"])
        require(report["status"] == "PASS" and report["reference_period"] == PERIOD, "Invalid annex report")
        expected = report["records"]
    else:
        expected = manifest["records"]
        require(expected == sum(month["accepted"] for month in report["months"]), "Rent counts do not reconcile")
    observed = [(f.name, schema_type(str(f.type)), f.nullable) for f in parquet.schema_arrow]
    require(observed == [(f["name"], schema_type(f["type"]), f["nullable"]) for f in schema["columns"]]
            and parquet.metadata.num_rows == expected and expected > 0, "Interim schema or count mismatch")
    return files[-1], files


def load_inputs(args, root):
    rent_folder = args.rent
    if rent_folder is None:
        matches = sorted((root / "storage/interim/price").glob(f"*/{RENT}"))
        require(len(matches) == 1, "Specify --rent when there is not exactly one rent input run")
        rent_folder = matches[0].parent
    rent, rent_evidence = interim_input(root, rent_folder, RENT)
    annex, annex_evidence = interim_input(
        root, root / "storage/interim/housing" / token(args.annex_run), ANNEX_NAME)
    building, building_evidence, _, _ = reviewed_run(
        root, "navigation_building_link", args.building_run,
        ("building_registry.parquet", "navigation_building_parcel_mapping.parquet"))
    region, region_evidence, manifest, _ = reviewed_run(
        root, REGION_DATASET, args.region_run, (ADMIN_MASTER, "legal_region_master.parquet", "legal_admin_mapping.parquet"))
    history = [entry for entry in manifest["inputs"] if Path(entry["path"]).name == "KIKcd_B.20261026"]
    require(len(history) == 1, "The #79 manifest must identify the official 2026-10-26 legal code history")
    verify(root, history)
    history_path = safe(root, history[0]["path"])
    spatial, spatial_boundary, spatial_evidence = None, None, []
    require(bool(args.spatial_run) == bool(args.sgis_run), "Provide both --spatial-run and --sgis-run or neither")
    if args.spatial_run:
        sgis, sgis_files, sgis_manifest, _ = reviewed_run(
            root, REGION_DATASET, args.sgis_run, (MAPPING_OUTPUT, BOUNDARY_OUTPUT))
        spatial_boundary = sgis[BOUNDARY_OUTPUT]
        geo_metadata = pq.read_schema(spatial_boundary).metadata or {}
        release = json.loads(geo_metadata.get(b"dh064_boundary_release", b"{}"))
        require(release.get("status") == "RELEASE_READY"
                and release.get("point_assignment_rule") == POINT_ASSIGNMENT_RULE,
                "Expected the adopted #81 release boundary and its point-assignment contract")
        require(file_entry(region[ADMIN_MASTER], root) in sgis_manifest["inputs"],
                "#79 and #81 must reference the same administrative master")
        files, spatial_files, spatial_manifest, _ = reviewed_run(
            root, "parcel_spatial_assignment", args.spatial_run, ("parcel_admin_mapping.parquet",))
        spatial_inputs = {entry["path"]: entry for entry in spatial_manifest["inputs"]}
        boundary_path = relative(root, spatial_boundary)
        require(boundary_path in spatial_inputs, "DH-039 must reference the boundary of the selected --sgis-run")
        verify(root, [spatial_inputs[boundary_path]])
        spatial = files["parcel_admin_mapping.parquet"]
        spatial_evidence = sgis_files + spatial_files
    paths = dict(rent=rent, annex=annex, registry=building["building_registry.parquet"],
                 navigation=building["navigation_building_parcel_mapping.parquet"],
                 legal=region["legal_region_master.parquet"], jurisdiction=region["legal_admin_mapping.parquet"],
                 history=history_path, spatial=spatial, spatial_boundary=spatial_boundary)
    evidence = sorted(set(rent_evidence + annex_evidence + building_evidence + region_evidence
                          + [history_path] + spatial_evidence))
    return paths, [file_entry(p, root) for p in evidence]


def source_rows(path, columns, ident):
    table = pq.ParquetFile(path).read(columns=columns)
    ids = table[ident]
    require(table.num_rows and pc.count_distinct(ids).as_py() == table.num_rows
            and not pc.any(pc.equal(ids, "")).as_py(), f"Invalid source ID: {path.name}")
    return table


def write_results(paths, stage):
    reg_cols = ["handled_record_id", "registry_pk", "registry_kind_code", "parcel_key", "legal_dong_code",
                "housing_type", "building_role_code", "approval_date", "title_link_status", "reference_period",
                "admin_reference_status", "admin_dong_id"]
    registry = source_rows(paths["registry"], reg_cols, "handled_record_id").to_pylist()
    require(len({r["registry_pk"] for r in registry}) == len(registry), "Duplicate registry PK")
    require({r["reference_period"] for r in registry} == {PERIOD}, "Unexpected building reference period")
    nav = source_rows(paths["navigation"], ["handled_record_id", "mapping_status", "building_mgmt_no", "parcel_key",
                                           "reference_period"], "handled_record_id")
    require(pc.unique(nav["reference_period"]).to_pylist() == [PERIOD], "Unexpected navigation reference period")
    annex = source_rows(paths["annex"], None, "record_id")
    require(pc.unique(annex["reference_period"]).to_pylist() == [PERIOD], "Unexpected annex reference period")
    relations, primary, related, excluded = link.parcel_relations(registry, annex.to_pylist(), nav.to_pylist())
    cohorts = link.detached_cohorts(registry)
    del registry, nav, annex
    by_parcel = defaultdict(list)
    relation_rows = []
    for key, sources in sorted(relations.items(), key=lambda item: tuple(value or "" for value in item[0])):
        parcel, role, pk, bid = key
        rid = link.relation_id(key)
        relation_rows.append(dict(handled_record_id=rid, parcel_key=parcel, relation_type=role,
                                  registry_pk=pk, building_mgmt_no=bid))
        by_parcel[parcel].append((role, rid))
    require(relations, "No verified Seoul parcel relationships")
    pq.write_table(pa.Table.from_pylist(relation_rows, schema=RELATION_SCHEMA), stage / RELATIONS, compression="zstd")
    relation_count = len(relation_rows)
    del relation_rows
    nav_parcels = {p for p, role, _, _ in relations if role == "NAVIGATION"}
    legal_ids = {}
    for row in source_rows(paths["legal"], ["legal_dong_code", "handled_record_id"], "handled_record_id").to_pylist():
        require(row["legal_dong_code"] not in legal_ids, "Duplicate legal dong master code")
        legal_ids[row["legal_dong_code"]] = row["handled_record_id"]
    junctions = link.index_dated(source_rows(paths["jurisdiction"], None, "handled_record_id").to_pylist(),
                                "legal_dong_code")
    spatial, spatial_dispositions = {}, None
    if paths["spatial"]:
        boundaries = {(r["admin_dong_id"], r["reference_date"]) for r in pq.ParquetFile(
            paths["spatial_boundary"]).read(columns=["admin_dong_id", "reference_date"]).to_pylist()}
        cols = ["handled_record_id", "parcel_key", "admin_dong_id", "mapping_status", "mapping_method",
                "reference_date", "effective_from", "effective_to"]
        spatial_rows = source_rows(paths["spatial"], cols, "handled_record_id").to_pylist()
        spatial, spatial_dispositions = link.verified_spatial_rows(spatial_rows, boundaries)
    names = link.legal_history(paths["history"])
    seoul_districts = {district for district, _ in names}
    require(len(seoul_districts) == 25, "Legal code source must identify all 25 Seoul districts")
    overview = Counter()
    detailed = defaultdict(Counter)
    ledger_sources = {}
    trade_only_parcels = {}
    require(all(len(k) == 19 for k in by_parcel), "Invalid parcel key length")
    rent = pq.ParquetFile(paths["rent"])
    schema = pa.schema([pa.field("handled_record_id", pa.string(), nullable=False),
                        *[rent.schema_arrow.field(k) for k in RENT_FIELDS], *ADD_FIELDS.items()])
    seen = set()
    with pq.ParquetWriter(stage / LEDGER, schema, compression="zstd") as writer:
        for batch in rent.iter_batches(columns=list(RENT_FIELDS), batch_size=32768):
            resolved_rows = []
            for row in batch.to_pylist():
                rid, when = row["record_id"], row["contract_date"]
                require(rid and rid not in seen and row["sido_code"] == "11"
                        and row["sigungu_code"] in seoul_districts, "Duplicate or out-of-scope transaction")
                seen.add(rid)
                require(when and row["contract_month"] == when.isoformat()[:7], "Contract date/month mismatch")
                resolved, edges, cohort, points = link.resolve_trade(
                    row, names, date(2026, 10, 26), primary, related, nav_parcels, junctions, cohorts, spatial)
                key, code = resolved["parcel_key"], resolved["legal_dong_code"]
                if key and key not in by_parcel:
                    trade_only_parcels.setdefault(key, rid)
                if code:
                    ledger_sources[rid] = (code, key, tuple(e["handled_record_id"] for e in edges),
                                           tuple(e["handled_record_id"] for e in cohort),
                                           tuple(e["handled_record_id"] for e in points))
                resolved_rows.append(dict(handled_record_id=rid, **row, **resolved))
                overview[resolved["match_status"]] += 1
                detail = detailed[row["contract_month"], row["housing_type"]]
                for name in ("legal_match_status", "parcel_match_status", "admin_match_status", "match_reason"):
                    detail[f"{name}:{resolved[name]}"] += 1
                detail[f"sample:{row['contract_type']}:{row['rent_type']}"] += 1
            writer.write_table(pa.Table.from_pylist(resolved_rows, schema=schema))
    require(len(seen) == rent.metadata.num_rows, "Rent rows do not reconcile")
    keys = sorted(by_parcel.keys() | trade_only_parcels.keys())
    pq.write_table(pa.Table.from_pylist(
        [dict(handled_record_id=digest(["parcel", key]), parcel_key=key, legal_dong_code=key[:10]) for key in keys],
        schema=PARCEL_SCHEMA), stage / PARCELS, compression="zstd")
    counts = {LEDGER: len(seen), PARCELS: len(keys), RELATIONS: relation_count}
    for filename, count in counts.items():
        require(pq.ParquetFile(stage / filename).metadata.num_rows == count, f"Written count mismatch: {filename}")
    audit = dict(transaction_dispositions=dict(overview), annex_rows_not_linked=excluded,
                 legal_history_last_observed="2026-10-26",
                 later_legal_codes_require_exact_verified_jurisdiction_snapshot=True,
                 spatial_evidence_dispositions=spatial_dispositions,
                 by_month_and_housing_type={f"{m}/{h}": dict(v) for (m, h), v in sorted(detailed.items())})
    results = {filename: dict(status="PASS", records=count, errors={}) for filename, count in counts.items()}
    return results, audit, (seen, ledger_sources, relations, by_parcel, trade_only_parcels, legal_ids)


def lineage(paths, stage, root, state):
    seen, ledger_sources, relations, by_parcel, trade_only, legal_ids = state

    def edge(output, rid, source, sid, kind):
        return dict(output_file=relative(root, stage / output), handled_record_id=rid,
                    input_file=relative(root, source), input_record_id=sid, relation_type=kind,
                    lineage_id=digest([output, rid]))

    for key, sources in relations.items():
        rid = link.relation_id(key)
        for kind, records in sources.items():
            for sid in sorted(records):
                yield edge(RELATIONS, rid, paths[kind], sid, "PARCEL_SOURCE")
    for key, refs in by_parcel.items():
        for _, rid in refs:
            yield edge(PARCELS, digest(["parcel", key]), stage / RELATIONS, rid, "VERIFIED_PARCEL_RELATION")
    for key, rid in trade_only.items():
        yield edge(PARCELS, digest(["parcel", key]), paths["rent"], rid, "OBSERVED_TRADE_PARCEL_KEY")
    for rid in sorted(seen):
        yield edge(LEDGER, rid, paths["rent"], rid, "ORIGINAL_TRANSACTION")
        if rid in ledger_sources:
            code, key, jurisdictions, cohorts, spatial = ledger_sources[rid]
            yield edge(LEDGER, rid, paths["history"], None, "PROJECT_DEFINITION")
            if code in legal_ids:
                yield edge(LEDGER, rid, paths["legal"], legal_ids[code], "LEGAL_MASTER_REFERENCE")
            if key:
                yield edge(LEDGER, rid, stage / PARCELS, digest(["parcel", key]), "PARCEL_KEY")
            for kind, related_ids in (("jurisdiction", jurisdictions), ("registry", cohorts), ("spatial", spatial)):
                for sid in related_ids:
                    yield edge(LEDGER, rid, paths[kind], sid, "ADMIN_ASSIGNMENT_EVIDENCE")


def build_run(args, root, run):
    stage = root / staging(DATASET, run)
    report_file = report_path(root, DATASET, run)
    management = root / "validation" / DATASET / "handling/runs" / run
    pipeline = dict(dataset_id=DATASET, run_id=run, status="RUNNING", started_at=now_kst(), stages=[])
    with lock(report_file.parents[2]):
        require(not any(p.exists() for p in (stage, management, report_file)), f"Run already exists: {run}")
        write_json_atomic(report_file, pipeline)
        try:
            paths, entries = load_inputs(args, root)
            test_file = root / "tests/test_rent_parcel_link.py"
            versions = dict(git_commit=git_commit(root.parent), python=platform.python_version(),
                            pyarrow=pa.__version__, implementation=[file_entry(Path(p), root)
                                                                     for p in (__file__, link.__file__, test_file)])
            if args.previous_run:
                require(token(args.previous_run) != run, "Use a different comparison run")
                prior = management.parent / args.previous_run
                old_manifest, old_versions = (read_json(prior / name) for name in ("manifest.json", "run_context.json"))
                require(old_manifest["inputs"] == entries and old_versions == versions,
                        "Reproducibility requires identical inputs, code, and environment")
                verify(root, old_manifest["outputs"])
            test_status = "NOT_RUN"
            if args.run_tests:
                check = subprocess.run([sys.executable, "-m", "pytest", "-q", str(test_file)],
                                       cwd=root.parent, check=False)
                test_status = "PASS" if check.returncode == 0 else "FAIL"
            stage.mkdir(parents=True, exist_ok=False)
            results, audit, state = write_results(paths, stage)
            require(check_files(root, entries), "Input evidence changed during execution")
            ids = {relative(root, path): "record_id" if key in {"rent", "annex"} else "handled_record_id"
                   for key, path in paths.items() if path and key not in {"history", "spatial_boundary"}}
            ids.update({relative(root, stage / out): "handled_record_id" for out in results})
            warnings = ["날짜가 확인된 관할 관계 또는 검증된 공간 근거만 행정동 연결에 사용."]
            if paths["spatial"] is None:
                warnings.append("DH-039 필지 공간배정 결과 미사용. #79 관할 관계로 입증되는 범위만 배정.")
            elif not any(key.endswith(":VERIFIED_DH039_PARCEL_ASSIGNMENT") for group in
                         audit["by_month_and_housing_type"].values() for key in group):
                warnings.append("계약일에 유효한 DH-039 근거로 행정동을 확정한 거래는 0건입니다.")
            pipeline["stages"].append(dict(stage="handle", status="PASS"))
            report = generate_metadata(
                DATASET, run, [item["path"] for item in entries], list(results),
                id_columns=ids, relations=lineage(paths, stage, root, state), results=results,
                features={"DH-063": [PARCELS, RELATIONS], "DH-001~004": [LEDGER]}, actor=args.actor,
                previous_run=args.previous_run, pytest_status=test_status, warnings=warnings, root=root,
                definitions=[("parcel_key", "법정동 10자리 + 일반·산 1자리 + 본번·부번 각 4자리", "필지 연결"),
                             ("price_region_scope", "거래일 기준 가장 세부적으로 확인된 지역 단위", "지역 표본 선별")],
            )
            write_json_atomic(management / "rent_parcel_audit.json", audit)
            write_json_atomic(management / "run_context.json", versions)
            pipeline["stages"].append(dict(stage="validate_metadata", status=report["status"]))
            pipeline["status"] = "FAILED" if report["status"] == "FAIL" else "COMPLETE"
        except Exception as exc:
            pipeline.update(status="FAILED", error_type=type(exc).__name__)
            raise
        finally:
            pipeline["finished_at"] = now_kst()
            write_json_atomic(report_file, pipeline)
    return pipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rent", type=Path, help="Preprocessed Seoul rent run directory")
    parser.add_argument("--annex-run", default="building_annex_202610")
    parser.add_argument("--building-run", required=True)
    parser.add_argument("--region-run", required=True, help="#79 region_master run")
    parser.add_argument("--sgis-run", help="Separate #81 region_master run referenced by DH-039")
    parser.add_argument("--spatial-run", help="Optional verified DH-039 parcel_spatial_assignment run")
    parser.add_argument("--actor", required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--previous-run")
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args()
    require(args.actor.strip(), "Actor required")
    run = token(args.run_id or new_run_id())
    report = build_run(args, DATA, run)
    print(f"{DATASET} {run}: {report['status']}")
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
