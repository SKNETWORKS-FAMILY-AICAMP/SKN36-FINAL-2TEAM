"""Assemble local recommendation candidates from explicit, immutable snapshots.

No collection, spatial remapping, S3 upload, database load, or approval.
This is the local assembly stage; run_handling_integration retains S3 duties.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re

import pandas as pd

KEY = "admin_dong_id"
RENT_KEY = [KEY, "period", "housing_type", "rent_type"]
HOUSE_KEY = [KEY, "housing_type"]
HOUSING_TYPES = {"APARTMENT", "DETACHED", "MULTI_FAMILY", "OFFICETEL"}
HOUSE_SCOPES = HOUSING_TYPES | {"ALL", "OTHER"}
RENT_TYPES = {"JEONSE", "MONTHLY_RENT"}
SAFETY_COLS = ["cctv_observed_record_count", "cctv_observed_unit_count", "emergency_bells_observed_record_count"]
HOUSING_COLS = ["eligible_building_count", "classified_count", "unclassified_count", "valid_approval_count", "new_count", "old_count", "new_ratio", "old_ratio", "primary_use_coverage"]
EXCLUDED = ("security_lights", "street_lights")
FEATURES = "admin_dong_features_candidate.parquet"
HOUSING = "building_composition_age.parquet"
RENT = "admin_dong_rent_stats.parquet"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def checked_keys(df, key):
    require(df[key].notna().all().all() and not df.duplicated(key).any(), "Invalid or duplicate key: " + str(key))
    ids = df[KEY].astype("string")
    require(ids.str.fullmatch(r"11\d{8}").all(), "Invalid Seoul admin code")
    return set(ids)


def assemble_features(region, safety, housing, rent, *, min_sample=30):
    region, safety, housing, rent = (x.copy() for x in (region, safety, housing, rent))
    for df in (region, safety, housing, rent):
        df[KEY] = df[KEY].astype("string")
        require(not any(any(x in c.lower() for x in EXCLUDED) for c in df.columns), "Excluded lighting column")
    ids = checked_keys(region, [KEY])
    require(len(ids) == 427, "Expected 427 Seoul dongs")
    require(checked_keys(safety, [KEY]) == ids and set(safety.columns) == {KEY, *SAFETY_COLS}, "Safety coverage/schema mismatch")
    require(checked_keys(housing, HOUSE_KEY) == ids and set(housing.housing_type) == HOUSE_SCOPES and len(housing) == len(ids) * len(HOUSE_SCOPES), "Housing coverage mismatch")
    require(housing.policy_status.eq("DRAFT").all(), "Housing policy changed: review required")
    versions = set(region.region_code_version.dropna())
    require(len(versions) == 1 and region.region_code_version.notna().all() and housing.region_code_version.notna().all() and set(housing.region_code_version) == versions, "Housing region version mismatch")
    require(checked_keys(rent, RENT_KEY) == ids and set(rent.housing_type) == HOUSING_TYPES and set(rent.rent_type) == RENT_TYPES, "Rent coverage mismatch")
    periods = set(rent.period)
    require(bool(periods) and all(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", str(p)) for p in periods), "Invalid period")
    require(len(rent) == len(ids) * len(periods) * len(HOUSING_TYPES) * len(RENT_TYPES), "Incomplete rent grid")
    require(rent.contract_scope.eq("NEW").all(), "Non-new contracts")
    require(rent.n.notna().all() and rent.estimated_n.notna().all() and rent.n.ge(0).all() and rent.estimated_n.between(0, rent.n).all(), "Invalid sample counts")
    expected = rent.n.map(lambda n: "EMPTY" if n == 0 else "INSUFFICIENT" if n < min_sample else "SUFFICIENT")
    require(rent.sample_status.eq(expected).all(), "Sample status mismatch")
    ref = pd.to_datetime(region.reference_date)
    rent_ref = pd.to_datetime(rent.geography_reference_date)
    require(ref.notna().all() and rent_ref.notna().all() and ref.nunique() == 1 and set(ref) == set(rent_ref), "Rent geography date mismatch")
    # Geography/date equality is supplemented by exact upstream file hashes in run().
    overall = housing.loc[housing.housing_type.eq("ALL"), [KEY, *HOUSING_COLS]].rename(columns={c: "housing_" + c for c in HOUSING_COLS})
    require(len(overall) == len(ids) and overall[KEY].is_unique, "Missing overall housing rows")
    feature_sets = [set(df.columns) - {KEY} for df in (region, safety, overall)]
    require(sum(map(len, feature_sets)) == len(set.union(*feature_sets)), "Overlapping feature columns")
    result = region.merge(safety, on=KEY, validate="one_to_one").merge(overall, on=KEY, validate="one_to_one").sort_values(KEY).reset_index(drop=True)
    require(result.shape == (427, 39), "Unexpected regional feature shape")
    return result


def run(root, *, region_run, safety_run, housing_first_run, housing_run, rent_run):
    import pyarrow.parquet as pq
    from data.common.manifest import file_entry, new_run_id, now_kst, read_json, sha256_file, write_json_atomic
    from data.common.promotion import safe, staging, token, verify
    from data.pipelines.audit_handling_runs import audit_one

    root = Path(root).resolve()
    for value in (region_run, safety_run, housing_first_run, housing_run, rent_run):
        token(value)
    require(housing_run != housing_first_run, "Distinct housing repeat required")
    base = root / "storage/.runs"
    region_dir = base / "handling_integration" / region_run
    safety_dir = base / "safety_handling" / safety_run
    housing_dir = root / "validation/building_composition_age/preview/runs"
    rent_dir = root / "validation/admin_dong_rent/handling/runs" / rent_run
    inputs = {}

    def remember(path):
        entry = file_entry(path, root)
        old = inputs.get(entry["path"])
        require(old is None or old == entry, "Input changed during assembly")
        inputs[entry["path"]] = entry
        return entry

    def control(path):
        before = remember(path)
        doc = read_json(path)
        require(remember(path) == before, "Control changed")
        return doc

    def listed(entries, name):
        found = [e for e in entries if Path(e["path"]).name == name]
        require(len(found) == 1, "Expected unique evidence: " + name)
        return found[0]

    def checked(entry):
        path = safe(root, entry["path"])
        require(remember(path) == entry, "Input hash/size mismatch: " + entry["path"])
        return path

    def snapshot(folder, run_id, status):
        m = control(folder / "manifest.json")
        require(m["run_id"] == run_id and m["status"] == status and m["service_eligible"] is False, "Invalid local candidate snapshot")
        verify(root, m["inputs"] + m["outputs"])
        return m

    rm = snapshot(region_dir, region_run, "PARTIAL_INTEGRATION")
    sm = snapshot(safety_dir, safety_run, "PREVIEW_COMPLETE")
    require(rm["dataset_id"] == "admin_dong_features_candidate" and sm["dataset_id"] == "safety_reference_candidate", "Unexpected candidate dataset")
    require(set(sm["excluded_datasets"]) == set(EXCLUDED), "Safety exclusion policy missing")
    require(not any(any(x in e["path"].lower() for x in EXCLUDED) for e in sm["inputs"] + sm["outputs"]), "Excluded safety dataset in snapshot")
    region_path = checked(listed(rm["outputs"], FEATURES))
    safety_path = checked(listed(sm["outputs"], "safety_dong_features_candidate.parquet"))

    # Reuse the verified region snapshot rather than inferring equivalent geography from IDs.
    geography = {}
    for name in ("admin_region_master.parquet", "admin_region_boundary.parquet"):
        entry = listed(rm["inputs"], name)
        require(entry == listed(sm["inputs"], name), "Safety geography mismatch: " + name)
        geography[name] = checked(entry)

    hp = []
    for rid in (housing_first_run, housing_run):
        folder = housing_dir / rid
        h = control(folder / "preview_report.json")
        require(h["run_id"] == rid and h["status"] == "PREVIEW_COMPLETE" and h["service_eligible"] is False, "Invalid housing preview")
        verify(root, h["outputs"])
        for name, path in geography.items():
            require(listed(h["inputs"], name) == file_entry(path, root), "Housing geography mismatch: " + name)
        hp.append(checked(listed(h["outputs"], HOUSING)))
    require(sha256_file(hp[0]) == sha256_file(hp[1]), "Housing metric repeat mismatch")

    # The common native audit is authoritative; do not construct a substitute approval.
    audit = audit_one("admin_dong_rent", rent_run, root=root)
    require(audit["status"] in {"VERIFIED_PENDING_APPROVAL", "VERIFIED_PROMOTION_READY"}, "Rent audit blocked")
    for name, expected in audit["control_sha256"].items():
        path = rent_dir.parent.parent / name if name == "service_eligibility.json" else rent_dir / name
        require(remember(path)["sha256"] == expected, "Rent control changed")
    rent_manifest = control(rent_dir / "manifest.json")
    for name, path in geography.items():
        require(listed(rent_manifest["inputs"], name) == file_entry(path, root), "Rent geography mismatch: " + name)
    rent_path = checked(listed(rent_manifest["outputs"], RENT))
    context = control(rent_dir / "run_context.json")
    require(context["settings"]["min_sample"] == 30, "Sample policy changed: review required")
    result = assemble_features(pd.read_parquet(region_path), pd.read_parquet(safety_path), pd.read_parquet(hp[1]), pd.read_parquet(rent_path))

    # Reference existing tables; no unnecessary duplication of large Parquet files.
    tables = {
        "building_composition_age": (hp[1], HOUSE_KEY),
        "admin_dong_rent_stats": (rent_path, RENT_KEY),
        "admin_region_master": (geography["admin_region_master.parquet"], [KEY]),
        "admin_region_boundary": (geography["admin_region_boundary.parquet"], [KEY]),
    }
    for name in ("crime_district_reference", "crime_city_reference", "police_district_reference"):
        tables[name] = (checked(listed(sm["outputs"], name + ".parquet")), ["record_id"])
    amenity_report_path = checked(listed(rm["inputs"], "amenity_final_validation_report.json"))
    amenity_report = control(amenity_report_path)
    quality = amenity_report_path.parent / "amenity_dong_feature_quality.parquet"
    require(amenity_report["status"] == "AMENITY_FINAL_HANDLING_VALIDATED", "Invalid amenity report")
    require(remember(quality)["sha256"] == amenity_report["output_sha256"][quality.name], "Amenity quality hash mismatch")
    qkeys = pd.read_parquet(quality, columns=[KEY, "service_category_code"])
    require(checked_keys(qkeys, [KEY, "service_category_code"]) == set(result[KEY]) and len(qkeys) == 427 * 17 and qkeys.service_category_code.nunique() == 17, "Amenity quality grid mismatch")
    # The quality table is a companion reference, not a second wide feature table.
    tables["amenity_dong_feature_quality"] = (quality, [KEY, "service_category_code"])

    def reference(path, key):
        parquet = pq.ParquetFile(path)
        keys = pd.read_parquet(path, columns=key)
        require(keys[key].notna().all().all() and not keys.duplicated(key).any(), "Invalid table reference key: " + path.name)
        return {**file_entry(path, root), "rows": parquet.metadata.num_rows, "columns": parquet.metadata.num_columns, "key": key}

    references = {name: reference(path, key) for name, (path, key) in tables.items()}
    verify(root, list(inputs.values()))
    out = base / "handling_integration" / new_run_id()
    out.mkdir(parents=True, exist_ok=False)
    target = out / FEATURES
    result.to_parquet(target, index=False, compression="zstd")
    pd.testing.assert_frame_equal(result, pd.read_parquet(target))
    references["admin_dong_features"] = reference(target, [KEY])
    report = {
        "dataset_id": "regional_recommendation_candidates", "run_id": out.name,
        "status": "REGIONAL_CANDIDATE_ASSEMBLED", "created_at": now_kst(),
        "rows": len(result), "columns": len(result.columns), "service_eligible": False,
        "s3_written": False, "rds_written": False, "promotion_performed": False,
        "scope": "LOCAL_CANDIDATE_ASSEMBLY_NOT_SERVICE_RELEASE",
        "source_runs": {"region": region_run, "safety": safety_run, "housing_first": housing_first_run, "housing_repeat": housing_run, "rent": rent_run},
        "rent_audit": audit, "housing_policy_status": "DRAFT", "excluded_datasets": list(EXCLUDED),
        "inputs": list(inputs.values()), "outputs": [file_entry(target, root)], "candidate_tables": references,
        "blockers": ["INDEPENDENT_SERVICE_APPROVAL_REQUIRED", "SOURCE_STORAGE_PERMISSION_REVIEW_REQUIRED", "HOUSING_POLICY_DRAFT", "SAFETY_DUPLICATE_REVIEW_AND_POLICE_CRS_PENDING", "CANDIDATE_ASSEMBLY_IS_NOT_FULL_ANCESTRAL_REPRODUCIBILITY"],
    }
    write_json_atomic(out / "manifest.json", report)
    print("REGIONAL ASSEMBLY: PASS")
    for name, info in references.items():
        print(f"{name} | {info['rows']:,} rows | {info['columns']} columns")
    print("RENT AUDIT:", audit["status"])
    print("SERVICE_ELIGIBLE: False")
    print("REPORT:", out / "manifest.json")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path(__file__).resolve().parents[1])
    for name in ("region-run", "safety-run", "housing-first-run", "housing-run", "rent-run"):
        parser.add_argument("--" + name, required=True)
    args = vars(parser.parse_args(argv))
    root = args.pop("data_root")
    run(root, **args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
