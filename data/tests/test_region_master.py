from datetime import date

import pyarrow as pa
import pytest

from data.handling.region.run_region_master import build_master
from data.integration.map_legal_admin_dongs import LAYOUTS, build_crosswalk, read_seoul_records


AS_OF = date(2026, 10, 30)
LEGAL_REFERENCE = date(2026, 6, 30)
CREATED = date(1998, 1, 1)
ADMIN_CODES = ("1111051500", "1111053000")
LEGAL_CODES = ("1111010100", "1111010200")


def region(code, name, *, admin=False, level="EUP_MYEON_DONG"):
    reference = AS_OF if admin else LEGAL_REFERENCE
    return {
        "admin_dong_id" if admin else "legal_dong_code": code,
        "record_id": code, "region_code_version": reference.isoformat(),
        "reference_date": reference, "region_level": level,
        "region_code_system": "MOIS_ADMIN_DONG" if admin else "MOLIT_LEGAL_DONG",
        "sido_code": "11", "sigungu_code": None if level == "SIDO" else code[:5],
        "created_date": CREATED, "quality_status": "PASS", "eup_myeon_dong_name": name,
    }


def fixed_width_file(tmp_path, kind, rows):
    width, slices, header = LAYOUTS[kind]
    lines = []
    for fields in (header, *rows):
        line = bytearray(b" " * width)
        for field, (start, end) in zip(fields, slices, strict=True):
            value = field.encode("cp949")
            assert len(value) <= end - start
            line[start:start + len(value)] = value
        lines.append(bytes(line))
    path = tmp_path / kind
    path.write_bytes(b"\r\n".join(lines) + b"\r\n")
    return path


def test_legal_master_preserves_upper_regions_and_has_stable_order():
    rows = [region(LEGAL_CODES[0], "청운동"), region("1100000000", None, level="SIDO"),
            region("1111000000", None, level="SIGUNGU")]
    first, validated = build_master(pa.Table.from_pylist(rows), "legal_dong_code", "MOLIT_LEGAL_DONG")
    second, _ = build_master(pa.Table.from_pylist(rows[::-1]), "legal_dong_code", "MOLIT_LEGAL_DONG")
    assert validated["status"] == "PASS"
    assert first.equals(second)
    assert first["region_level"].to_pylist() == ["SIDO", "SIGUNGU", "EUP_MYEON_DONG"]


@pytest.mark.parametrize("bad_code", [None, 1111010100, "111101010", "4111010100"])
def test_rejects_invalid_legal_key(bad_code):
    row = region(LEGAL_CODES[0], "청운동") | {"legal_dong_code": bad_code}
    with pytest.raises(ValueError):
        build_master(pa.Table.from_pylist([row]), "legal_dong_code", "MOLIT_LEGAL_DONG")


def test_rejects_duplicate_code_in_same_version():
    row = region(LEGAL_CODES[0], "청운동")
    with pytest.raises(ValueError, match="duplicate_primary_key"):
        build_master(pa.Table.from_pylist([row, row]), "legal_dong_code", "MOLIT_LEGAL_DONG")


def test_fixed_width_header_is_checked(tmp_path):
    path = fixed_width_file(tmp_path, "mix", [])
    path.write_bytes(b" " * 164 + b"\r\n")
    with pytest.raises(ValueError, match="unexpected header"):
        list(read_seoul_records(path, "mix"))


def test_crosswalk_preserves_m_to_n_and_holds_conflicts(tmp_path):
    city, district = "서울특별시", "종로구"
    names_a, names_l = ("청운효자동", "사직동"), ("청운동", "신교동")
    admins = {code: region(code, name, admin=True) for code, name in zip(ADMIN_CODES, names_a, strict=True)}
    legals = {code: region(code, name) for code, name in zip(LEGAL_CODES, names_l, strict=True)}
    h = fixed_width_file(tmp_path, "H", [
        (code, city, district, name, "19980101", "") for code, name in zip(ADMIN_CODES, names_a, strict=True)
    ])
    b = fixed_width_file(tmp_path, "B", [
        (code, city, district, name, name, "19980101", "") for code, name in zip(LEGAL_CODES, names_l, strict=True)
    ])
    pairs = [(0, 0), (0, 1), (1, 0)]
    records = [(ADMIN_CODES[i], city, district, names_a[i], LEGAL_CODES[j], names_l[j], "19980101", "")
               for i, j in pairs]
    records.extend([
        (ADMIN_CODES[1], city, "중구", names_a[1], LEGAL_CODES[1], names_l[1], "19980101", ""),
        (ADMIN_CODES[1], city, district, names_a[1], LEGAL_CODES[1], names_l[1], "19980101", "20260101"),
    ])
    mix = fixed_width_file(tmp_path, "mix", records)
    rows, audit = build_crosswalk(mix, h, b, admins, legals, as_of=AS_OF, edition="20261026", source_sha256="a" * 64)
    assert {(row["admin_dong_id"], row["legal_dong_code"]) for row in rows} == {
        (ADMIN_CODES[i], LEGAL_CODES[j]) for i, j in pairs
    }
    assert all(row["effective_from"] is None and row["relation_created_date"] == CREATED for row in rows)
    assert audit["admin_coverage"]["multiple_relations"] == audit["legal_coverage"]["multiple_relations"] == 1
    assert audit["dispositions"] == {"MATCHED": 3, "OFFICIAL_OR_MASTER_ATTRIBUTES_CONFLICT": 1,
                                     "INACTIVE_AT_REFERENCE_DATE": 1}
