"""Cross-dataset verification for the Seoul region and housing handoff."""

import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from itertools import zip_longest
from math import isclose
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from pyproj import CRS

from data.common.manifest import file_entry
from data.common.promotion import require, verify
from data.handling.housing.building_composition_age import age_class
from data.integration.link_navigation_buildings import PARCEL_KEY, key_matches
from data.integration.map_sgis_admin_dongs import YONGSIN, YONGSIN_SPLIT_DATE, YONGSIN_SUCCESSORS, assign_admin_points
from shapely import from_wkb


def rows(path, columns=None):
    return (r for batch in pq.ParquetFile(path).iter_batches(columns=columns) for r in batch.to_pylist())


def index(records, key):
    result = {}
    for row in records:
        value = row[key]
        require(value and value not in result, f"NULL or duplicate {key}")
        result[value] = row
    return result


def verify_dependency(root, manifest, path):
    entry = file_entry(path, root)
    require(entry in manifest["inputs"], f"Run did not use the selected input: {entry['path']}")


def lineage_equal(first, repeat, first_id, repeat_id):
    """Compare paths that contain a run ID without loading the full lineage into memory."""
    left, right = pq.ParquetFile(first), pq.ParquetFile(repeat)
    if left.schema_arrow != right.schema_arrow or left.metadata.num_rows != right.metadata.num_rows:
        return False
    for a, b in zip_longest(left.iter_batches(), right.iter_batches()):
        if a is None or b is None or a.num_rows != b.num_rows:
            return False
        for field in a.schema.names:
            array = a[field]
            if field in {"input_file", "output_file"}:
                array = pc.replace_substring(array, f"/runs/{first_id}/", f"/runs/{repeat_id}/")
            if not array.equals(b[field]):
                return False
    return True


def compare_runs(first, repeat):
    require(first["manifest"]["inputs"] == repeat["manifest"]["inputs"], "Compared runs use different input evidence")
    require({k: v for k, v in first["context"].items() if k != "run_id"} ==
            {k: v for k, v in repeat["context"].items() if k != "run_id"},
            "Compared runs use different code, configuration or environment")
    require(first["files"].keys() == repeat["files"].keys(), "Compared output sets differ")
    differences = []
    for name, (path, fingerprint) in first["files"].items():
        right, other = repeat["files"][name]
        if fingerprint == other:
            continue
        if name == "lineage.parquet" and lineage_equal(path, right, first["run_id"], repeat["run_id"]):
            continue
        differences.append(name)
    require(not differences, f"Reproduction output hashes differ: {differences}")
    return {"status": "PASS", "files": sorted(first["files"]), "lineage_paths_normalized": "lineage.parquet" in first["files"]}


def region_checks(admin_path, legal_path, crosswalk_path, sgis_path, boundary_path):
    admin = index(rows(admin_path), "admin_dong_id")
    legal = index(rows(legal_path), "legal_dong_code")
    require(len(admin) == 427 and len({a["sigungu_code"] for a in admin.values()}) == 25, "Seoul region coverage mismatch")
    for row in rows(crosswalk_path):
        a, l = admin.get(row["admin_dong_id"]), legal.get(row["legal_dong_code"])
        require(a and l and a["sigungu_code"] == l["sigungu_code"]
                and row["admin_region_code_version"] == a["region_code_version"]
                and row["legal_region_code_version"] == l["region_code_version"], "Invalid #79 jurisdiction reference")
    mapping = index(rows(sgis_path), "handled_record_id")
    pairs = {(r["sgis_code"], r["admin_dong_id"]) for r in mapping.values()}
    require(len(pairs) == len(mapping) and all(r["mapping_status"] == "MATCHED"
            and r["admin_dong_id"] in admin and len(r["sgis_code"]) == 8 and r["sgis_code"].isdigit()
            and r["admin_reference_date"] == admin[r["admin_dong_id"]]["reference_date"]
            and r["admin_code_version"] == admin[r["admin_dong_id"]]["region_code_version"]
            and (r["overlap_share"] is None or 0 <= r["overlap_share"] <= 1) for r in mapping.values()),
            "Invalid #81 code pairs")
    split = [r for r in mapping.values() if r["sgis_code"] == YONGSIN]
    require({r["admin_dong_id"] for r in split} == YONGSIN_SUCCESSORS
            and all(r["effective_from"] == YONGSIN_SPLIT_DATE and r["sgis_reference_date"] < YONGSIN_SPLIT_DATE
                    for r in split), "Yongsin split evidence differs")
    table = pq.read_table(boundary_path)
    geo = json.loads(table.schema.metadata[b"geo"])
    require(CRS.from_json_dict(geo["columns"]["geometry"]["crs"]).to_epsg() == 4326, "Unexpected boundary CRS")
    boundaries = index(table.to_pylist(), "admin_dong_id")
    require(boundaries.keys() == admin.keys(), "Boundary code coverage differs from #79")
    points = []
    for code, row in boundaries.items():
        geometry = from_wkb(row["geometry"])
        require(row["geometry_source"] == "ADMIN_BOUNDARY" and row["admin_code_reference_date"] == admin[code]["reference_date"]
                and row["reference_date"].isoformat() == row["boundary_version"]
                and row["region_code_version"] == admin[code]["region_code_version"]
                and geometry.geom_type in {"Polygon", "MultiPolygon"}
                and geometry.is_valid and not geometry.is_empty and row["mapping_record_ids"]
                and all(rid in mapping and mapping[rid]["admin_dong_id"] == code for rid in row["mapping_record_ids"]),
                "Invalid or historically reused administrative boundary")
        if code in YONGSIN_SUCCESSORS:
            points.append(geometry.representative_point())
    assigned = set(assign_admin_points(list(boundaries.values()), points))
    require(assigned == {(code, "MATCHED") for code in YONGSIN_SUCCESSORS}, "Successor interior-point check failed")
    return {"admin_codes": len(admin), "legal_codes": len(legal), "official_sgis_pairs": len(mapping),
            "boundary_codes": len(boundaries), "successor_codes": sorted(YONGSIN_SUCCESSORS)}, admin


def building_and_parcel_checks(registry, navigation, linkage, building_parcels, parcels, relations):
    nav = {r["building_mgmt_no"] for r in rows(navigation, ["building_mgmt_no"])}
    reg = {r["registry_pk"] for r in rows(registry, ["registry_pk"])}
    require(None not in nav and None not in reg and "" not in nav and "" not in reg
            and len(nav) == pq.ParquetFile(navigation).metadata.num_rows
            and len(reg) == pq.ParquetFile(registry).metadata.num_rows, "NULL or duplicate #82 identity")
    links = index(rows(linkage, ["registry_pk", "building_mgmt_no", "mapping_status"]), "registry_pk")
    require(links.keys() == reg, "Registry linkage changes the population")
    for records in (links.values(), rows(building_parcels, ["building_mgmt_no", "mapping_status"])):
        require(all((r["building_mgmt_no"] in nav) if r["mapping_status"] == "MATCHED"
                    else r["building_mgmt_no"] is None for r in records), "Unconfirmed building entered linkage")
    keys = {r["parcel_key"] for r in rows(parcels, ["parcel_key"])}
    require(len(keys) == pq.ParquetFile(parcels).metadata.num_rows and all(key_matches(k, PARCEL_KEY) for k in keys),
            "Invalid or duplicate #83 parcel key")
    require(all(r["parcel_key"] in keys and (r["registry_pk"] is None or r["registry_pk"] in reg)
                and (r["building_mgmt_no"] is None or r["building_mgmt_no"] in nav)
                for r in rows(relations, ["parcel_key", "registry_pk", "building_mgmt_no"])),
            "Missing parcel relationship reference")
    return {"registry": len(reg), "navigation": len(nav), "parcels": len(keys)}, keys


def source_exclusion(row, districts):
    """Independently check the #84 selection contract against the source ledger."""
    if row["sido_code"] != "11" or row["sigungu_code"] not in districts:
        return "UNVERIFIED_UPPER_REGION"
    if row["housing_type"] not in {"APARTMENT", "DETACHED", "MULTI_FAMILY", "OFFICETEL"} or row["rent_type"] not in {
        "JEONSE", "MONTHLY_RENT",
    }:
        return "UNRECOGNIZED_HOUSING_OR_RENT_TYPE"
    if row["contract_type"] != "NEW":
        return "RENEWAL" if row["contract_type"] == "RENEWAL" else "UNKNOWN_CONTRACT_TYPE"
    if row["cancellation_status"] == "CANCELLED":
        return "CANCELLED"
    if row["quality_status"] not in {"PASS", "WARNING"}:
        return "SOURCE_QUALITY"
    deposit, rent = row["deposit_won"], row["monthly_rent_won"]
    if type(deposit) is not int or deposit < 0:
        return "INVALID_PRICE"
    if row["rent_type"] == "JEONSE":
        return None if deposit > 0 and rent in (None, 0) else "INVALID_PRICE"
    return None if type(rent) is int and rent > 0 else "INVALID_PRICE"


def price_checks(source, ledger, samples, benchmarks, keys, admin):
    ids = {r["record_id"] for r in rows(source, ["record_id"])}
    records = index(rows(ledger, ["record_id", "handled_record_id", "parcel_key", "admin_dong_id", "admin_match_status",
                                 "contract_date", "contract_type", "rent_type", "deposit_won", "monthly_rent_won",
                                 "sigungu_code", "housing_type", "sido_code", "cancellation_status",
                                 "quality_status"]), "record_id")
    require(records.keys() == ids and len(ids) == pq.ParquetFile(source).metadata.num_rows,
            "#83 did not preserve the original transactions")
    require(all((r["parcel_key"] is None or r["parcel_key"] in keys)
                and (r["admin_dong_id"] in admin if r["admin_match_status"] == "MATCHED" else r["admin_dong_id"] is None)
                for r in records.values()), "Unverified parcel or administrative assignment")
    groups = defaultdict(list)
    sample_ids = set()
    districts = {a["sigungu_code"] for a in admin.values()}
    for row in rows(samples):
        key = row["record_id"]
        require(key in records and key not in sample_ids, "Unexpected or duplicate #84 transaction")
        sample_ids.add(key)
        orig = records[key]
        require(row["source_transaction_id"] == orig["handled_record_id"] and row["period"] == orig["contract_date"].isoformat()[:7]
                and all(row[k] == orig[k] for k in ("contract_type", "rent_type", "deposit_won", "sigungu_code",
                                                   "housing_type", "sido_code", "admin_dong_id", "cancellation_status"))
                and row["monthly_rent_won"] == (None if row["rent_type"] == "JEONSE" else orig["monthly_rent_won"]),
                "Sample differs from its original price pair or region")
        reason = source_exclusion(orig, districts)
        require(row["exclusion_reason"] == reason and row["sample_status"] == ("EXCLUDED" if reason else "INCLUDED"),
                "Sample disposition differs from the source transaction")
        if row["sample_status"] == "INCLUDED":
            require(row["contract_type"] == "NEW" and row["cancellation_status"] != "CANCELLED"
                    and row["sido_code"] == "11" and row["sigungu_code"] in districts,
                    "Ineligible transaction included")
            require((row["rent_type"] == "JEONSE" and row["deposit_won"] > 0 and orig["monthly_rent_won"] in (None, 0))
                    or (row["rent_type"] == "MONTHLY_RENT" and row["deposit_won"] >= 0 and row["monthly_rent_won"] > 0),
                    "Invalid included price")
        if row["sido_code"] == "11" and row["sigungu_code"] in districts:
            for scope, code in (("SIDO", "11"), ("SIGUNGU", row["sigungu_code"])):
                groups[scope, code, row["period"], row["housing_type"], row["rent_type"]].append(row)
    require(sample_ids == ids, "#84 sample output dropped source transactions")
    money = Decimal("0.01")
    metric_keys = set()
    for result in rows(benchmarks):
        key = tuple(result[k] for k in ("region_level", "region_code", "period", "housing_type", "rent_type"))
        require(key not in metric_keys and result["contract_scope"] == "NEW", "Duplicate or mixed benchmark group")
        metric_keys.add(key)
        group = groups[key]
        selected = [r for r in group if r["sample_status"] == "INCLUDED"]
        n = len(selected)
        require(result["source_count"] == len(group) and result["n"] == n
                and result["excluded_count"] == len(group) - n
                and result["admin_unmatched_count"] == sum(r["admin_dong_id"] is None for r in selected),
                f"Benchmark count mismatch: {key}")
        for label, field in (("deposit", "deposit_won"), ("rent", "monthly_rent_won")):
            values = sorted(r[field] for r in selected if r[field] is not None)
            total = len(values)
            mean = (Decimal(sum(values)) / total).quantize(money, rounding=ROUND_HALF_UP) if values else None
            median = (Decimal(values[(total - 1) // 2] + values[total // 2]) / 2).quantize(
                money, rounding=ROUND_HALF_UP) if values else None
            require((mean, median) == (result[f"mean_{label}_won"], result[f"median_{label}_won"]),
                    f"Benchmark recomputation differs: {key}/{label}")
    require({key for key, group in groups.items() if any(r["sample_status"] == "INCLUDED" for r in group)} <= metric_keys,
            "Missing eligible benchmark group")
    return {"transactions": len(ids), "benchmark_groups": len(metric_keys)}


def zip_member(z, name):
    require(sum(i.filename == name for i in z.infolist()) == 1, f"Missing or duplicate archive entry: {name}")
    return z.getinfo(name)


def building_preview(z, checked_id, repeat_id, policy_path, admin, registry_path):
    base = "building_composition_age/preview"
    prefix = f"{base}/verification/{checked_id}"
    with z.open(zip_member(z, f"{prefix}/output_validation.json")) as f:
        validation = json.load(f)
    with z.open(zip_member(z, f"{prefix}/review_package/manifest.json")) as f:
        manifest = json.load(f)
    with z.open(zip_member(z, f"{prefix}/review_package/validation_report.json")) as f:
        package_report = json.load(f)
    require(all(j["run_id"] == checked_id and j["repeat_id"] == repeat_id for j in
                (validation, manifest, package_report)) and validation["status"] == "PASS", "Invalid #85 review pair")
    expected = {Path(e["path"]).name: e["sha256"] for e in manifest["preview_outputs"]}
    policy_ref = [e for e in manifest["inputs"] if Path(e["path"]).name == policy_path.name]
    require(len(policy_ref) == 1, "Missing original #85 policy fingerprint")
    with policy_path.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == policy_ref[0]["sha256"], "#85 policy file differs")
    config = json.loads(policy_path.read_text(encoding="utf-8"))
    selected = {}
    for name in ("building_composition_age.parquet", "building_population_audit.parquet"):
        for run in (checked_id, repeat_id):
            member = zip_member(z, f"{base}/runs/{run}/{name}")
            with z.open(member) as f:
                require(hashlib.file_digest(f, "sha256").hexdigest() == expected[name] == validation["output_sha256"][name],
                        f"#85 result hash differs: {run}/{name}")
            if run == checked_id:
                selected[name] = member
    with z.open(selected["building_composition_age.parquet"]) as f:
        metrics = pq.read_table(pa.BufferReader(f.read())).to_pylist()
    with z.open(selected["building_population_audit.parquet"]) as f:
        audit = pq.ParquetFile(pa.BufferReader(f.read()))
    ref = metrics[0]["reference_date"]
    registry_keys = {r["registry_pk"]: r["handled_record_id"] for r in rows(
        registry_path, ["registry_pk", "handled_record_id"])}
    scope = defaultdict(Counter)
    seen = set()
    for batch in audit.iter_batches():
        for r in batch.to_pylist():
            key = r["registry_pk"]
            require(key not in seen and registry_keys.get(key) == r["registry_handled_record_id"], "Invalid #85 registry population")
            seen.add(key)
            if r["disposition"] != "INCLUDED":
                continue
            dong = r["admin_dong_id"]
            require(dong in admin, "#85 included a building without an assigned dong")
            age = age_class(r, ref, config["new_years"], config["old_years"])
            require(age == r["age_status"], "#85 age bucket differs from the supplied policy")
            for kind in ("ALL", r["housing_type"] or "UNCLASSIFIED"):
                c = scope[dong, kind]
                c["total"] += 1
                c["classified"] += bool(r["housing_type"])
                c[age] += 1
    require(seen == registry_keys.keys(), "#85 did not account for all #82 buildings")
    checked = set()
    for metric in metrics:
        dong, kind = metric["admin_dong_id"], metric["housing_type"]
        require((dong, kind) not in checked and dong in admin and metric["reference_date"] == ref
                and metric["region_code_version"] == admin[dong]["region_code_version"], "Invalid #85 aggregate identity or edition")
        checked.add((dong, kind))
        c, total = scope[dong, kind], scope[dong, "ALL"]
        valid = sum(c[k] for k in ("NEW", "MIDDLE", "OLD"))
        require((metric["building_count"], metric["classified_count"], metric["valid_approval_count"],
                 metric["new_count"], metric["old_count"]) ==
                (c["total"], total["classified"], valid, c["NEW"], c["OLD"]), "#85 aggregate counts differ")
        for field, numerator, denominator in (
            ("new_ratio", c["NEW"], valid), ("old_ratio", c["OLD"], valid),
            ("type_share", c["total"], total["classified"] if kind != "ALL" else 0),
        ):
            value = metric[field]
            require((value is None) if not denominator else (value is not None and isclose(value, numerator / denominator)),
                    f"#85 aggregate denominator differs: {field}")
    require({(code, "ALL") for code in admin} <= checked, "Missing #85 administrative coverage")
    return {"run_id": checked_id, "repeat_id": repeat_id, "output_validation": validation["status"],
            "review_package_status": package_report["status"], "policy_status": validation["policy_status"],
            "full_lineage_validation": validation.get("full_lineage_validation", "NOT_RUN"),
            "metric_rows": len(metrics), "population_rows": len(seen)}
