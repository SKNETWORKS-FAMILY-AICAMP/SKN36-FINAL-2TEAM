"""정제한 모집공고(C09)에서 서울 공고를 골라 공고 표와 공급 표로 나눈다(DH-034, DBD-067).

- 공고 표: 공고 1건에 1행. 화면은 지금 공고 제목·기간·링크만 보여 준다.
- 공급 표: 공고 1건의 공급 1줄에 1행(설계안). 단지 번호가 있으면 단지 1곳(COMPLEX),
  0이면 단지 없이 시군구별로 묶인 공급(AREA, 매입임대·전세임대)이다.
- 모집 중인지는 날짜가 지나면 바뀌므로 저장하지 않는다. 조회할 때 신청 기간으로 계산한다.
- 신청 자격은 API가 주지 않아 비워 둔다(eligibility_text NULL 허용, 2026-12-21 V19).
"""

import json

import pyarrow as pa

from data.common.promotion import digest

VERSION = "1.0.0"
DATASET = "public_rental_notices"
NOTICES = "public_rental_notices.parquet"
SUPPLIES = "public_rental_supplies.parquet"
SEOUL_CODE = "11"

# 공급 줄이 여럿이어도 공고마다 하나여야 하는 칸. 마이홈 주소(pcUrl)는 단지마다 달라 공급 표에 둔다.
NOTICE_FIELDS = (
    "notice_title", "house_type_name", "supply_type_name", "provider_name", "published_at",
    "application_start_date", "application_end_date", "winner_announcement_date", "notice_status",
    "notice_url", "previous_notice_id", "collected_at",
)
SOURCE_COLUMNS = ("source_dataset_id", "source_file_name", "source_version", "preprocessing_version")

TEXT, DATE, MONEY, COUNT = pa.string(), pa.date32(), pa.int64(), pa.int64()


def required(name, kind=TEXT):
    return pa.field(name, kind, nullable=False)


TRACE = [
    *(required(name) for name in SOURCE_COLUMNS),
    required("handled_record_id"), required("handling_version"), required("lineage_id"),
    required("handling_quality_status"),
]
NOTICE_SCHEMA = pa.schema([
    required("notice_id"), required("revision", pa.int32()), required("title"), required("housing_type"),
    ("supply_type", TEXT), ("provider_name", TEXT),
    required("region_code"), required("region_code_system"), required("region_code_raw"),
    ("published_date", DATE), ("start_date", DATE), ("end_date", DATE), ("winner_announcement_date", DATE),
    ("eligibility_text", TEXT), required("eligibility_text_status"), required("official_url"),
    ("notice_kind", TEXT), ("previous_notice_id", TEXT), required("collected_at"),
    required("supply_line_count", COUNT), *TRACE,
])
SUPPLY_SCHEMA = pa.schema([
    required("notice_id"), required("complex_no"), required("supply_level"),
    ("complex_name", TEXT), ("address", TEXT), ("sigungu_name", TEXT), ("pnu", TEXT),
    ("deposit_won", MONEY), ("rent_won", MONEY), required("amount_basis"),
    ("supply_count", COUNT), ("jeonse_lease_supply_count", COUNT), ("jeonse_lease_supply_note", TEXT),
    ("total_household_count", COUNT), ("myhome_url", TEXT),
    required("source_record_id"), required("source_row_number", pa.int64()), required("source_locator"),
    required("input_record_id"), *TRACE,
])
SCHEMAS = {NOTICES: NOTICE_SCHEMA, SUPPLIES: SUPPLY_SCHEMA}
FEATURES = {"DH-034": [NOTICES, SUPPLIES]}
DEFINITIONS = [
    ("region_code", "공급 줄의 시도가 서울이면 11. 서울 줄이 하나도 없으면 공고를 넣지 않음", "서울 공고만 안내"),
    ("official_url", "원천 공고 주소(url)", "공고 링크 안내"),
    ("notice_kind", "원천 sttusNm 그대로(일반공고·정정공고). 모집 중 여부가 아님", "정정 공고 표시"),
    ("complex_no", "단지 번호(houseSn). 0이면 '0:시군구'(시군구가 없으면 '0:전체'), 겹치면 해시 6자리 덧붙임", "공급 표 기본키"),
    ("jeonse_lease_supply_count", "전세임대 공급 호수(suplyHoCo) 앞의 숫자. 뒤에 붙은 설명은 jeonse_lease_supply_note", "공급 규모 안내"),
    ("amount_basis", "단지 줄은 원천 보증금·월세 그대로(SOURCE_LISTED), 시군구별 줄은 원천이 0이라 NOT_PROVIDED", "비용 안내(다음 단계)"),
]


def trace(record, output, key, warning):
    handled = digest([output, key, record["source_version"]])
    return {
        **{name: record[name] for name in SOURCE_COLUMNS},
        "handled_record_id": handled, "handling_version": VERSION,
        "lineage_id": digest([output, handled]), "handling_quality_status": "WARNING" if warning else "PASS",
    }


def notice_row(notice_id, rows):
    first = rows[0]
    return {
        "notice_id": notice_id, "revision": 1,
        "title": first["notice_title"], "housing_type": first["house_type_name"] or first["supply_type_name"],
        "supply_type": first["supply_type_name"], "provider_name": first["provider_name"],
        "region_code": SEOUL_CODE, "region_code_system": "SIDO",
        "region_code_raw": ",".join(sorted({row["sido_name"] for row in rows})),
        "published_date": first["published_at"], "start_date": first["application_start_date"],
        "end_date": first["application_end_date"], "winner_announcement_date": first["winner_announcement_date"],
        "eligibility_text": None, "eligibility_text_status": "NOT_PROVIDED", "official_url": first["notice_url"],
        "notice_kind": first["notice_status"], "previous_notice_id": first["previous_notice_id"],
        "collected_at": first["collected_at"], "supply_line_count": len(rows),
        **trace(first, NOTICES, notice_id, any(row["quality_status"] != "PASS" for row in rows)),
    }


def complex_numbers(rows):
    """공고 안에서 겹치지 않는 공급 번호."""
    names = [row["house_serial_no"] if row["supply_level"] == "COMPLEX" else f"0:{row['sigungu_name'] or '전체'}"
             for row in rows]
    return [name if names.count(name) == 1 or row["supply_level"] == "COMPLEX"
            else f"{name}:{digest(row['source_record_id'])[:6]}" for name, row in zip(names, rows)]


def supply_row(notice_id, complex_no, record):
    area = record["supply_level"] == "AREA"
    # 시군구별 줄은 집마다 보증금이 달라 원천이 0을 준다. 0원으로 안내하지 않도록 비운다.
    unknown = area and not record["min_deposit"] and not record["min_monthly_rent"]
    return {
        "notice_id": notice_id, "complex_no": complex_no, "supply_level": record["supply_level"],
        "complex_name": record["complex_name"], "address": record["address"],
        "sigungu_name": record["sigungu_name"], "pnu": record["pnu"],
        "deposit_won": None if unknown else record["min_deposit"],
        "rent_won": None if unknown else record["min_monthly_rent"],
        "amount_basis": "NOT_PROVIDED" if unknown else "SOURCE_LISTED",
        "supply_count": record["supply_unit_count"],
        "jeonse_lease_supply_count": record["jeonse_lease_supply_unit_count"],
        "jeonse_lease_supply_note": record["jeonse_lease_supply_note"],
        "total_household_count": record["total_household_count"],
        "myhome_url": record["myhome_pc_url"],
        "source_record_id": record["source_record_id"], "source_row_number": record["source_row_number"],
        "source_locator": record["source_locator"], "input_record_id": record["record_id"],
        **trace(record, SUPPLIES, f"{notice_id}|{complex_no}", record["quality_status"] != "PASS"),
    }


def excluded(record, disposition, reason):
    return {"record_id": record["record_id"], "notice_id": record["notice_id"],
            "house_serial_no": record["house_serial_no"], "sido_name": record["sido_name"],
            "disposition": disposition, "reason": reason, "source_locator": record["source_locator"]}


def problem(rows):
    """공고를 넣지 못하는 까닭. 없으면 None."""
    differ = [name for name in NOTICE_FIELDS if len({json.dumps(row[name], default=str) for row in rows}) > 1]
    if differ:
        return f"공급 줄마다 공고 값이 다름: {', '.join(differ)}"
    first = rows[0]
    if not first["notice_title"]:
        return "공고명 없음"
    if not (first["house_type_name"] or first["supply_type_name"]):
        return "주택 유형 없음"
    if not first["notice_url"]:
        return "공고 주소 없음"
    return None


def build(records):
    """(outputs, excluded). 모든 입력 행은 결과 또는 제외 목록 중 한 곳에만 들어간다."""
    groups, out = {}, []
    for record in sorted(records, key=lambda r: (r["notice_id"], r["source_record_id"])):
        if record["processing_status"] == "OUT_OF_SCOPE":
            out.append(excluded(record, "OUT_OF_SCOPE", "서울 밖 공급"))
        else:
            groups.setdefault(record["notice_id"], []).append(record)

    notices, supplies = [], []
    for notice_id, rows in groups.items():
        seoul = [row for row in rows if row["region_status"] == "IN_SCOPE"]
        unknown = [row for row in rows if row["region_status"] != "IN_SCOPE"]
        reason = "시도 확인 필요" if not seoul else problem(seoul)
        if reason:
            out += [excluded(row, "PENDING_REVIEW", reason) for row in rows]
            continue
        out += [excluded(row, "PENDING_REVIEW", "시도 확인 필요") for row in unknown]
        notices.append(notice_row(notice_id, seoul))
        supplies += [supply_row(notice_id, number, row) for number, row in zip(complex_numbers(seoul), seoul)]
    return {NOTICES: notices, SUPPLIES: supplies}, out


def relations(outputs, base, cleaned):
    """lineage: 공고 1행은 그 공고의 서울 공급 줄 모두에서, 공급 1행은 줄 하나에서 나왔다."""
    links, by_notice = [], {}
    for row in outputs[SUPPLIES]:
        by_notice.setdefault(row["notice_id"], []).append(row["input_record_id"])
        links.append((SUPPLIES, row, row["input_record_id"]))
    for row in outputs[NOTICES]:
        links += [(NOTICES, row, source) for source in by_notice[row["notice_id"]]]
    return [dict(output_file=(base / name).as_posix(), handled_record_id=row["handled_record_id"],
                 input_file=cleaned, input_record_id=source, relation_type="SOURCE_RECORD",
                 lineage_id=row["lineage_id"]) for name, row, source in links]


def rules(outputs):
    """공통 validate_rows에 넘길 검사 기준."""
    ids = {(row["notice_id"],) for row in outputs[NOTICES]}
    money = (0, 10 ** 13)
    return {
        NOTICES: dict(
            required=NOTICE_SCHEMA.names, not_null=[f.name for f in NOTICE_SCHEMA if not f.nullable],
            primary_key=("notice_id",), types={"revision": int, "supply_line_count": int},
            allowed={"region_code": {SEOUL_CODE}, "region_code_system": {"SIDO"},
                     "eligibility_text_status": {"NOT_PROVIDED"}, "handling_quality_status": {"PASS", "WARNING"}},
            ranges={"supply_line_count": (1, 10 ** 6)},
            dates=("published_date", "start_date", "end_date", "winner_announcement_date"),
            periods=(("start_date", "end_date"),), expected_count=len(ids)),
        SUPPLIES: dict(
            required=SUPPLY_SCHEMA.names, not_null=[f.name for f in SUPPLY_SCHEMA if not f.nullable],
            primary_key=("notice_id", "complex_no"), references={("notice_id",): ids},
            allowed={"supply_level": {"COMPLEX", "AREA"}, "amount_basis": {"SOURCE_LISTED", "NOT_PROVIDED"},
                     "handling_quality_status": {"PASS", "WARNING"}},
            ranges={"deposit_won": money, "rent_won": money, "supply_count": (0, 10 ** 6),
                    "jeonse_lease_supply_count": (0, 10 ** 7),
                    "total_household_count": (0, 10 ** 7)},
            expected_count=len(outputs[SUPPLIES])),
    }
