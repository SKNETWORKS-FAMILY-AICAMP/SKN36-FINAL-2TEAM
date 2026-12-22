"""Compute DH-062 benchmarks directly from #83 transaction occurrences."""

from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from itertools import product

from data.common.promotion import digest, require


HOUSING_TYPES = ("APARTMENT", "DETACHED", "MULTI_FAMILY", "OFFICETEL")
RENT_TYPES = ("JEONSE", "MONTHLY_RENT")
WON_PRECISION = Decimal("0.01")
VERSION = "1"


def exclusion(row, districts):
    if row["sido_code"] != "11" or row["sigungu_code"] not in districts:
        return "UNVERIFIED_UPPER_REGION"
    if row["housing_type"] not in HOUSING_TYPES or row["rent_type"] not in RENT_TYPES:
        return "UNRECOGNIZED_HOUSING_OR_RENT_TYPE"
    if row["contract_type"] == "RENEWAL":
        return "RENEWAL"
    if row["contract_type"] != "NEW":
        return "UNKNOWN_CONTRACT_TYPE"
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


def price_stats(values):
    if not values:
        return dict.fromkeys(("mean", "p25", "median", "p75"))
    ordered = sorted(values)

    def quantile(numerator):
        i, remainder = divmod((len(ordered) - 1) * numerator, 4)
        value = Decimal(ordered[i])
        if remainder:
            value += Decimal(ordered[i + 1] - ordered[i]) * remainder / 4
        return value.quantize(WON_PRECISION, rounding=ROUND_HALF_UP)

    return dict(mean=(Decimal(sum(ordered)) / len(ordered)).quantize(WON_PRECISION, rounding=ROUND_HALF_UP),
                p25=quantile(1), median=quantile(2), p75=quantile(3))


def aggregate(transactions, districts, data_version, min_sample):
    """Produce one price input per source occurrence and monthly city/district rows."""
    samples, benchmarks = [], []
    seen, seen_source, months = set(), set(), set()
    groups = defaultdict(list)
    audit = Counter()
    for row in transactions:
        rid, source = row["record_id"], row["handled_record_id"]
        require(rid and source and rid not in seen and source not in seen_source, "Duplicate or missing transaction ID")
        seen.add(rid)
        seen_source.add(source)
        on, period = row["contract_date"], row["contract_month"]
        require(on is not None and period == on.isoformat()[:7], "Contract date and month do not agree")
        months.add(period)
        reason = exclusion(row, districts)
        sample = dict(
            handled_record_id=digest(["DH-062", "sample", rid]), record_id=rid,
            source_transaction_id=source, contract_date=on, period=period,
            sido_code=row["sido_code"], sigungu_code=row["sigungu_code"],
            legal_dong_code=row["legal_dong_code"], admin_dong_id=row["admin_dong_id"],
            parcel_key=row["parcel_key"], building_mgmt_no=row["building_mgmt_no"],
            price_region_scope=row["price_region_scope"],
            admin_match_status=row["admin_match_status"], housing_type=row["housing_type"],
            rent_type=row["rent_type"], contract_type=row["contract_type"],
            deposit_won=row["deposit_won"], monthly_rent_won=None if row["rent_type"] == "JEONSE" else row["monthly_rent_won"],
            cancellation_status=row["cancellation_status"], sample_status="EXCLUDED" if reason else "INCLUDED",
            exclusion_reason=reason, data_version=data_version,
        )
        samples.append(sample)
        audit[reason or "INCLUDED"] += 1
        if row["sido_code"] == "11" and row["sigungu_code"] in districts:
            for level, code in (("SIGUNGU", row["sigungu_code"]), ("SIDO", "11")):
                groups[level, code, period, row["housing_type"], row["rent_type"]].append(sample)

    members = {}
    regions = [("SIDO", "11"), *(("SIGUNGU", code) for code in sorted(districts))]
    for (level, code), period, housing, rent in product(regions, sorted(months), HOUSING_TYPES, RENT_TYPES):
        rows = groups[level, code, period, housing, rent]
        included = [row for row in rows if row["sample_status"] == "INCLUDED"]
        counts = Counter(row["exclusion_reason"] for row in rows)
        stats = {"deposit": price_stats([row["deposit_won"] for row in included]),
                 "rent": price_stats([row["monthly_rent_won"] for row in included if rent == "MONTHLY_RENT"])}
        rid = digest(["DH-062", level, code, period, housing, rent, "NEW", data_version])
        members[rid] = [row["handled_record_id"] for row in rows]
        benchmarks.append(dict(
            handled_record_id=rid, region_level=level, region_code=code, period=period,
            housing_type=housing, rent_type=rent, contract_scope="NEW", data_version=data_version,
            sample_status="EMPTY" if not included else "INSUFFICIENT" if len(included) < min_sample else "SUFFICIENT",
            source_count=len(rows), n=len(included), excluded_count=len(rows) - len(included),
            renewal_excluded_count=counts["RENEWAL"], unknown_excluded_count=counts["UNKNOWN_CONTRACT_TYPE"],
            cancellation_unconfirmed_count=sum(row["cancellation_status"] != "NOT_CANCELLED" for row in included),
            admin_unmatched_count=sum(row["admin_dong_id"] is None for row in included),
            building_unmatched_count=sum(row["building_mgmt_no"] is None for row in included),
            coverage=(Decimal(len(included)) / len(rows)).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
            if rows else None,
            **{f"{stat}_{kind}_won": value for kind, summary in stats.items() for stat, value in summary.items()},
        ))
    return samples, benchmarks, members, dict(audit)
