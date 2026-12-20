"""Stage the Seoul DH-005 registry/address relationships and the DH-010 coordinate audit."""

import argparse
import platform
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from data.common.manifest import file_entry, git_commit, new_run_id, now_kst, read_json, write_json_atomic
from data.common.metadata import generate_metadata
from data.common.pipeline import report_path
from data.common.promotion import DATA, digest, lock, require, safe, staging, token, verify
from data.common.validation import check_files, validate_rows
from data.integration import link_navigation_buildings as link


DATASET = "navigation_building_link"
PERIOD = "2026-10"
STEMS = {
    "basic": "molit_seoul_building_basic", "title": "molit_seoul_building_title",
    "building": "juso_seoul_navigation_building", "parcel": "juso_seoul_navigation_parcel",
}
NAMES = {
    "registry": "building_registry.parquet", "building": "navigation_buildings.parquet",
    "parcel": "navigation_building_parcel_mapping.parquet", "link": "registry_navigation_mapping.parquet",
}
TITLE_FIELDS = (
    "building_dong_name", "building_role_code", "building_role", "main_use_code", "main_use_name",
    "floor_count", "floors_below_ground", "building_area", "gross_floor_area", "approval_date",
    "approval_precision", "housing_type", "housing_subtype", "household_count", "family_count", "unit_count",
)
REGISTRY_FIELDS = (
    "registry_pk", "registry_kind_code", "registry_kind", "registry_division_code", "parent_registry_pk",
    "sigungu_code", "legal_dong_code", "parcel_key", "road_address_key", "road_address", "land_address",
    "building_name", "associated_lot_count", "building_mgmt_no", "building_mgmt_no_status",
)
NAV_FIELDS = (
    "building_mgmt_no", "sigungu_code", "road_address_key", "road_address_key_status",
    "address_legal_dong_code", "address_legal_dong_code_status", "address_legal_dong_code_system",
    "address_legal_dong_code_version", "admin_dong_id", "admin_dong_id_status", "region_code_system",
    "region_code_version", "coordinate_source_crs", "coordinate_target_crs",
)
PARCEL_FIELDS = ("record_id", "building_mgmt_no", "parcel_key", "road_address_key",
                 "road_address_key_status", "sigungu_code")
LIST_OF_STRINGS = pa.list_(pa.field("element", pa.string()))
REGISTRY_MATCH_FIELDS = ("registry_pk", "registry_kind_code", "building_mgmt_no", "building_mgmt_no_status")


def schema_type(type_name):
    # The Parquet list child is named "element"; the pre-write Arrow schema uses "item".
    return type_name.replace("list<item:", "list<element:")


def input_tables(root, folders):
    tables, paths, evidence = {}, {}, set()
    for kind, stem in STEMS.items():
        nav = kind in {"building", "parcel"}
        folder = folders["navigation" if nav else kind]
        name = f"{stem}_cleaned.parquet"
        if folder is None:
            matches = sorted((root / "storage/interim/housing").glob(f"*/{name}"))
            require(len(matches) == 1, f"Expected one {name}, found {len(matches)}; specify its input folder")
            folder = matches[0].parent
        folder = safe(root, folder.resolve().relative_to(root).as_posix())
        require(folder.is_relative_to(root / "storage/interim/housing"), "Use a housing interim input folder")
        data = folder / name
        sidecars = [folder / n for n in ("manifest.json", "schema.json", "validation_report.json")]
        manifest, schema, report = map(read_json, sidecars)
        require(manifest["run_id"] == report["run_id"] == folder.name
                and report["reference_period"] == PERIOD, f"Input run or period mismatch: {name}")
        for path in (data, *sidecars[1:]):
            expected = manifest["artifacts"][path.name]
            actual = file_entry(path, root)
            require(all(actual[k] == expected[k] for k in ("bytes", "sha256")), f"Input changed: {path.name}")
        parquet = pq.ParquetFile(data)
        expected_rows = (report["datasets"][stem]["disposition_counts"]["ACCEPTED"]
                         if nav else report["parquet_rows"])
        fields = (schema[stem] if nav else schema)["fields"]
        require(parquet.metadata.num_rows == expected_rows and expected_rows > 0
                and [(f.name, schema_type(str(f.type)), f.nullable) for f in parquet.schema_arrow]
                == [(f["name"], schema_type(f["type"]), f["nullable"]) for f in fields],
                f"Input schema or row mismatch: {name}")
        columns = {
            "basic": (*REGISTRY_FIELDS, "road_address_key_status", "parcel_key_status", "legal_dong_code_status",
                      "admin_dong_id", "admin_dong_id_status", "admin_dong_code_system", "admin_dong_code_version",
                      "region_code_system", "region_code_version"),
            "title": (*TITLE_FIELDS, *REGISTRY_MATCH_FIELDS, "parent_registry_pk"),
            "building": (*NAV_FIELDS, *(f"{point}_{item}" for point in ("building_center", "entrance")
                                        for item in ("lon", "lat", "status"))),
            "parcel": PARCEL_FIELDS,
        }[kind]
        table = parquet.read(columns=sorted(set(columns) | {"record_id", "reference_period", "region_status"}))
        require(pc.unique(table["reference_period"]).to_pylist() == [PERIOD]
                and pc.unique(table["region_status"]).to_pylist() == ["IN_SCOPE"], f"Input row scope mismatch: {name}")
        ids = table["record_id"]
        require(pc.count_distinct(ids).as_py() == table.num_rows and not pc.any(pc.equal(ids, "")).as_py(),
                f"Invalid source record IDs: {name}")
        tables[kind] = table
        paths[kind] = data.relative_to(root).as_posix()
        evidence.update((data, *sidecars))
    require(Path(paths["building"]).parent == Path(paths["parcel"]).parent, "Navigation files must use one run")
    return tables, paths, evidence


def master_input(root, run):
    if not run:
        return {}, set()
    run = token(run)
    folder = root / "validation" / "region_master" / "handling" / "runs" / run
    sidecars = [folder / name for name in ("manifest.json", "schema.json", "validation_report.json")]
    manifest, schema, report = map(read_json, sidecars)
    require(manifest["run_id"] == report["run_id"] == run and report["file_integrity"] == "PASS",
            "Region master run or integrity mismatch")
    masters = {}
    for kind, key, system in (("admin", "admin_dong_id", "MOIS_ADMIN_DONG"),
                              ("legal", "legal_dong_code", "MOLIT_LEGAL_DONG")):
        name = f"{kind}_region_master.parquet"
        path = (staging("region_master", run) / name).as_posix()
        expected = [entry for entry in manifest["outputs"] if entry["path"] == path]
        require(len(expected) == 1 and report["results"][name]["status"] == "PASS", f"Unverified {name}")
        verify(root, expected)
        source = safe(root, path)
        table = pq.ParquetFile(source).read()
        require(table.num_rows == report["results"][name]["records"]
                and [dict(column=f.name, type=str(f.type), nullable=f.nullable) for f in table.schema]
                == schema["files"][name], f"Region master schema or row count mismatch: {name}")
        dates = pc.unique(table["reference_date"]).to_pylist()
        require(len(dates) == 1 and dates[0] is not None and dates[0].isoformat()[:7] <= PERIOD
                and pc.unique(table["region_code_version"]).to_pylist() == [dates[0].isoformat()]
                and pc.unique(table["region_code_system"]).to_pylist() == [system]
                and pc.unique(table["region_status"]).to_pylist() == ["IN_SCOPE"], f"Wrong master edition: {name}")
        index = link.index_unique(table.select([key, "sigungu_code", "handled_record_id"]).to_pylist(), key)
        masters[kind] = (system, dates[0].isoformat()[:7],
                         {code: row["sigungu_code"] for code, row in index.items()}, path,
                         {code: row["handled_record_id"] for code, row in index.items()})
        sidecars.append(source)
    return masters, set(sidecars)


def parent_reference(row, basic):
    key = row.get("parent_registry_pk") if row else None
    if not key:
        return None, "NOT_PROVIDED"
    parent = basic.get(key)
    if parent is None:
        return None, "UNMATCHED"
    if key == row["registry_pk"] or parent["registry_kind_code"] != "1":
        return None, "CONFLICT"
    return key, "MATCHED"


def primary_rows(basic, title, buildings, masters):
    for pk, row in basic.items():
        other = title.get(pk)
        parent, parent_status = parent_reference(row, basic)
        title_parent, title_parent_status = parent_reference(other, basic)
        area = row["sigungu_code"]
        admin, admin_status = link.region_reference(
            row["admin_dong_id"], {"KR_MOIS_ADMIN_DONG": "MOIS_ADMIN_DONG"}.get(row["admin_dong_code_system"]),
            row["admin_dong_code_version"], row["admin_dong_id_status"], masters.get("admin"), area)
        legal, legal_status = link.region_reference(
            row["legal_dong_code"], {"KR_LEGAL_DONG": "MOLIT_LEGAL_DONG"}.get(row["region_code_system"]),
            row["region_code_version"], row["legal_dong_code_status"], masters.get("legal"), area)
        yield "registry", dict(
            handled_record_id=digest([PERIOD, "registry", pk]), reference_period=PERIOD,
            **{k: row[k] for k in REGISTRY_FIELDS},
            **{k: other[k] if other else None for k in TITLE_FIELDS},
            basic_record_id=row["record_id"], title_record_id=other["record_id"] if other else None,
            title_link_status="MATCHED" if other else
            "UNMATCHED" if row["registry_kind_code"] in link.BUILDING_KINDS else "NOT_APPLICABLE",
            verified_parent_registry_pk=parent, parent_link_status=parent_status,
            title_parent_registry_pk=other["parent_registry_pk"] if other else None,
            verified_title_parent_registry_pk=title_parent, title_parent_link_status=title_parent_status,
            observed_admin_dong_id=row["admin_dong_id"], admin_dong_id=admin, admin_reference_status=admin_status,
            referenced_legal_dong_code=legal, legal_reference_status=legal_status,
        )
    for bid, row in buildings.items():
        admin, admin_status = link.region_reference(
            row["admin_dong_id"], row["region_code_system"], row["region_code_version"],
            row["admin_dong_id_status"], masters.get("admin"), row["sigungu_code"])
        legal, legal_status = link.region_reference(
            row["address_legal_dong_code"], row["address_legal_dong_code_system"], row["address_legal_dong_code_version"],
            row["address_legal_dong_code_status"], masters.get("legal"), row["sigungu_code"])
        yield "building", dict(
            handled_record_id=digest([PERIOD, "building", bid]), reference_period=PERIOD, record_id=row["record_id"],
            **{k: row[k] for k in NAV_FIELDS if k != "admin_dong_id"},
            observed_admin_dong_id=row["admin_dong_id"], admin_dong_id=admin, admin_reference_status=admin_status,
            referenced_legal_dong_code=legal, legal_reference_status=legal_status,
            building_center_status=link.coordinate_status(row, "building_center"),
            entrance_status=link.coordinate_status(row, "entrance"),
            coordinate_storage_status="PENDING_SOURCE_PERMISSION",
        )


def process_tables(inputs, masters):
    basic = link.index_unique(inputs["basic"].to_pylist(), "registry_pk")
    title = link.index_unique(inputs["title"].to_pylist(), "registry_pk")
    buildings = link.index_unique(inputs["building"].to_pylist(), "building_mgmt_no")
    require(title.keys() <= basic.keys() and all(
        row["registry_kind_code"] == basic[pk]["registry_kind_code"] for pk, row in title.items()),
        "Title registry PK or kind differs from its basic registry record")
    roads, parcels, groups = link.navigation_evidence(buildings, inputs["parcel"].to_pylist())
    road_counts = Counter(link.road_key(row) for row in basic.values()
                          if row["registry_kind_code"] in link.BUILDING_KINDS)
    output = {kind: [] for kind in NAMES}
    for kind, row in primary_rows(basic, title, buildings, masters):
        output[kind].append(row)
    for (bid, parcel, status, reason), source_ids in groups.items():
        output["parcel"].append(dict(
            handled_record_id=digest([PERIOD, "parcel", bid, parcel, status, reason]), reference_period=PERIOD,
            observed_building_mgmt_no=bid, building_mgmt_no=bid if status == "MATCHED" else None,
            building_record_id=buildings[bid]["record_id"] if bid in buildings else None, parcel_key=parcel,
            mapping_status=status, mapping_reason=reason, parcel_record_ids=sorted(source_ids),
        ))
    for pk, row in basic.items():
        other = title.get(pk)
        bid, candidates, status, reason = link.registry_decision(row, other, buildings, roads, parcels, road_counts)
        output["link"].append(dict(
            handled_record_id=digest([PERIOD, "registry_navigation", pk]), reference_period=PERIOD,
            registry_pk=pk, building_mgmt_no=bid, candidate_building_mgmt_nos=candidates,
            mapping_status=status, mapping_reason=reason, basic_record_id=row["record_id"],
            title_record_id=other["record_id"] if other else None,
            parcel_evidence_key=row["parcel_key"] if row["parcel_key_status"] == "VALID"
            and row["parcel_key"] in parcels else None,
        ))
    refs = {key: {(value,) for value in index} for key, index in
            (("building_mgmt_no", buildings), ("registry_pk", basic))}
    results = {}
    for kind, rows in output.items():
        relations = {(key,): refs[key] for key in (
            () if kind == "building" else ("building_mgmt_no",) if kind == "parcel"
            else ("registry_pk", "building_mgmt_no") if kind == "link" else ("registry_pk",)
        )}
        if kind == "registry":
            for column in ("verified_parent_registry_pk", "verified_title_parent_registry_pk"):
                relations[column,] = refs["registry_pk"]
        results[NAMES[kind]] = validate_rows(
            rows, primary_key=("handled_record_id",), references=relations,
            expected_count={"registry": len(basic), "building": len(buildings), "link": len(basic),
                            "parcel": len(groups)}[kind],
            allowed={"reference_period": {PERIOD}},
        )
    require(all(result["status"] == "PASS" for result in results.values()), f"Invalid output: {results}")
    require(sum(len(row["parcel_record_ids"]) for row in output["parcel"]) == inputs["parcel"].num_rows,
            "Parcel source counts do not reconcile")
    for kind in ("parcel", "link"):
        require(all((row["building_mgmt_no"] is not None) == (row["mapping_status"] == "MATCHED")
                    for row in output[kind]), "Unconfirmed building assignment")
    require(all(all(bid in buildings for bid in row["candidate_building_mgmt_nos"])
                for row in output["link"]), "Unknown candidate building")

    audit_fields = {
        "registry": ("title_link_status", "parent_link_status", "title_parent_link_status",
                     "admin_reference_status", "legal_reference_status"),
        "building": ("admin_reference_status", "legal_reference_status", "building_center_status",
                     "entrance_status", "coordinate_storage_status"),
        "parcel": ("mapping_status", "mapping_reason"),
        "link": ("mapping_status", "mapping_reason"),
    }
    audit = {kind: {field: dict(Counter(row[field] for row in output[kind])) for field in fields}
             for kind, fields in audit_fields.items()}
    audit["parcel_source_rows_by_reason"] = dict(Counter(
        reason for (_, _, _, reason), ids in groups.items() for _ in ids))
    audit["inputs"] = {kind: table.num_rows for kind, table in inputs.items()}
    audit["registry_match_rate"] = audit["link"]["mapping_status"].get("MATCHED", 0) / len(basic)
    audit["coordinate_storage"] = "PENDING_SOURCE_PERMISSION"
    audit["reference_period"] = PERIOD
    audit["region_master_periods"] = {kind: master[1] for kind, master in masters.items()}
    audit["parcels_with_multiple_buildings"] = sum(len(ids) > 1 for ids in parcels.values())
    audit["buildings_with_multiple_parcels"] = sum(count > 1 for count in Counter(
        bid for ids in parcels.values() for bid in ids).values())
    return output, results, audit


def write_outputs(stage, rows, inputs):
    for kind, records in rows.items():
        types = dict.fromkeys(records[0], pa.string())
        if kind == "registry":
            types.update({k: inputs["title"].schema.field(k).type for k in TITLE_FIELDS})
            types.update({k: inputs["basic"].schema.field(k).type for k in REGISTRY_FIELDS})
        if kind == "parcel":
            types["parcel_record_ids"] = LIST_OF_STRINGS
        if kind == "link":
            types["candidate_building_mgmt_nos"] = LIST_OF_STRINGS
        table = pa.Table.from_pylist(records, schema=pa.schema(list(types.items())))
        path = stage / NAMES[kind]
        pq.write_table(table, path, compression="zstd")
        require(pq.ParquetFile(path).read().equals(table), f"Parquet round trip failed: {path.name}")


def lineage(stage, stage_relative, paths, masters):
    def edge(kind, row, input_file, rid, relation):
        return dict(output_file=(stage_relative / NAMES[kind]).as_posix(),
                    handled_record_id=row["handled_record_id"], input_file=input_file,
                    input_record_id=rid, relation_type=relation,
                    lineage_id=digest([NAMES[kind], row["handled_record_id"]]))

    nav_ids, parcel_ids = {}, {}
    regional = ("admin_reference_status", "admin_dong_id", "legal_reference_status", "referenced_legal_dong_code")
    columns = {
        "building": ("building_mgmt_no", "record_id", *regional),
        "registry": ("basic_record_id", "title_record_id", *regional),
        "parcel": ("parcel_record_ids", "building_record_id", "parcel_key", "building_mgmt_no"),
        "link": ("basic_record_id", "title_record_id", "candidate_building_mgmt_nos", "building_mgmt_no",
                 "parcel_evidence_key"),
    }
    for kind, fields in columns.items():
        for batch in pq.ParquetFile(stage / NAMES[kind]).iter_batches(columns=["handled_record_id", *fields]):
            for row in batch.to_pylist():
                if kind == "building":
                    nav_ids[row["building_mgmt_no"]] = row["record_id"]
                    yield edge(kind, row, paths["building"], row["record_id"], "SOURCE_RECORD")
                elif kind == "parcel":
                    for rid in row["parcel_record_ids"]:
                        yield edge(kind, row, paths["parcel"], rid, "PARCEL_SOURCE")
                    if rid := row["building_record_id"]:
                        yield edge(kind, row, paths["building"], rid, "NAVIGATION_BUILDING")
                    if bid := row["building_mgmt_no"]:
                        parcel_ids[bid, row["parcel_key"]] = row["handled_record_id"]
                else:
                    yield edge(kind, row, paths["basic"], row["basic_record_id"], "REGISTRY_BASIC")
                    if rid := row["title_record_id"]:
                        yield edge(kind, row, paths["title"], rid, "REGISTRY_TITLE")
                    if kind == "link":
                        for bid in row["candidate_building_mgmt_nos"]:
                            role = "MATCHED_BUILDING" if bid == row["building_mgmt_no"] else "CANDIDATE_BUILDING"
                            yield edge(kind, row, paths["building"], nav_ids[bid], role)
                            if rid := parcel_ids.get((bid, row["parcel_evidence_key"])):
                                yield edge(kind, row, (stage_relative / NAMES["parcel"]).as_posix(), rid,
                                           "PARCEL_RELATION_EVIDENCE")
                if kind in {"building", "registry"}:
                    for key, field in (("admin", "admin_dong_id"), ("legal", "referenced_legal_dong_code")):
                        if row[f"{key}_reference_status"] == "MATCHED":
                            path, master_ids = masters[key][3:]
                            yield edge(kind, row, path, master_ids[row[field]], "REGION_MASTER")


def build_run(args, root, run):
    root = root.resolve()
    stage_relative = staging(DATASET, run)
    stage = safe(root, stage_relative.as_posix())
    pipeline_path = report_path(root, DATASET, run)
    management = root / "validation" / DATASET / "handling" / "runs" / run
    pipeline = dict(dataset_id=DATASET, run_id=run, status="RUNNING", started_at=now_kst(), stages=[])
    with lock(pipeline_path.parents[2]):
        require(not any(p.exists() for p in (stage, management, pipeline_path)), f"Run already exists: {run}")
        write_json_atomic(pipeline_path, pipeline)
        try:
            inputs, paths, evidence = input_tables(root, vars(args))
            masters, master_evidence = master_input(root, args.region_master_run)
            entries = [file_entry(p, root) for p in sorted(evidence | master_evidence)]
            context = dict(reference_period=PERIOD, git_commit=git_commit(DATA.parent),
                           python_version=platform.python_version(), pyarrow_version=pa.__version__,
                           implementation=[file_entry(Path(p).resolve(), DATA)
                                           for p in (__file__, link.__file__)])
            if args.previous_run:
                require(token(args.previous_run) != run, "Use a separate comparison run")
                previous = management.parent / args.previous_run
                prior = read_json(previous / "manifest.json")
                prior_context = read_json(previous / "run_context.json")
                require(prior["inputs"] == entries and all(prior_context[k] == v for k, v in context.items()
                        if k != "git_commit"), "Previous run used different inputs, code, or environment")
                verify(root, prior["outputs"])
            pytest_status = "NOT_RUN"
            if args.run_tests:
                test = subprocess.run([sys.executable, "-m", "pytest", "-q", str(
                    DATA / "tests/test_navigation_building_link.py")], cwd=DATA.parent, check=False)
                pytest_status = "PASS" if test.returncode == 0 else "FAIL"
            rows, results, audit = process_tables(inputs, masters)
            stage.mkdir(parents=True, exist_ok=False)
            write_outputs(stage, rows, inputs)
            del rows, inputs
            require(check_files(root, entries), "Input evidence changed during handling")
            pipeline["stages"].append(dict(stage="handle", status="PASS"))
            warnings = ["DH-010 좌표 저장 허용 근거 검토 대기. 위치값은 이 실행의 저장 대상에서 제외."]
            if any(audit[k][field].get("PENDING_MASTER") for k in ("registry", "building")
                   for field in ("admin_reference_status", "legal_reference_status")):
                warnings.append("지역 마스터 판본 확인 대기 행은 지역 확정 및 지역별 집계에 사용할 수 없음.")
            ids = {path: "record_id" for path in paths.values()}
            ids.update({master[3]: "handled_record_id" for master in masters.values()})
            ids.update({(stage_relative / name).as_posix(): "handled_record_id" for name in NAMES.values()})
            report = generate_metadata(
                DATASET, run, [entry["path"] for entry in entries], list(NAMES.values()),
                id_columns=ids, relations=lineage(stage, stage_relative, paths, masters), results=results,
                features={"DH-005": list(NAMES.values())}, actor=args.actor, previous_run=args.previous_run,
                pytest_status=pytest_status, warnings=warnings, root=root,
                definitions=[("mapping_status", "검증된 번호·주소·지번 근거에 따른 연결 판정", "후속 연결"),
                             ("admin_reference_status", "지역코드 체계·기준월·존재·시군구 확인", "지역 집계"),
                             ("coordinate_storage_status", "좌표 원천의 저장 허용 근거 검토 대기", "DH-010")],
            )
            write_json_atomic(management / "linkage_audit.json", audit)
            write_json_atomic(management / "run_context.json", context)
            pipeline["stages"].append(dict(stage="validate_metadata", status=report["status"]))
            pipeline["blocked_dependencies"] = ["DH-010_COORDINATE_STORAGE_PERMISSION"]
            if report["status"] == "FAIL":
                pipeline["status"] = "FAILED"
            elif pytest_status == report["reproducibility"] == "PASS":
                pipeline["status"] = "PENDING_APPROVAL"
            else:
                pipeline["status"] = "PENDING_VALIDATION"
        except Exception as exc:
            pipeline.update(status="FAILED", error_type=type(exc).__name__)
            raise
        finally:
            pipeline["finished_at"] = now_kst()
            write_json_atomic(pipeline_path, pipeline)
    return pipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DATA, help="Directory containing storage/ and validation/")
    parser.add_argument("--navigation", type=Path, help="Navigation interim run directory")
    parser.add_argument("--basic", type=Path, help="Basic registry interim run directory")
    parser.add_argument("--title", type=Path, help="Title registry interim run directory")
    parser.add_argument("--region-master-run", help="Validated #79 staging run ID")
    parser.add_argument("--actor", required=True, help="Name recorded in pending approval")
    parser.add_argument("--run-id", help="Unique execution ID")
    parser.add_argument("--previous-run", help="Identical input/code/environment run for hash comparison")
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args()
    if not args.actor.strip():
        parser.error("--actor must be non-empty")
    run = token(args.run_id or new_run_id())
    report = build_run(args, args.data_root, run)
    print(f"{DATASET} {run}: {report['status']}")
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
