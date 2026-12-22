"""DH-065: verified-input, draft-only full-population preview (no promotion)."""
import argparse
from collections import Counter
from pathlib import Path
import sys

from data.common.manifest import file_entry, new_run_id, now_kst, read_json, write_json_atomic
from data.common.promotion import DATA, lock, require, safe, staging, token, verify
from data.handling.housing import building_composition_age as core

DATASET = "building_composition_age"
NAV_RUN = "nav82_20261220_201336_repeat"
REGION_RUN = "region79_20261219_211606_first_repeat"
SGIS_RUN = "sgis81_20261222_103039_release_repeat"
PERIOD = "2026-10"
REG_COLS = "registry_pk registry_kind_code sigungu_code reference_period handled_record_id basic_record_id title_record_id title_link_status admin_dong_id admin_reference_status".split()
LINK_COLS = "registry_pk reference_period handled_record_id basic_record_id title_record_id mapping_status building_mgmt_no".split()
NAV_COLS = "building_mgmt_no reference_period admin_dong_id admin_reference_status".split()
MASTER_COLS = "admin_dong_id sigungu_code reference_date region_code_version region_code_system region_level region_status created_date abolished_date".split()
TITLE_COLS = ("registry_pk registry_kind_code reference_period record_id building_role building_role_code "
              "building_role_status building_role_code_status main_use_code main_use_name other_use "
              "housing_type housing_type_status approval_date approval_year approval_month approval_precision "
              "approval_date_status approval_year_status approval_month_status approval_precision_status").split()


def handling(root, dataset, run, names):
    """Recheck output bytes and declared schema/row counts; never imply approval."""
    import pyarrow.parquet as pq
    folder = f"validation/{token(dataset)}/handling/runs/{token(run)}"
    meta = [safe(root, f"{folder}/{name}") for name in ("manifest.json", "schema.json", "validation_report.json")]
    manifest, schema, report = map(read_json, meta)
    require(all(x.get("dataset_id") == dataset and x.get("run_id") == run for x in (manifest, report)), "Handling ID mismatch")
    require(report.get("status") in {"PASS", "WARNING"} and all(report.get(k) == "PASS" for k in
            ("file_integrity", "lineage_integrity", "pytest_status", "reproducibility")), f"Unverified upstream run: {run}")
    expected = {(staging(dataset, run) / n).as_posix() for n in (*names, "lineage.parquet")}
    entries = manifest["outputs"]
    require(len(entries) == len(expected) and {e["path"] for e in entries} == expected, f"Unexpected outputs: {run}")
    verify(root, entries)
    normalize = lambda value: value.replace("list<item:", "list<element:")
    for name in (*names, "lineage.parquet"):
        path = safe(root, (staging(dataset, run) / name).as_posix())
        p = pq.ParquetFile(path)
        declared = schema["files"][name]
        require([(f.name, normalize(str(f.type)), f.nullable) for f in p.schema_arrow] ==
                [(f["column"], normalize(f["type"]), f["nullable"]) for f in declared], f"Schema mismatch: {name}")
        if name != "lineage.parquet":
            result = report["results"][name]
            require(result["status"] == "PASS" and p.metadata.num_rows == result["records"] > 0, f"Invalid upstream output: {name}")
    return manifest, [*entries, *(file_entry(p, root) for p in meta)]


def exact_input(root, manifest, suffix):
    matches = [e for e in manifest["inputs"] if e["path"].endswith("/" + suffix)]
    require(len(matches) == 1, f"Expected one DH-005 input: {suffix}")
    verify(root, matches)
    return safe(root, matches[0]["path"])


def preflight(root, args):
    """Check the exact DH-005 inputs, not merely a same-named file from another run."""
    nav, nav_evidence = handling(root, "navigation_building_link", args.navigation_run,
                                ("building_registry.parquet", "navigation_buildings.parquet",
                                 "navigation_building_parcel_mapping.parquet", "registry_navigation_mapping.parquet"))
    master, master_evidence = handling(root, "region_master", args.region_run,
                                      ("admin_region_master.parquet", "legal_region_master.parquet", "legal_admin_mapping.parquet"))
    sgis, sgis_evidence = handling(root, "region_master", args.sgis_run,
                                  ("sgis_admin_mapping.parquet", "admin_region_boundary.parquet"))
    verify(root, nav["inputs"])
    master_path = (staging("region_master", args.region_run) / "admin_region_master.parquet").as_posix()
    master_entry = next(e for e in master["outputs"] if e["path"] == master_path)
    for manifest in (nav, sgis):
        require(any(all(e.get(k) == master_entry[k] for k in ("path", "sha256", "bytes")) for e in manifest["inputs"]),
                "Selected admin master is not the exact upstream input")
    title = exact_input(root, nav, "molit_seoul_building_title_cleaned.parquet")
    basic = exact_input(root, nav, "molit_seoul_building_basic_cleaned.parquet")
    for p in (title, basic):
        meta = [read_json(p.parent / n) for n in ("manifest.json", "schema.json", "validation_report.json")]
        manifest, schema, report = meta
        require(manifest["run_id"] == report["run_id"] == p.parent.name and report["reference_period"] == PERIOD,
                f"Interim run mismatch: {p.name}")
        import pyarrow.parquet as pq
        pf = pq.ParquetFile(p)
        require(pf.metadata.num_rows == report["parquet_rows"] and
                [(f.name, str(f.type).replace("list<item:", "list<element:"), f.nullable) for f in pf.schema_arrow] ==
                [(f["name"], f["type"].replace("list<item:", "list<element:"), f["nullable"]) for f in schema["fields"]],
                f"Interim schema/count mismatch: {p.name}")
    evidence = {e["path"]: e for e in [*nav["inputs"], *nav_evidence, *master_evidence, *sgis_evidence]}
    return title, basic, list(evidence.values())


def load(path, columns):
    import pyarrow.parquet as pq
    return pq.read_table(path, columns=columns).to_pylist()


def run_preview(root, args):
    import pyarrow as pa
    import pyarrow.parquet as pq
    root = root.resolve()
    config_path = safe(root, "configs/building_composition_age.json")
    config = read_json(config_path)
    core.policy(config)
    run = token(args.run_id or new_run_id())
    folder = safe(root, f"validation/{DATASET}/preview/runs/{run}")
    with lock(folder.parent):
        require(not folder.exists(), "Run already exists; choose a new run ID")
        folder.mkdir(parents=True)
        report_path = folder / "preview_report.json"
        report = dict(dataset_id=DATASET, run_id=run, status="RUNNING", started_at=now_kst(),
                      policy_status=config["policy_status"], service_eligible=False,
                      pytest_status="NOT_RUN", reproducibility="NOT_RUN", full_lineage_validation="NOT_RUN")
        write_json_atomic(report_path, report)
        try:
            title, basic, evidence = preflight(root, args)
            evidence.append(file_entry(config_path, root))
            print("INPUT CHECK: PASS", flush=True)
            nav_base = safe(root, staging("navigation_building_link", args.navigation_run).as_posix())
            master_base = safe(root, staging("region_master", args.region_run).as_posix())
            registry = load(nav_base / "building_registry.parquet", REG_COLS)
            # Verify the basic registry identity against the exact interim source.
            basics = core.unique(load(basic, ["registry_pk", "record_id", "registry_kind_code", "reference_period"]), "registry_pk")
            require(len(basics) == len(registry) and all(
                r["registry_pk"] in basics and r["basic_record_id"] == basics[r["registry_pk"]]["record_id"]
                and r["registry_kind_code"] == basics[r["registry_pk"]]["registry_kind_code"]
                and basics[r["registry_pk"]]["reference_period"] == PERIOD for r in registry), "Basic registry lineage mismatch")
            del basics
            metrics, audit, counts = core.aggregate(
                registry, load(title, TITLE_COLS),
                load(nav_base / "registry_navigation_mapping.parquet", LINK_COLS),
                load(nav_base / "navigation_buildings.parquet", NAV_COLS),
                load(master_base / "admin_region_master.parquet", MASTER_COLS), config)
            del registry
            print("AGGREGATION COUNTS:", counts, flush=True)
            # Explicit output types protect nullable columns and preserve identifiers as strings.
            def table(rows, overrides):
                require(bool(rows), "Empty preview output")
                return pa.Table.from_pylist(rows, schema=pa.schema([
                    pa.field(k, overrides.get(k, pa.string())) for k in rows[0]]))
            metric_types = {k: pa.int64() for k in metrics[0] if k.endswith("_count")}
            metric_types.update({k: pa.float64() for k in ("type_share", "new_ratio", "old_ratio", "primary_use_coverage", "target_housing_type_share")})
            metric_types["reference_date"] = pa.date32()
            audit_types = {"approval_date": pa.date32(), "approval_year": pa.int64(),
                           "is_mixed_use": pa.bool_(), "type_aggregation_eligible": pa.bool_()}
            for name, rows, types in (("building_composition_age.parquet", metrics, metric_types),
                                      ("building_population_audit.parquet", audit, audit_types)):
                target = folder / name
                t = table(rows, types)
                pq.write_table(t, target, compression="zstd")
                require(pq.ParquetFile(target).metadata.num_rows == len(rows), f"Output count mismatch: {name}")
                del t
            # Recheck the evidence after computation. No upstream raw data is modified.
            verify(root, evidence)
            outputs = [file_entry(p, root) for p in sorted(folder.glob("*.parquet"))]
            denom = counts["eligible_main"]
            coverage = core.ratio(counts["primary_group_classified"], denom)
            print(f"PRIMARY GROUP COVERAGE: {coverage:.2%}" if coverage is not None else "PRIMARY GROUP COVERAGE: N/A", flush=True)
            report.update(primary_use_coverage=dict(denominator=denom,
                              numerator=counts["primary_group_classified"], rate=coverage,
                              target=config["primary_group_target"],
                              goal_met=coverage is not None and coverage >= config["primary_group_target"],
                              evidence="DRAFT_CONFIG_CODE_NAME_PAIR_NOT_OFFICIAL_VERIFICATION"),
                          type_classification_coverage=core.ratio(counts["type_classified"], denom),
                          target_housing_type_coverage=core.ratio(counts["target_housing_type_classified"], denom),
                          status="PREVIEW_COMPLETE", input_integrity="PASS", aggregation_reconciliation="PASS",
                          counts=counts, metric_rows=len(metrics), audit_rows=len(audit),
                          inputs=evidence, outputs=outputs,
                          blocked_dependencies=["DH-064/DH-039 spatial assignment not integrated",
                                                "DH-010 coordinate storage permission pending",
                                                "Age/type policy and independent service approvals pending"],
                          region_mapping_scope="VERIFIED_DH005_DIRECT_OR_MATCHED_NAVIGATION_ONLY",
                          upstream_scope="Direct consumed inputs and selected output manifests; not all ancestral raw sources")
            print("PREVIEW COMPLETE:", folder, flush=True)
            return report
        except Exception as exc:
            report.update(status="FAILED", error_type=type(exc).__name__, error=str(exc))
            raise
        finally:
            report["finished_at"] = now_kst()
            write_json_atomic(report_path, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DATA)
    parser.add_argument("--navigation-run", default=NAV_RUN)
    parser.add_argument("--region-run", default=REGION_RUN)
    parser.add_argument("--sgis-run", default=SGIS_RUN)
    parser.add_argument("--run-id")
    args = parser.parse_args()
    try:
        run_preview(args.data_root, args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"DH-065 FAILED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
