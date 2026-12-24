"""Match the public detached-rental road-name export to existing price samples."""

import csv
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal

from data.common.promotion import require
from data.integration.assign_rent_current_admin_dongs import APPROVAL_YEAR_METHOD
from data.integration.map_legal_admin_dongs import normalize_name


ROAD_METHOD = "UNIQUE_CURRENT_ROAD_NAME"
ROAD_LEGAL = "UNIQUE_ROAD_LEGAL_ADMIN"
CONTRACT_TERM = "UNIQUE_CONTRACT_TERM_ADMIN"
CONSENSUS = "CONSENSUS_CONTRACT_ADMIN"
ROAD_YEAR = "UNIQUE_ROAD_APPROVAL_YEAR_ADMIN"
BUILDING_SHARE = "DOMINANT_BUILDING_ADMIN"
ESTIMATED_METHODS = {APPROVAL_YEAR_METHOD, ROAD_YEAR, BUILDING_SHARE}
ADDITIONAL_METHODS = {ROAD_LEGAL, CONTRACT_TERM, CONSENSUS, ROAD_YEAR, BUILDING_SHARE}
MIN_BUILDINGS = 10
MIN_SHARE_PERCENT = 95
CSV_FIELDS = {
    "NO", "시군구", "도로명", "계약구분", "계약면적(㎡)", "계약년월", "계약일",
    "보증금(만원)", "월세금(만원)", "건축년도", "계약기간",
CSV_FIELDS = {
    "NO", "시군구", "도로명", "계약구분", "계약면적(㎡)", "계약년월", "계약일",
    "보증금(만원)", "월세금(만원)", "건축년도",
}
TRADE_FIELDS = [
    "sigungu_code", "legal_dong_name", "contract_date", "gross_floor_area",
    "deposit_won", "monthly_rent_won", "build_year",
]


def contract_period(value):
    match = re.fullmatch(r"(?:20)?(\d\d)\.?(\d\d)\s*~\s*(?:20)?(\d\d)\.?(\d\d)", (value or "").strip())
    if not match or not all(1 <= int(month) <= 12 for month in (match[2], match[4])):
        return None
    return match.groups()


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
        by_period = defaultdict(list)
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
            observation = (road if road != "-" else "", line)
            result[key].append(observation)
            if period := contract_period(row["계약기간"]):
                by_period[key, period].append(observation)
        require(result, "No new contracts in the road export")
        return result, by_period


def road_admin_index(navigation, building_admins, districts, jurisdictions):
    result, by_legal, road_names = defaultdict(set), defaultdict(set), defaultdict(set)
    incomplete = set()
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
        admin = admin if admin and admin[:5] == district else None
        result[district, road].add(admin)
        if row["road_code"]:
            road_names[district, row["road_code"]].add(road)
        legal = row["address_legal_dong_code"]
        if row["address_legal_dong_code_status"] == "VALID" and legal in jurisdictions and legal[:5] == district:
            by_legal[district, road, legal].add(admin)
        else:
            incomplete.add((district, road))
    return result, by_legal, incomplete, road_names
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
    counts, by_period = Counter(), Counter()
    for row in trades:
        if row["housing_type"] == "DETACHED" and row["contract_type"] == "NEW":
            key = trade_key(row)
            counts[key] += 1
            if period := contract_period(row["contract_period_raw"]):
                by_period[key, period] += 1
    return counts, by_period


def building_cohorts(registry, road_names, jurisdictions):
    by_road, by_legal = defaultdict(list), defaultdict(list)
    for row in registry:
        date = row["approval_date"]
        legal = row["legal_dong_code"]
        if (row["housing_type"] != "DETACHED" or row["building_role_code"] != "0"
                or row["title_link_status"] != "MATCHED" or not date or legal not in jurisdictions):
            continue
        district, admin = row["sigungu_code"], row["admin_dong_id"]
        if row["admin_reference_status"] != "MATCHED" or admin not in jurisdictions[legal]:
            admin = None
        by_legal[district, legal, date.year].append((date, admin))
        key = row["road_address_key"]
        if key and len(names := road_names.get((district, key.split(":", 1)[0]), ())) == 1:
            by_road[district, legal, next(iter(names)), date.year].append((date, admin))
    return by_road, by_legal


@dataclass
class RoadEvidence:
    trade_counts: dict
    trade_period_counts: dict
    csv_rows: dict
    csv_period_rows: dict
    road_admins: dict
    road_legal_admins: dict
    incomplete_roads: set
    road_buildings: dict
    legal_buildings: dict

    def legal_admin(self, district, legal, road, jurisdiction):
        if not road or (district, road) in self.incomplete_roads:
            return None
        candidates = self.road_legal_admins.get((district, road, legal), set())
        return next(iter(candidates)) if len(candidates) == 1 and candidates <= jurisdiction else None

    def additional_admin(self, trade, key, legal, jurisdiction, road, line, outcome):
        district = key[0]
        if admin := self.legal_admin(district, legal, road, jurisdiction):
            return dict(admin=admin, method=ROAD_LEGAL, road=road, lines=[line])
        period_key = (key, contract_period(trade["contract_period_raw"]))
        period_rows = self.csv_period_rows.get(period_key, ())
        if outcome in {"AMBIGUOUS_CONTRACT", "NO_CSV_MATCH"}:
            if self.trade_period_counts[period_key] == len(period_rows) == 1:
                name, source_line = period_rows[0]
                if admin := self.legal_admin(district, legal, name, jurisdiction):
                    return dict(admin=admin, method=CONTRACT_TERM, road=name, lines=[source_line])
        if trade["build_year_status"] == "VALID":
            year = trade["build_year"]
            candidates = (self.road_buildings.get((district, legal, road, year), ()) if road
                          else self.legal_buildings.get((district, legal, year), ()))
            counts = Counter(admin for approved, admin in candidates if approved <= trade["contract_date"])
            if counts and counts.keys() <= jurisdiction:
                admin, count = counts.most_common(1)[0]
                total = counts.total()
                if outcome == "MULTIPLE_ROAD_ADMINS" and road and len(counts) == 1:
                    return dict(admin=admin, method=ROAD_YEAR, road=road, lines=[line],
                                building_n=total, admin_building_n=count)
                if len(counts) > 1 and total >= MIN_BUILDINGS and 100 * count >= MIN_SHARE_PERCENT * total:
                    # Keep group-level CSV agreement ahead of a distribution-based estimate.
                    estimate = dict(admin=admin, method=BUILDING_SHARE, road=road, lines=[line] if line else [],
                                    building_n=total, admin_building_n=count)
                else:
                    estimate = None
            else:
                estimate = None
        else:
            estimate = None
        if outcome in {"AMBIGUOUS_CONTRACT", "NO_CSV_MATCH"}:
            for group, count in ((period_rows, self.trade_period_counts[period_key]),
                                 (self.csv_rows.get(key, ()), self.trade_counts[key])):
                if count >= 2 and len(group) == count:
                    admins = {self.legal_admin(district, legal, name, jurisdiction) for name, _ in group}
                    if len(admins) == 1 and None not in admins:
                        names = {name for name, _ in group}
                        return dict(admin=next(iter(admins)), method=CONSENSUS,
                                    road=next(iter(names)) if len(names) == 1 else None,
                                    lines=sorted(source_line for _, source_line in group))
        return estimate


def admin_quality(admin, method):
    if admin is None:
        return "Unverified"
    return "Estimated" if method in ESTIMATED_METHODS else None
    return Counter(trade_key(row) for row in trades
                   if row["housing_type"] == "DETACHED" and row["contract_type"] == "NEW")
