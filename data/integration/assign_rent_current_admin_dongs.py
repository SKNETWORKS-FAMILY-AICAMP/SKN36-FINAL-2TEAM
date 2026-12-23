"""Assign rental transactions to the administrative geography of a fixed edition."""

from collections import Counter, defaultdict
from itertools import product

from data.common.promotion import digest, require
from data.handling.price.aggregate_seoul_rent_benchmarks import HOUSING_TYPES, RENT_TYPES, price_stats
from data.integration.enrich_rent import parcel_key
from data.integration.link_navigation_buildings import PARCEL_KEY, key_matches
from data.integration.map_legal_admin_dongs import normalize_name


APPROVAL_YEAR_METHOD = "UNIQUE_CURRENT_DETACHED_APPROVAL_YEAR"


def jurisdiction_index(admins, legals, crosswalk, reference_date):
    jurisdictions = defaultdict(set)
    for row in crosswalk:
        admin, legal = row["admin_dong_id"], row["legal_dong_code"]
        require(row["mapping_status"] == "MATCHED" and row["reference_date"] == reference_date
                and admin in admins and admin[:5] == legal[:5], "Invalid current jurisdiction")
        jurisdictions[legal].add(admin)
    names = defaultdict(set)
    for row in legals:
        code = row["legal_dong_code"]
        if code in jurisdictions:
            names[row["sigungu_code"], normalize_name(row["eup_myeon_dong_name"])].add(code)
    require(set().union(*names.values()) == set(jurisdictions)
            and set().union(*jurisdictions.values()) == set(admins), "Incomplete current jurisdiction")
    return names, jurisdictions


def navigation_index(buildings, parcels, admins, period):
    codes = {}
    for row in buildings:
        bid, admin = row["building_mgmt_no"], row["admin_dong_id"]
        require(bid and bid not in codes and row["reference_period"] == period,
                "Invalid building ID or navigation edition")
        codes[bid] = admin if row["admin_reference_status"] == "MATCHED" and admin in admins else None
    by_parcel = defaultdict(set)
    for row in parcels:
        require(row["reference_period"] == period, "Mixed parcel editions")
        key = row["parcel_key"]
        if key_matches(key, PARCEL_KEY):
            code = codes.get(row["building_mgmt_no"]) if row["mapping_status"] == "MATCHED" else None
            by_parcel[key].add(code)
    return by_parcel


def detached_admin_candidate(row, legal, admins, cohorts):
    if (row.get("housing_type") != "DETACHED" or row.get("jibun")
            or row.get("build_year_status") != "VALID" or not row.get("contract_date")):
        return None
    candidates = {
        item["admin_dong_id"] if item["admin_reference_status"] == "MATCHED" else None
        for item in cohorts.get((legal, row["build_year"]), ())
        if item["approval_date"] <= row["contract_date"]
    }
    if len(candidates) == 1 and candidates <= admins:
        return next(iter(candidates))
    return None


def assign_trade(row, names, jurisdictions, navigation, cohorts=None):
    """Return the current legal code, parcel evidence, administrative code and disposition."""
    candidates = names.get((row["sigungu_code"], normalize_name(row["legal_dong_name"])), ())
    if len(candidates) != 1:
        return None, None, None, "AMBIGUOUS_LEGAL_DONG" if candidates else "UNMATCHED_LEGAL_DONG"
    legal = next(iter(candidates))
    if row.get("legal_dong_code") not in (None, legal):
        return legal, None, None, "LEGAL_DONG_CODE_CONFLICT"
    key = parcel_key(legal, (row.get("jibun") or "").strip())
    if row.get("parcel_key") not in (None, key):
        return legal, key, None, "PARCEL_KEY_CONFLICT"
    admins = jurisdictions[legal]
    if len(admins) == 1:
        return legal, key, next(iter(admins)), "UNIQUE_CURRENT_JURISDICTION"
    if not key:
        admin = detached_admin_candidate(row, legal, admins, cohorts or {})
        if admin:
            return legal, None, admin, APPROVAL_YEAR_METHOD
        return legal, None, None, "NO_VALID_PARCEL"
    observed = navigation.get(key, set())
    if len(observed) == 1 and observed <= admins:
        return legal, key, next(iter(observed)), "UNIQUE_CURRENT_NAVIGATION"
    return legal, key, None, "PARCEL_EVIDENCE_CONFLICT" if observed else "NO_NAVIGATION_EVIDENCE"


def histogram(values, width):
    bins = Counter((value // width) * width for value in values)
    return [dict(lower_won=lower, upper_exclusive_won=lower + width, n=count)
            for lower, count in sorted(bins.items())]


def aggregate(assigned, admins, periods, version, reference_date, min_sample, deposit_bin, rent_bin):
    groups = defaultdict(list)
    for row in assigned:
        if row["admin_dong_id"]:
            groups[row["admin_dong_id"], row["period"], row["housing_type"], row["rent_type"]].append(row)

    for key in product(sorted(admins), sorted(periods), HOUSING_TYPES, RENT_TYPES):
        admin, period, housing, rent = key
        members = groups.get(key, ())
        n = len(members)
        deposits = [row["deposit_won"] for row in members]
        rents = [row["monthly_rent_won"] for row in members] if rent == "MONTHLY_RENT" else []
        summaries = dict(deposit=price_stats(deposits), rent=price_stats(rents))
        yield dict(
            handled_record_id=digest(["admin_dong_rent", *key, version]),
            admin_dong_id=admin, sigungu_code=admin[:5], period=period, housing_type=housing,
            rent_type=rent, contract_scope="NEW", geography_reference_date=reference_date,
            data_version=version, n=n, cancellation_unconfirmed_count=sum(
                row["cancellation_status"] != "NOT_CANCELLED" for row in members),
            sample_status="EMPTY" if not n else "INSUFFICIENT" if n < min_sample else "SUFFICIENT",
            deposit_histogram=histogram(deposits, deposit_bin), rent_histogram=histogram(rents, rent_bin),
            **{f"{stat}_{kind}_won": value for kind, summary in summaries.items()
               for stat, value in summary.items()},
        ), members
