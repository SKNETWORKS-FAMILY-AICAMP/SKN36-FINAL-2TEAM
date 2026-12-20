"""Resolve DH-005 relationships from preprocessed Seoul records."""

import re
from collections import defaultdict
from math import isfinite

from data.common.promotion import require


BUILDING_KINDS = {"2", "3"}
BUILDING_NO = re.compile(r"[0-9]{25}")
PARCEL_KEY = re.compile(r"11[0-9]{8}[01][0-9]{8}")
ROAD_KEY = re.compile(r"(11[0-9]{10}):([0-3]):([0-9]{1,5}):([0-9]{1,5})")


def index_unique(rows, key):
    index = {}
    for row in rows:
        value = row[key]
        require(isinstance(value, str) and value and value not in index,
                f"Missing, non-string or duplicate {key}: {value!r}")
        index[value] = row
    return index


def key_matches(value, pattern):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def road_key(row):
    value = row.get("road_address_key")
    if not key_matches(value, ROAD_KEY) or row.get("road_address_key_status") != "VALID":
        return None
    code, level, main, sub = value.split(":")
    return (code, level, int(main), int(sub)) if int(main) else None


def navigation_evidence(buildings, parcels):
    """Keep every source parcel occurrence and index only verified relationships."""
    roads, by_parcel = defaultdict(set), defaultdict(set)
    groups = defaultdict(list)
    for bid, row in buildings.items():
        require(key_matches(bid, BUILDING_NO) and bid.startswith("11"),
                f"Invalid Seoul navigation building number: {bid!r}")
        if road := road_key(row):
            roads[road].add(bid)
    for row in parcels:
        bid, parcel = row["building_mgmt_no"], row["parcel_key"]
        building = buildings.get(bid)
        if not key_matches(bid, BUILDING_NO) or not key_matches(parcel, PARCEL_KEY):
            status, reason = "UNVERIFIED", "INVALID_BUILDING_OR_PARCEL_KEY"
        elif building is None:
            status, reason = "UNMATCHED", "BUILDING_NUMBER_NOT_FOUND"
        elif not road_key(row) or not road_key(building):
            status, reason = "UNVERIFIED", "ROAD_KEY_UNVERIFIED"
        elif road_key(row) != road_key(building) or row["sigungu_code"] != building["sigungu_code"]:
            status, reason = "CONFLICT", "PARCEL_BUILDING_ADDRESS_CONFLICT"
        else:
            status, reason = "MATCHED", "BUILDING_NUMBER_ROAD_AND_DISTRICT"
        groups[bid, parcel, status, reason].append(row["record_id"])
    # Conflicting observations of the same relationship cannot establish a match.
    disputed = {(bid, parcel) for bid, parcel, status, _ in groups
                if status in {"CONFLICT", "UNVERIFIED"}}
    for bid, parcel, status, reason in list(groups):
        if status == "MATCHED":
            if (bid, parcel) in disputed:
                groups[bid, parcel, "CONFLICT", "MIXED_PARCEL_RELATION_EVIDENCE"].extend(
                    groups.pop((bid, parcel, status, reason)))
            else:
                by_parcel[parcel].add(bid)
    return roads, by_parcel, groups


def registry_decision(basic, title, buildings, roads, by_parcel, registry_road_counts):
    """One disposition per registry PK. A parcel alone identifies candidate buildings."""
    if basic["registry_kind_code"] not in BUILDING_KINDS:
        return None, [], "NOT_APPLICABLE", "NON_BUILDING_REGISTRY_KIND"

    inputs = (basic, title) if title else (basic,)
    numbers = {row["building_mgmt_no"] for row in inputs
               if row.get("building_mgmt_no_status") == "VALID"}
    road = road_key(basic)
    parcel = basic.get("parcel_key")
    if basic.get("parcel_key_status") != "VALID" or not key_matches(parcel, PARCEL_KEY):
        parcel = None
    road_ids = roads.get(road, set())
    parcel_ids = by_parcel.get(parcel, set())
    existing_numbers = numbers & buildings.keys()
    candidates = sorted(existing_numbers | road_ids | parcel_ids)
    if (len(numbers) > 1 or any(row.get("building_mgmt_no_status") == "CONFLICT" for row in inputs)
            or any(basic.get(f"{key}_status") == "CONFLICT"
                   for key in ("road_address_key", "parcel_key", "legal_dong_code"))):
        return None, candidates, "CONFLICT", "REGISTRY_EVIDENCE_CONFLICT"

    if numbers:
        number = next(iter(numbers))
        if number not in buildings:
            return None, candidates, "CONFLICT", "VERIFIED_NUMBER_NOT_FOUND"
        building = buildings[number]
        if (building["sigungu_code"] != basic["sigungu_code"]
                or (road and number not in road_ids) or (parcel_ids and number not in parcel_ids)):
            return None, candidates, "CONFLICT", "NUMBER_ADDRESS_CONFLICT"
        return number, candidates, "MATCHED", "VERIFIED_BUILDING_NUMBER"

    if road_ids and parcel_ids and not (road_ids & parcel_ids):
        return None, candidates, "CONFLICT", "ROAD_PARCEL_CANDIDATES_DISAGREE"
    if len(road_ids) == 1 and registry_road_counts[road] == 1:
        number = next(iter(road_ids))
        if buildings[number]["sigungu_code"] != basic["sigungu_code"]:
            return None, candidates, "CONFLICT", "ROAD_DISTRICT_CONFLICT"
        if not parcel or number in parcel_ids:
            return number, candidates, "MATCHED", "ROAD_AND_PARCEL" if parcel else "UNIQUE_ROAD"
    if len(candidates) > 1 or (road_ids and registry_road_counts[road] > 1):
        return None, candidates, "MULTIPLE_CANDIDATES", "AMBIGUOUS_BUILDING_EVIDENCE"
    if candidates:
        return None, candidates, "UNVERIFIED", "INSUFFICIENT_BUILDING_EVIDENCE"
    return None, [], "UNMATCHED", "NO_VERIFIED_CANDIDATE"


def coordinate_status(row, point):
    """Audit existing coordinates without emitting new coordinates or claiming storage rights."""
    lon, lat = row[f"{point}_lon"], row[f"{point}_lat"]
    if lon is None and lat is None:
        return "MISSING" if row[f"{point}_status"] == "NOT_PROVIDED" else "INVALID"
    if (row[f"{point}_status"] != "VALID"
            or row["coordinate_source_crs"] != "EPSG:5179"
            or row["coordinate_target_crs"] != "EPSG:4326"
            or lon is None or lat is None or not isfinite(lon) or not isfinite(lat)
            or not (-180 <= lon <= 180 and -90 <= lat <= 90)):
        return "INVALID"
    return "VALID"


def region_reference(code, system, version, status, master, district):
    if status == "CONFLICT":
        return None, "CONFLICT"
    if not code or status != "VALID":
        return None, "UNVERIFIED"
    if master is None:
        return code, "PENDING_MASTER"
    expected_system, reference_period, codes = master[:3]
    if system != expected_system or version != reference_period:
        return None, "PENDING_MASTER"
    if code not in codes:
        return None, "UNMATCHED"
    if codes[code] != district:
        return None, "CONFLICT"
    return code, "MATCHED"
