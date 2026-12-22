"""Join parcel evidence and resolve Seoul rent geography at the contract date."""

from collections import Counter, defaultdict
from datetime import date

from data.common.promotion import digest, require
from data.integration.enrich_rent import parcel_key
from data.integration.link_navigation_buildings import PARCEL_KEY, key_matches
from data.integration.map_legal_admin_dongs import normalize_name, read_seoul_records


def legal_history(path):
    names = defaultdict(list)
    for line, (code, city, district, dong, ri), start, end in read_seoul_records(path, "B"):
        if city == "서울특별시" and district and dong and not ri and not code.endswith("00000"):
            names[code[:5], normalize_name(dong)].append((code, start, end, line))
    require(names, "No official Seoul legal dong names")
    return names


def evidence_period(row):
    reference = row.get("reference_date")
    start, end = row.get("effective_from"), row.get("effective_to")
    if type(reference) is not date or any(value is not None and type(value) is not date for value in (start, end)):
        return None
    lower = start or reference
    upper = end if start and end else reference
    if lower > upper or (end is not None and end < lower):
        return None
    return lower, upper


def dated(row, when):
    period = evidence_period(row)
    return bool(period and when is not None and period[0] <= when <= period[1])


def verified_spatial_rows(rows, boundary_keys):
    """Preserve DH-039's verified temporal evidence for the exact referenced #81 boundary."""
    index, dispositions = defaultdict(list), Counter()
    for row in rows:
        if row["mapping_status"] != "MATCHED" or row["mapping_method"] != "VERIFIED_EXACT_PARCEL":
            dispositions["UNVERIFIED_ASSIGNMENT"] += 1
        elif not key_matches(row["parcel_key"], PARCEL_KEY):
            dispositions["INVALID_PARCEL_KEY"] += 1
        elif (row["admin_dong_id"], row["reference_date"]) not in boundary_keys:
            dispositions["BOUNDARY_EDITION_MISMATCH"] += 1
        elif evidence_period(row) is None:
            dispositions["INVALID_EFFECTIVE_PERIOD"] += 1
        else:
            index[row["parcel_key"]].append(row)
            dispositions["VERIFIED_PERIOD" if row["effective_from"] else "REFERENCE_DATE_ONLY"] += 1
    return index, dict(dispositions)


def index_dated(rows, key):
    index = defaultdict(list)
    for row in rows:
        if row.get("mapping_status") == "MATCHED":
            index[row[key]].append(row)
    return index


def parcel_relations(registry, annex, navigation):
    """Deduplicate equal relations while retaining all record-level evidence."""
    primary, related, relations = defaultdict(set), defaultdict(set), {}
    registry_keys = {}

    def add(parcel, role, pk, bid, kind, rid):
        key = (parcel, role, pk, bid)
        relations.setdefault(key, {}).setdefault(kind, set()).add(rid)
        if pk is not None:
            (primary if role == "PRIMARY" else related)[parcel].add(pk)

    for row in registry:
        pk, key = row["registry_pk"], row["parcel_key"]
        if row["registry_kind_code"] in {"2", "3"} and key_matches(key, PARCEL_KEY):
            registry_keys[pk] = key
            add(key, "PRIMARY", pk, None, "registry", row["handled_record_id"])
    annex_rejected = 0
    for row in annex:
        pk, key = row["registry_pk"], row["related_parcel_key"]
        if (registry_keys.get(pk) == row["primary_parcel_key"] and key_matches(key, PARCEL_KEY)
                and key != row["primary_parcel_key"]):
            add(key, "RELATED", pk, None, "annex", row["record_id"])
        else:
            annex_rejected += 1
    for row in navigation:
        key, bid = row["parcel_key"], row["building_mgmt_no"]
        if row["mapping_status"] == "MATCHED" and bid and key_matches(key, PARCEL_KEY):
            add(key, "NAVIGATION", None, bid, "navigation", row["handled_record_id"])
    return relations, primary, related, annex_rejected


def detached_cohorts(registry):
    rows = defaultdict(list)
    for row in registry:
        approved = row["approval_date"]
        if (row["housing_type"] == "DETACHED" and row["building_role_code"] == "0"
                and row["title_link_status"] == "MATCHED" and approved and row["legal_dong_code"]):
            rows[row["legal_dong_code"], approved.year].append(row)
    return rows


def resolve_trade(row, names, history_end, primary, related, nav_parcels, junctions, cohorts, spatial):
    when = row["contract_date"]
    idx = names.get((row["sigungu_code"], normalize_name(row["legal_dong_name"])), ())
    candidates = {code: line for code, start, end, line in idx
                  if when and start <= when and (end is None or when < end)}
    snapshot_confirmed = bool(when and any(
        edge["reference_date"] == when for code in candidates for edge in junctions.get(code, ())
    ))
    date_supported = bool(when and (when <= history_end or snapshot_confirmed))
    legal = next(iter(candidates)) if len(candidates) == 1 and date_supported else None
    legal_status = ("MATCHED" if legal else "TIME_MISMATCH" if idx and (not date_supported or not candidates)
                    else "MULTIPLE_CANDIDATES" if candidates else "UNMATCHED")
    key = parcel_key(legal, row["jibun"].strip()) if row.get("jibun") else None
    selected = primary.get(key) or related.get(key) or set()
    role = ("PRIMARY" if key in primary else "RELATED" if key in related else
            "NAVIGATION" if key in nav_parcels else None)
    status, reason, admin, edges, cohort_rows, spatial_rows = "UNMATCHED", "NO_LEGAL_CODE", None, [], [], []
    admins = set()
    if legal:
        edges = [edge for edge in junctions.get(legal, ()) if dated(edge, when)]
        admins = {edge["admin_dong_id"] for edge in edges}
        spatial_candidates = [point for point in spatial.get(key, ())
                              if point["admin_dong_id"][:5] == row["sigungu_code"]]
        spatial_rows = [point for point in spatial_candidates if dated(point, when)]
        point_admins = {point["admin_dong_id"] for point in spatial_rows}
        if point_admins and (len(point_admins) > 1 or (admins and not point_admins <= admins)):
            status, reason = "MULTIPLE_CANDIDATES", "SPATIAL_OR_JURISDICTION_CONFLICT"
        elif len(point_admins) == 1:
            admin, reason = next(iter(point_admins)), "VERIFIED_DH039_PARCEL_ASSIGNMENT"
        elif len(admins) == 1:
            admin, reason = next(iter(admins)), "UNIQUE_JURISDICTION_AT_CONTRACT_DATE"
        elif len(admins) > 1:
            status, reason = "MULTIPLE_CANDIDATES", "MULTIPLE_JURISDICTIONS"
            if row["housing_type"] == "DETACHED" and not row.get("jibun") and row.get("build_year_status") == "VALID":
                cohort_rows = [item for item in cohorts.get((legal, row["build_year"]), ())
                               if item["approval_date"] <= when
                               and item["reference_period"] == when.isoformat()[:7]]
                candidate_admins = {item["admin_dong_id"] for item in cohort_rows
                                    if item["admin_reference_status"] == "MATCHED"}
                if (len(candidate_admins) == 1 and candidate_admins <= admins
                        and all(item["admin_dong_id"] in candidate_admins
                                and item["admin_reference_status"] == "MATCHED" for item in cohort_rows)):
                    admin, reason = next(iter(candidate_admins)), "UNIQUE_DETACHED_YEAR_COHORT"
        elif junctions.get(legal):
            status, reason = "TIME_MISMATCH", "NO_JURISDICTION_VALID_ON_CONTRACT_DATE"
        elif spatial_candidates:
            status, reason = "TIME_MISMATCH", "NO_SPATIAL_EVIDENCE_VALID_ON_CONTRACT_DATE"
        else:
            status, reason = "UNMATCHED", "NO_VERIFIED_JURISDICTION"
    elif legal_status != "UNMATCHED":
        status, reason = legal_status, "LEGAL_DONG_NOT_RESOLVED_AT_CONTRACT_DATE"
    if admin:
        status = "MATCHED"
    # A resolved property address is not evidence of a specific building or unit in a rent record.
    match_status = "MATCHED" if admin else "AMBIGUOUS" if (
        status == "MULTIPLE_CANDIDATES" or (legal and row["housing_type"] == "DETACHED" and not row.get("jibun"))
    ) else status
    return {
        "legal_dong_code": legal, "admin_dong_id": admin, "parcel_key": key,
        "legal_match_status": legal_status, "admin_match_status": status, "match_status": match_status,
        "match_reason": reason, "parcel_match_status": "MATCHED" if role else "UNMATCHED" if key else "UNVERIFIED",
        "parcel_relation_type": role, "legal_candidate_count": len(candidates),
        "registry_candidate_count": len(selected), "admin_candidate_count": len(admins | {p["admin_dong_id"] for p in spatial_rows}),
        "legal_source_line": candidates.get(legal), "building_mgmt_no": None,
        "price_region_scope": "ADMIN_DONG" if admin else "LEGAL_DONG" if legal else "SIGUNGU",
    }, edges, cohort_rows, spatial_rows


def relation_id(key):
    return digest(["DH-063", *key])
