"""Match the public detached-rental road-name export to existing price samples."""

import csv
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from data.common.promotion import require
from data.integration.assign_rent_current_admin_dongs import APPROVAL_YEAR_METHOD
from data.integration.map_legal_admin_dongs import normalize_name


ROAD_METHOD = "UNIQUE_CURRENT_ROAD_NAME"
CSV_FIELDS = {
    "NO", "시군구", "도로명", "계약구분", "계약면적(㎡)", "계약년월", "계약일",
    "보증금(만원)", "월세금(만원)", "건축년도",
}
TRADE_FIELDS = [
    "sigungu_code", "legal_dong_name", "contract_date", "gross_floor_area",
    "deposit_won", "monthly_rent_won", "build_year",
]


def trade_key(row):
    return (
        row["sigungu_code"], normalize_name(row["legal_dong_name"]), row["contract_date"],
        row["gross_floor_area"], row["deposit_won"], row["monthly_rent_won"] or 0, row["build_year"],
    )


def read_road_export(path, districts):
    with path.open(encoding="cp949", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        for header in reader:
            if header and header[0] == "NO":
                break
        else:
            raise ValueError("Missing road export header")
        require(CSV_FIELDS <= set(header) and len(header) == len(set(header)), "Invalid road export columns")
        result = defaultdict(list)
        for values in reader:
            if not any(values):
                continue
            line = reader.line_num
            require(len(values) == len(header), f"Invalid CSV length at line {line}")
            row = dict(zip(header, values))
            if row["계약구분"].strip() != "신규":
                continue
            city, district, legal = normalize_name(row["시군구"]).split(maxsplit=2)
            require(city == "서울특별시" and district in districts, f"Unknown Seoul district at line {line}")
            month = row["계약년월"].strip()
            year = row["건축년도"].strip()
            road = normalize_name(row["도로명"])
            key = (
                districts[district], legal, date(int(month[:4]), int(month[4:]), int(row["계약일"])),
                Decimal(row["계약면적(㎡)"].strip()), int(row["보증금(만원)"].replace(",", "")) * 10_000,
                int(row["월세금(만원)"].replace(",", "")) * 10_000, int(year) if year else None,
            )
            result[key].append((road if road != "-" else "", line))
        require(result, "No new contracts in the road export")
        return result


def road_admin_index(navigation, building_admins, districts):
    result = defaultdict(set)
    for row in navigation:
        district = districts.get(row["sigungu_name"])
        road = normalize_name(row["road_name"])
        if not district or not road:
            continue
        admin = building_admins.get(row["building_mgmt_no"])
        result[district, road].add(admin if admin and admin[:5] == district else None)
    return result


def choose_road(key, trade_counts, source, road_admins, jurisdiction, baseline_admin, baseline_method):
    rows = source.get(key, ())
    if not rows:
        return None, None, None, "NO_CSV_MATCH"
    if len(rows) != 1 or trade_counts[key] != 1:
        return None, None, None, "AMBIGUOUS_CONTRACT"
    road, line = rows[0]
    if not road:
        return None, line, None, "MISSING_ROAD_NAME"
    candidates = road_admins.get((key[0], road), ())
    if not candidates:
        return road, line, None, "ROAD_NOT_IN_NAVIGATION"
    if None in candidates:
        return road, line, None, "UNVERIFIED_ROAD_ADMIN"
    if len(candidates) != 1:
        return road, line, None, "MULTIPLE_ROAD_ADMINS"
    admin = next(iter(candidates))
    if admin not in jurisdiction:
        return road, line, admin, "OUTSIDE_LEGAL_JURISDICTION"
    if baseline_admin is None:
        outcome = "ROAD_ASSIGNED" if baseline_method in {"NO_VALID_PARCEL", "NO_NAVIGATION_EVIDENCE"} else (
            "EXISTING_EVIDENCE_CONFLICT")
        return road, line, admin, outcome
    if baseline_admin == admin:
        return road, line, admin, "ROAD_CONFIRMED"
    if baseline_method == APPROVAL_YEAR_METHOD:
        return road, line, admin, "APPROVAL_YEAR_CONFLICT_ROAD_USED"
    return road, line, admin, "EXISTING_ASSIGNMENT_CONFLICT"


def contract_counts(trades):
    return Counter(trade_key(row) for row in trades
                   if row["housing_type"] == "DETACHED" and row["contract_type"] == "NEW")
