"""DH-065 aggregation core. No I/O, approval, publication, or cloud writes."""
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
import json
import re

TYPES = ("APARTMENT", "MULTI_FAMILY", "OFFICETEL", "DETACHED", "OTHER")
TARGET_HOUSING_TYPES = TYPES[:-1]
AGE_BUCKETS = ("NEW", "MIDDLE", "OLD")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique(rows, key):
    index = {}
    for row in rows:
        value = row.get(key)
        require(isinstance(value, str) and bool(value.strip()) and value not in index,
                f"Missing or duplicate {key}: {value!r}")
        index[value] = row
    return index


def iso(value):
    if type(value) is date:
        return value
    require(isinstance(value, str), "Invalid date")
    return date.fromisoformat(value)


def policy(config):
    reference = iso(config["reference_date"])
    require(reference.isoformat()[:7] == config["reference_period"], "Reference period mismatch")
    new, old = config["new_years"], config["old_years"]
    require(type(new) is int and type(old) is int and 0 <= new < old < 100,
            "Invalid age thresholds")
    require(config["boundary_policy"] == "ANNIVERSARY_INCLUSIVE"
            and config["type_denominator"] == "CLASSIFIED_INCLUDING_OTHER", "Unsupported policy")
    require(config["policy_status"] in {"DRAFT", "APPROVED"}, "Unknown policy state")
    require(isinstance(config["version"], str) and config["version"], "Missing policy version")
    require(config.get("primary_group_target") == 0.9, "Invalid primary coverage target")
    return reference


def anniversary(value, years):
    year = value.year + years
    return value.replace(year=year, day=min(value.day, monthrange(year, value.month)[1]))


def exact_bucket(value, reference, new, old):
    if reference >= anniversary(value, old):
        return "OLD"
    if reference <= anniversary(value, new):
        return "NEW"
    return "MIDDLE"


def age_class(row, reference, new, old):
    """Require every possible date at the stated precision to share the same bucket."""
    precision = row.get("approval_precision")
    year = row.get("approval_year")
    raw_date = row.get("approval_date")
    month = row.get("approval_month")
    statuses = (row.get("approval_precision_status"), row.get("approval_year_status"),
                row.get("approval_date_status"), row.get("approval_month_status"))
    if "TIME_MISMATCH" in statuses:
        return "FUTURE"
    if any(s in {"INVALID_VALUE", "CONFLICT"} for s in statuses):
        return "INVALID"
    if precision is None and year is None and raw_date is None and month is None:
        return "MISSING"
    if statuses[:2] != ("VALID", "VALID") or type(year) is not int or not 1900 <= year <= 9999:
        return "INVALID"
    try:
        if precision == "DAY":
            if statuses[2:] != ("VALID", "VALID"):
                return "INVALID"
            start = end = iso(raw_date)
            if start.year != year or month != start.isoformat()[:7]:
                return "INVALID"
        elif precision == "MONTH":
            if raw_date is not None or statuses[2:] != ("NOT_APPLICABLE", "VALID") or not isinstance(month, str):
                return "INVALID"
            start = iso(month + "-01")
            if start.year != year or month != start.isoformat()[:7]:
                return "INVALID"
            end = start.replace(day=monthrange(start.year, start.month)[1])
        elif precision == "YEAR":
            if raw_date is not None or month is not None or statuses[2:] != ("NOT_APPLICABLE", "NOT_APPLICABLE"):
                return "INVALID"
            start, end = date(year, 1, 1), date(year, 12, 31)
        else:
            return "INVALID"
        if start > reference:
            return "FUTURE"
        if end > reference:
            return "BOUNDARY_UNCERTAIN"
        a, b = (exact_bucket(d, reference, new, old) for d in (start, end))
        return a if a == b else "BOUNDARY_UNCERTAIN"
    except (ValueError, TypeError, OverflowError):
        return "INVALID"


def clean(value):
    return re.sub(r"\s+", "", value or "")


def use_tokens(row, config):
    """Preserve the draft-3 tokenizer; do not guess arbitrary substrings."""
    other = clean(row.get("other_use"))
    groups, details = config["use_groups"], config["use_details"]
    nonres = set(config["nonresidential_names"])
    generic_housing = set(config["generic_housing_names"])
    # '및' can be part of an official-looking name (문화및집회시설), not a separator.
    vocabulary = nonres | generic_housing | set(groups.values()) | set(details)
    def split_and(part):
        if part in vocabulary:
            return [part]
        for match in re.finditer("및", part):
            left, right = part[:match.start()], part[match.end():]
            if left in vocabulary and right:
                return [left, *split_and(right)]
        return part.split("및") if "및" in part else [part]

    # Expand only the observed shorthand, not arbitrary comma-containing codes.
    other = other.replace("제1,2종근린생활시설", "제1종근린생활시설,제2종근린생활시설")

    def split_known_pair(part):
        if part in vocabulary:
            return [part]
        # Some original descriptions omit punctuation (e.g. 근린생활시설 주택).
        # Accept only an exact pair of known tokens, with no unmatched remainder.
        candidates = [(part[:i], part[i:]) for i in range(1, len(part))
                      if part[:i] in vocabulary and part[i:] in vocabulary]
        return list(candidates[0]) if len(candidates) == 1 else [part]

    return {t for part in re.split(r"[,;/·()\[\]＋+]+", other)
            for segment in split_and(part) for t in split_known_pair(segment) if t}


def classify(row, config, *, tokens=None):
    """Legacy draft-3 type rules, preserved for regression comparisons."""
    code, name = (clean(row.get(k)) for k in ("main_use_code", "main_use_name"))
    groups, details = config["use_groups"], config["use_details"]
    nonres_groups = config["nonresidential_groups"]
    nonres = set(config["nonresidential_names"])
    generic_housing = set(config["generic_housing_names"])
    office_details = set(config["office_nonresidential_details"])
    if tokens is None:
        tokens = use_tokens(row, config)
    main = details.get(name)
    named_group = main[0] if main else name if name in groups.values() else None
    coded_group = groups.get(code)
    nonres_group = nonres_groups.get(code)
    known = {tuple(details[t]) for t in tokens if t in details}
    if main:
        known.add(tuple(main))

    if nonres_group:
        # Explicitly observed code/name pairs only. Residential evidence still blocks
        # OTHER; unknown free text is retained for review, not assumed non-residential.
        if name != nonres_group:
            return None, None, "USE_CONFLICT" if name else "UNCLASSIFIED"
        if known or tokens & generic_housing:
            # Explicit neighborhood + residential use is mixed evidence, not a
            # contradiction by itself. It remains outside the classified denominator.
            # Other residential evidence or multiple incompatible subtypes stay blocked.
            if (nonres_group in {"제1종근린생활시설", "제2종근린생활시설"}
                    and tokens & nonres and len(known) <= 1
                    and len(tokens & {"단독주택", "공동주택"}) <= 1
                    and (not known or next(iter(known))[0] in {"단독주택", "공동주택"})
                    and not (known and (tokens & {"단독주택", "공동주택"}) - {next(iter(known))[0]})):
                return None, None, "MIXED_USE_REVIEW"
            return None, None, "USE_CONFLICT"
        if tokens - (nonres | {"업무시설"}):
            return None, None, "UNCLASSIFIED"
        result = ("OTHER", None, "CLASSIFIED_OTHER")
    else:
        if coded_group and name and named_group != coded_group:
            return None, None, "USE_CONFLICT"
        if code and (named_group or name in nonres) and not coded_group:
            return None, None, "UNVERIFIED_CODE"
        group = coded_group or named_group
        if len(known) > 1 or any(t[0] != group for t in known) or (group and (tokens & set(groups.values())) - {group}):
            return None, None, "USE_CONFLICT"
        if group == "업무시설" and tokens & generic_housing:
            return None, None, "USE_CONFLICT"
        if tokens & nonres and (group in {"단독주택", "공동주택"} or known):
            return None, None, "MIXED_USE_REVIEW"
        if known and group:
            _, kind, subtype = next(iter(known))
            result = (kind, subtype, "CLASSIFIED")
        elif group == "단독주택":
            result = ("DETACHED", None, "CLASSIFIED_GROUP_ONLY")
        elif (group == "업무시설" and coded_group == named_group == "업무시설"
              and tokens & office_details and not tokens - (nonres | {"업무시설"})):
            # Generic 업무시설 alone cannot distinguish an officetel from an office.
            result = ("OTHER", None, "CLASSIFIED_OTHER")
        else:
            return None, None, "UNCLASSIFIED"

    # Existing derived fields are evidence, not a substitute for source classification.
    prior = row.get("housing_type")
    if row.get("housing_type_status") == "VALID" and prior and prior != result[0]:
        return None, None, "DERIVED_TYPE_CONFLICT"
    return result


def classify_layers(row, config):
    """Separate observed main-use pair coverage from target-type eligibility.

    Config pairs are draft evidence, not official code verification. A mixed-use
    indication is not a claim about floor area, actual occupancy or exclusive use.
    """
    tokens = use_tokens(row, config)
    kind, subtype, legacy = classify(row, config, tokens=tokens)
    status = legacy
    code, name = (clean(row.get(k)) for k in ("main_use_code", "main_use_name"))
    groups, details = config["use_groups"], config["use_details"]
    nonres_groups = config["nonresidential_groups"]
    nonres = set(config["nonresidential_names"])
    generic = set(config["generic_housing_names"])
    coded = groups.get(code) or nonres_groups.get(code)
    named = details[name][0] if name in details else name
    primary = coded if coded and coded == named else None
    if primary:
        primary_status = "MATCHED_CONFIG_PAIR"
    elif not code or not name:
        primary_status = "MISSING_CODE_OR_NAME"
    elif not coded:
        primary_status = "UNVERIFIED_CODE"
    else:
        primary_status = "CODE_NAME_CONFLICT"

    known = {tuple(details[t]) for t in tokens if t in details}
    if name in details:
        known.add(tuple(details[name]))
    residential = bool(known or tokens & generic or primary in {"단독주택", "공동주택"})
    commercial = bool(tokens & nonres or (primary and primary in nonres_groups.values()))
    unknown = tokens - (nonres | generic | set(groups.values()) | set(details))
    if residential and commercial:
        mixed = True
        mixed_status = "MIXED_EVIDENCE"
    elif tokens and not unknown and primary and legacy not in {"USE_CONFLICT", "DERIVED_TYPE_CONFLICT"}:
        mixed = False
        mixed_status = "NO_MIXED_EVIDENCE"
    else:
        mixed = None
        mixed_status = "UNDETERMINED"

    reason = f"DRAFT3_{legacy}"
    # Only recover explicit compatible residential-main mixed-use evidence.
    # Never use a non-residential primary as a housing type, and never infer
    # a subtype from generic 공동주택/업무시설 or an unknown residual token.
    if (legacy == "MIXED_USE_REVIEW" and mixed is True and not unknown
            and primary in {"단독주택", "공동주택", "업무시설"}):
        candidate = None
        if len(known) == 1:
            g, k, sub = next(iter(known))
            if g == primary and k in TARGET_HOUSING_TYPES and sub:
                candidate = (k, sub, "CLASSIFIED")
        elif not known and primary == "단독주택":
            candidate = ("DETACHED", None, "CLASSIFIED_GROUP_ONLY")
        if candidate:
            prior = row.get("housing_type")
            if row.get("housing_type_status") == "VALID" and prior and prior != candidate[0]:
                kind, subtype, status = None, None, "DERIVED_TYPE_CONFLICT"
                reason = "MIXED_DERIVED_TYPE_CONFLICT"
            else:
                kind, subtype, status = candidate
                reason = "MIXED_COMPATIBLE_EXPLICIT_DETAIL" if subtype else "MIXED_DETACHED_GROUP_ONLY"

    # No numerical confidence score: these are rule/evidence levels, not accuracy.
    confidence = ("EXPLICIT_DETAIL" if status == "CLASSIFIED" else
                  "GROUP_ONLY" if status == "CLASSIFIED_GROUP_ONLY" else
                  "OTHER_RULE" if status == "CLASSIFIED_OTHER" else "UNRESOLVED")
    return dict(primary_use_group=primary, primary_use_status=primary_status,
                housing_type=kind, housing_subtype=subtype, housing_status=status,
                is_mixed_use=mixed, mixed_use_status=mixed_status,
                classification_status=status, classification_reason=reason,
                classification_confidence=confidence,
                type_aggregation_eligible=kind in TYPES)


def region_for(reg, link, nav, masters):
    """Use only DH-005 MATCHED references; never infer from parcel or dong name."""
    direct_status = reg.get("admin_reference_status")
    direct = reg.get("admin_dong_id") if direct_status == "MATCHED" else None
    linked = None
    if link.get("mapping_status") == "MATCHED":
        bid = link.get("building_mgmt_no")
        require(bid in nav, "Matched navigation building missing")
        candidate = nav[bid]
        if candidate.get("admin_reference_status") == "CONFLICT":
            return None, "REGION_CONFLICT"
        if candidate.get("admin_reference_status") == "MATCHED":
            linked = candidate.get("admin_dong_id")
    if direct_status == "CONFLICT" or (direct and linked and direct != linked):
        return None, "REGION_CONFLICT"
    for code in (direct, linked):
        if code is not None and (code not in masters or masters[code]["sigungu_code"] != reg["sigungu_code"]):
            return None, "REGION_MASTER_MISMATCH"
    if direct or linked:
        return direct or linked, "MATCHED_DIRECT" if direct else "MATCHED_NAVIGATION"
    if direct_status == "PENDING_MASTER" or link.get("mapping_status") == "PENDING_MASTER":
        return None, "REGION_PENDING"
    if link.get("mapping_status") == "MULTIPLE_CANDIDATES":
        return None, "REGION_MULTIPLE_CANDIDATES"
    return None, "REGION_UNMATCHED"


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def aggregate(registry, titles, links, navigation, master, config):
    """Inputs must already have their manifests, schemas and hashes verified by the runner."""
    reference = policy(config)
    period = config["reference_period"]
    reg, title, link = (unique(rows, "registry_pk") for rows in (registry, titles, links))
    nav, masters = unique(navigation, "building_mgmt_no"), unique(master, "admin_dong_id")
    require(bool(reg) and bool(masters), "Empty registry or master")
    require(title.keys() <= reg.keys() and link.keys() == reg.keys(), "PK coverage mismatch")
    versions = {r["region_code_version"] for r in masters.values()}
    dates = {iso(r["reference_date"]) for r in masters.values()}
    require(len(versions) == len(dates) == 1 and next(iter(dates)) <= reference
            and next(iter(versions)) == next(iter(dates)).isoformat(), "Invalid master edition")
    for code, row in masters.items():
        require(re.fullmatch(r"11\d{8}", code) and row["sigungu_code"] == code[:5]
                and row["region_code_system"] == "MOIS_ADMIN_DONG" and row["region_level"] == "EUP_MYEON_DONG"
                and row["region_status"] == "IN_SCOPE" and iso(row["created_date"]) <= reference
                and (not row.get("abolished_date") or iso(row["abolished_date"]) > reference), "Invalid admin master row")
    for index in (reg, title, link, nav):
        require(all(r.get("reference_period") == period for r in index.values()), "Mixed input period")
    counts, groups, audit = Counter(), defaultdict(Counter), []
    config_hash = sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    matched_addresses = Counter()
    for pk, r in sorted(reg.items()):
        t, l = title.get(pk), link[pk]
        require(l.get("basic_record_id") == r.get("basic_record_id") and l.get("title_record_id") == r.get("title_record_id"), "DH-005 lineage mismatch")
        require(bool(t) == (r.get("title_link_status") == "MATCHED"), "Title coverage differs from DH-005")
        if t:
            require(t.get("record_id") == r.get("title_record_id") and t["registry_kind_code"] == r["registry_kind_code"], "Title identity mismatch")
        out = {"handled_record_id": sha256(json.dumps([period, pk, config_hash]).encode()).hexdigest(),
               "registry_pk": pk, "reference_period": period, "rule_version": config["version"], "basic_record_id": r["basic_record_id"], "title_record_id": r.get("title_record_id"),
               "registry_handled_record_id": r["handled_record_id"], "link_handled_record_id": l["handled_record_id"],
               "building_mgmt_no": l.get("building_mgmt_no"), "navigation_mapping_status": l["mapping_status"],
               "admin_dong_id": None, "region_status": None, "housing_type": None, "housing_subtype": None,
               "housing_status": None, "age_status": None, "disposition": None,
               **dict.fromkeys(("primary_use_group", "primary_use_status", "is_mixed_use", "mixed_use_status",
                                "classification_status", "classification_reason", "classification_confidence",
                                "type_aggregation_eligible")),
               "main_use_code": t.get("main_use_code") if t else None, "main_use_name": t.get("main_use_name") if t else None,
               "other_use": t.get("other_use") if t else None,
               **{k: t.get(k) if t else None for k in ("approval_date", "approval_year", "approval_month", "approval_precision",
                                                        "approval_date_status", "approval_year_status", "approval_month_status", "approval_precision_status")}}
        if r["registry_kind_code"] == "1":
            reason = "GENERAL_REGISTRY"
        elif r["registry_kind_code"] not in {"2", "3"}:
            reason = "UNSUPPORTED_REGISTRY_KIND"
        elif not t:
            reason = "MISSING_TITLE"
        elif t.get("building_role_code") == "1" and t.get("building_role") == "ANNEX":
            reason = "ANNEX"
        elif not (t.get("building_role_code") == "0" and t.get("building_role") == "MAIN"
                  and t.get("building_role_status") == "VALID" and t.get("building_role_code_status") == "VALID"):
            reason = "UNVERIFIED_BUILDING_ROLE"
        else:
            layers = classify_layers(t, config)
            kind, hs = layers["housing_type"], layers["housing_status"]
            age = age_class(t, reference, config["new_years"], config["old_years"])
            code, rs = region_for(r, l, nav, masters)
            out.update(admin_dong_id=code, region_status=rs, age_status=age, **layers)
            reason = "INCLUDED" if code else rs
            counts["eligible_main"] += 1
            counts[f"region:{rs}"] += 1
            counts[f"housing:{hs}"] += 1
            counts[f"age:{age}"] += 1
            counts[f"primary_status:{layers['primary_use_status']}"] += 1
            counts[f"mixed_status:{layers['mixed_use_status']}"] += 1
            if layers["primary_use_group"]:
                counts["primary_group_classified"] += 1
                counts[f"primary_group:{layers['primary_use_group']}"] += 1
            if kind:
                counts["type_classified"] += 1
            if kind in TARGET_HOUSING_TYPES:
                counts["target_housing_type_classified"] += 1
            if layers["classification_reason"].startswith("MIXED_COMPATIBLE_") or layers["classification_reason"] == "MIXED_DETACHED_GROUP_ONLY":
                counts["mixed_type_recovered"] += 1
            if l["mapping_status"] == "MATCHED":
                matched_addresses[l["building_mgmt_no"]] += 1
            if code:
                for scope in ("ALL", kind or "UNCLASSIFIED"):
                    c = groups[code, scope]
                    c["total"] += 1
                    c["classified" if kind else "unclassified"] += 1
                    c[age] += 1
                    c["primary_group_classified"] += int(layers["primary_use_group"] is not None)
                    c["mixed_detected"] += int(layers["is_mixed_use"] is True)
                    c["target_housing_classified"] += int(kind in TARGET_HOUSING_TYPES)
        out["disposition"] = reason
        counts[f"disposition:{reason}"] += 1
        audit.append(out)
    version = next(iter(versions))
    metrics = []
    for code in sorted(masters):
        all_counts = groups[code, "ALL"]
        require(all_counts["total"] == all_counts["classified"] + all_counts["unclassified"], "Type reconciliation failed")
        require(sum(groups[code, k]["total"] for k in TYPES) == all_counts["classified"], "Type total mismatch")
        for scope in ("ALL", *TYPES):
            c = groups[code, scope]
            valid = sum(c[k] for k in AGE_BUCKETS)
            excluded = sum(c[k] for k in ("MISSING", "INVALID", "FUTURE", "BOUNDARY_UNCERTAIN"))
            require(valid + excluded == c["total"], "Approval date reconciliation failed")
            rid = sha256(json.dumps([code, period, version, scope, config_hash]).encode()).hexdigest()
            metrics.append(dict(handled_record_id=rid, admin_dong_id=code, reference_period=period, reference_date=reference,
                                region_code_version=version, housing_type=scope, rule_version=config["version"], policy_sha256=config_hash,
                                policy_status=config["policy_status"], eligible_building_count=all_counts["total"],
                                classified_count=all_counts["classified"], unclassified_count=all_counts["unclassified"],
                                building_count=c["total"], type_share=None if scope == "ALL" else ratio(c["total"], all_counts["classified"]),
                                primary_use_classified_count=all_counts["primary_group_classified"],
                                primary_use_unclassified_count=all_counts["total"] - all_counts["primary_group_classified"],
                                primary_use_coverage=ratio(all_counts["primary_group_classified"], all_counts["total"]),
                                mixed_use_detected_count=c["mixed_detected"],
                                target_housing_type_count=all_counts["target_housing_classified"],
                                target_housing_type_share=ratio(c["total"], all_counts["target_housing_classified"]) if scope in TARGET_HOUSING_TYPES else None,
                                valid_approval_count=valid, new_count=c["NEW"], old_count=c["OLD"],
                                new_ratio=ratio(c["NEW"], valid), old_ratio=ratio(c["OLD"], valid),
                                missing_approval_count=c["MISSING"], invalid_approval_count=c["INVALID"],
                                future_approval_count=c["FUTURE"], uncertain_approval_count=c["BOUNDARY_UNCERTAIN"]))
    for key in ("primary_group_classified", "type_classified", "target_housing_type_classified", "mixed_type_recovered"):
        counts[key] += 0
    require(sum(v for k, v in counts.items() if k.startswith("primary_status:")) == counts["eligible_main"], "Primary status reconciliation failed")
    require(sum(v for k, v in counts.items() if k.startswith("primary_group:")) == counts["primary_group_classified"], "Primary group reconciliation failed")
    counts["registry_input"] = len(reg)
    counts["included"] = counts["disposition:INCLUDED"]
    counts["region_excluded"] = counts["eligible_main"] - counts["included"]
    counts["shared_navigation_addresses"] = sum(n > 1 for n in matched_addresses.values())
    counts["eligible_main_with_shared_navigation_address"] = sum(n for n in matched_addresses.values() if n > 1)
    require(sum(v for k, v in counts.items() if k.startswith("disposition:")) == len(reg), "Registry reconciliation failed")
    require(sum(r["building_count"] for r in metrics if r["housing_type"] == "ALL") == counts["included"], "Region reconciliation failed")
    return metrics, audit, dict(counts)
