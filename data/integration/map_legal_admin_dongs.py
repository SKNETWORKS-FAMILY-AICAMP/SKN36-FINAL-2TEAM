"""Validate Seoul jurisdiction pairs from the MOIS address-code release."""

import re
from collections import Counter
from unicodedata import normalize

from data.common.promotion import digest
from data.preprocessing.extract_official_admin_codes import (
    FIELD_SLICES, SOURCE_COLUMNS, source_date,
)


CODE = re.compile(r"[0-9]{10}")
LAYOUTS = {
    "H": (300, tuple((s.start, s.stop) for s in FIELD_SLICES), SOURCE_COLUMNS),
    "B": (300, ((0, 10), (11, 42), (42, 73), (73, 104), (104, 135),
                (135, 143), (144, 152)),
          ("법정동코드", "시도명", "시군구명", "읍면동명", "동리명", "생성일자", "말소일자")),
    "mix": (164, ((0, 10), (11, 42), (42, 73), (73, 104), (104, 114),
                  (115, 146), (146, 154), (155, 163)),
            ("행정동코드", "시도명", "시군구명", "읍면동명", "법정동코드", "동리명", "생성일자", "말소일자")),
}


def normalize_name(value):
    return " ".join(normalize("NFC", value or "").split())


def read_seoul_records(path, kind):
    width, slices, columns = LAYOUTS[kind]
    with path.open("rb") as stream:
        header = next(stream, b"").rstrip(b"\r\n")
        if len(header) != width or tuple(normalize_name(header[a:b].decode("cp949")) for a, b in slices) != columns:
            raise ValueError(f"{path.name}: unexpected header")
        for number, line in enumerate(stream, 2):
            raw = line.rstrip(b"\r\n")
            if len(raw) != width:
                raise ValueError(f"{path.name}:{number}: expected {width} bytes")
            if raw[:2] != b"11" and (kind != "mix" or raw[104:106] != b"11"):
                continue
            values = tuple(normalize_name(raw[a:b].decode("cp949")) for a, b in slices)
            if not CODE.fullmatch(values[0]) or (kind == "mix" and not CODE.fullmatch(values[4])):
                raise ValueError(f"{path.name}:{number}: invalid region code")
            created = source_date(values[-2])
            abolished = source_date(values[-1]) if values[-1] else None
            if abolished is not None and abolished < created:
                raise ValueError(f"{path.name}:{number}: reversed source dates")
            yield number, values[:-2], created, abolished


def active_codes(path, kind, as_of):
    index = {}
    for number, values, created, abolished in read_seoul_records(path, kind):
        if created <= as_of and (abolished is None or as_of < abolished):
            code = values[0]
            if code in index:
                raise ValueError(f"{path.name}:{number}: duplicate active code {code}")
            index[code] = (number, values, created)
    if not index:
        raise ValueError(f"{path.name}: no active Seoul codes")
    return index


def build_crosswalk(mix_path, admin_path, legal_path, admins, legals, *, as_of, edition, source_sha256):
    official_admins = active_codes(admin_path, "H", as_of)
    official_legals = active_codes(legal_path, "B", as_of)
    edges, exceptions = {}, []
    dispositions = Counter()

    for number, values, created, abolished in read_seoul_records(mix_path, "mix"):
        admin_code, city, district, admin_name, legal_code, legal_name = values
        pair = (admin_code, legal_code)
        admin_record = official_admins.get(admin_code)
        legal_record = official_legals.get(legal_code)
        admin, legal = admins.get(admin_code), legals.get(legal_code)
        if created > as_of or (abolished is not None and abolished <= as_of):
            dispositions["INACTIVE_AT_REFERENCE_DATE"] += 1
            continue
        if (admin_record and legal_record and not admin_name and not legal_record[1][3]
                and admin_code == legal_code):
            dispositions["UPPER_REGION_OUT_OF_SCOPE"] += 1
            continue

        reason = None
        if not admin_record or not legal_record:
            reason = "OFFICIAL_CODE_NOT_ACTIVE_OR_MISSING"
        elif not admin or not legal or legal["region_level"] != "EUP_MYEON_DONG":
            reason = "CODE_NOT_IN_TARGET_MASTER"
        elif admin["reference_date"] != as_of or legal["reference_date"] > as_of:
            reason = "MASTER_REFERENCE_DATE_MISMATCH"
        elif (city != "서울특별시" or admin["sigungu_code"] != legal["sigungu_code"]
              or admin_record[1][1:4] != (city, district, admin_name)
              or legal_record[1][1:3] != (city, district)
              or legal_name != (legal_record[1][4] or legal_record[1][3])
              or normalize_name(admin["eup_myeon_dong_name"]) != admin_name
              or normalize_name(legal["eup_myeon_dong_name"]) != legal_record[1][3]
              or admin["created_date"] != admin_record[2]
              or legal["created_date"] != legal_record[2]):
            reason = "OFFICIAL_OR_MASTER_ATTRIBUTES_CONFLICT"
        elif pair in edges:
            raise ValueError(f"{mix_path.name}:{number}: duplicate active relationship {pair}")

        if reason:
            dispositions[reason] += 1
            exceptions.append(dict(source_row_number=number, admin_dong_id=admin_code,
                                   legal_dong_code=legal_code, reason=reason))
            continue
        dispositions["MATCHED"] += 1
        edges[pair] = {
            "handled_record_id": digest([admin_code, legal_code, as_of.isoformat(), edition]),
            "admin_dong_id": admin_code,
            "legal_dong_code": legal_code,
            "admin_region_code_version": admin["region_code_version"],
            "legal_region_code_version": legal["region_code_version"],
            "reference_date": as_of,
            "source_edition": edition,
            "source_file_name": mix_path.name,
            "source_version": source_sha256,
            "source_row_number": number,
            "source_locator": f"txt:line={number}",
            "official_admin_row_number": admin_record[0],
            "official_legal_row_number": legal_record[0],
            "relation_created_date": created,
            "relation_abolished_date": abolished,
            "effective_from": None,
            "effective_to": None,
            "mapping_method": "MOIS_OFFICIAL_CROSSWALK",
            "mapping_status": "MATCHED",
        }

    admin_degree = Counter(a for a, _ in edges)
    legal_degree = Counter(l for _, l in edges)
    legal_scope = {code for code, row in legals.items() if row["region_level"] == "EUP_MYEON_DONG"}
    audit = {
        "official_seoul_input_rows": sum(dispositions.values()),
        "dispositions": dict(dispositions),
        "admin_coverage": {"matched_codes": len(admin_degree), "target_codes": len(admins),
                           "multiple_relations": sum(n > 1 for n in admin_degree.values()),
                           "unmatched_codes": sorted(admins.keys() - admin_degree.keys())},
        "legal_coverage": {"matched_codes": len(legal_degree), "target_codes": len(legal_scope),
                           "multiple_relations": sum(n > 1 for n in legal_degree.values()),
                           "unmatched_codes": sorted(legal_scope - legal_degree.keys())},
        "unverified_relations": exceptions,
    }
    return [edges[pair] for pair in sorted(edges)], audit


def audit_observed_pairs(table, admins, legals, official_rows):
    official = {(row["admin_dong_id"], row["legal_dong_code"]) for row in official_rows}
    observed, conflicts = set(), Counter()
    counts = Counter()
    for batch in table.iter_batches(columns=["admin_dong_id", "address_legal_dong_code", "sigungu_code"]):
        admin_ids, legal_ids, districts = (column.to_pylist() for column in batch.columns)
        for a, l, district in zip(admin_ids, legal_ids, districts, strict=True):
            if a not in admins or l not in legals or legals[l]["region_level"] != "EUP_MYEON_DONG":
                counts["missing_master_key"] += 1
                continue
            pair = (a, l)
            observed.add(pair)
            counts["observed_valid_key_rows"] += 1
            if admins[a]["sigungu_code"] != legals[l]["sigungu_code"] or district != admins[a]["sigungu_code"]:
                conflicts[pair] += 1
    return dict(counts, observed_pairs=len(observed), district_conflict_rows=sum(conflicts.values()),
                district_conflict_pairs=len(conflicts), official_pairs_observed=len(observed & official),
                observed_pairs_absent_from_official=(len(observed - official) if official else None),
                district_conflicts=[{"admin_dong_id": a, "legal_dong_code": l, "rows": n}
                                    for (a, l), n in sorted(conflicts.items())])
