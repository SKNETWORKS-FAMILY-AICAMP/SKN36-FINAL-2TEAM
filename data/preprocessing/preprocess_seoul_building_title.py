"""서울 건축물대장 표제부 정제본을 원본·C04와 대사해 표준화한다."""

import argparse
import csv
import hashlib
import json
import platform
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from data.integration.enrich_rent import csv_rows
from data.integration.enrich_seoul_building_basic import DEFAULT_TITLE as DEFAULT_RAW
from data.integration.enrich_seoul_building_title import (
    BASIC_INPUT_COLUMNS, BASIC_OUTPUT_COLUMNS, BUILDING_KINDS, DEFAULT_BASIC,
    DEFAULT_OUTPUT as DEFAULT_INPUT, DEFAULT_TITLE as DEFAULT_C04, DERIVED_COLUMNS,
    OUTPUT_COLUMNS, QUANTITY_COLUMNS, SEOUL_DISTRICT, STORAGE, TITLE_INPUT_COLUMNS, approval_fields,
)
from data.preprocessing.preprocess_seoul_building_basic import ORIGINAL_ROW, SNAPSHOT
from data.preprocessing.subset_building_data import DATASETS, KIND, LOT, PARENT, PK, parse_row, zip_rows


TITLE = DATASETS["title"]
MEMBER = f"mart_djy_{TITLE.member_no:02d}.txt"
DATASET = "molit_seoul_building_title"
PERIOD = f"{SNAPSHOT[:4]}-{SNAPSHOT[4:]}"
VERSION = "1.2"
DEFAULT_OUTPUT = STORAGE / "interim" / "housing"
EXPECTED_ROWS = 584_015
EXPECTED_MISSING_BASIC = 76
BATCH_SIZE = 8192
TEXT_FIELDS = {
    "building_dong_name": "동_명", "building_role_code": "주_부속_구분_코드",
    "main_use_code": "주_용도_코드", "main_use_name": "주_용도_코드_명", "other_use": "기타_용도",
    "land_address": "대지_위치", "road_address": "도로명_대지_위치", "building_name": "건물_명",
    "lot_type_code": LOT[2], "lot_main_no": LOT[3], "lot_sub_no": LOT[4],
    "special_lot_name": "특수지_명", "block": "블록", "lot": "로트",
}
COUNTS = {
    "floor_count": ("지상_층_수", "층"), "floors_below_ground": ("지하_층_수", "층"),
    "indoor_mechanical_parking_count": ("옥내_기계식_대수(대)", "대"),
    "outdoor_mechanical_parking_count": ("옥외_기계식_대수(대)", "대"),
    "indoor_self_parking_count": ("옥내_자주식_대수(대)", "대"),
    "outdoor_self_parking_count": ("옥외_자주식_대수(대)", "대"),
}
QUANTITIES = dict(zip(("household_count", "family_count", "unit_count"),
                      zip(QUANTITY_COLUMNS, ("세대", "가구", "호"), strict=True), strict=True))
AREAS = {"building_area": "건축_면적(㎡)", "gross_floor_area": "연면적(㎡)"}
DISTRICT, DONG = LOT[:2]


def clean(value):
    return unicodedata.normalize("NFC", value.strip()) or None


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(dump(value).encode("utf-8")).hexdigest()


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def json_file(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def ordinal(value):
    value = value.strip()
    return int(value) if re.fullmatch(r"[1-9][0-9]{0,17}", value) else None


def ordered_rows(source, columns, row_numbers=False):
    previous = 0
    with closing(csv_rows(source, columns, exact=True)) as rows:
        for number, row in rows:
            locator = ordinal(row[ORIGINAL_ROW])
            if locator is not None:
                if locator < previous or (row_numbers and locator == previous):
                    raise ValueError(f"{source.name} {number:,}행의 원본_행 순서 또는 중복 오류")
                previous = locator
            elif row_numbers:
                raise ValueError(f"{source.name} {number:,}행의 원본_행 오류")
            yield number, locator, row


def index_title(db, source):
    db.execute("CREATE TABLE title (pk TEXT PRIMARY KEY, fingerprint TEXT, conflict INTEGER DEFAULT 0, kept INTEGER)")

    def entries():
        fields = [field for field in OUTPUT_COLUMNS if field != ORIGINAL_ROW]
        for number, _, row in ordered_rows(source, OUTPUT_COLUMNS):
            if number % 100_000 == 0:
                print(f"서울 정제본 PK 확인 {number:,}행", flush=True)
            if pk := clean(row[PK]):
                yield pk, digest([row[field] for field in fields])

    with db:
        db.executemany("""INSERT INTO title(pk,fingerprint) VALUES (?,?) ON CONFLICT(pk)
            DO UPDATE SET conflict = title.conflict OR (title.fingerprint <> excluded.fingerprint)""", entries())


def put(record, name, value, status=None):
    record[name] = value
    record[f"{name}_status"] = status or ("VALID" if value is not None else "NOT_PROVIDED")


def nonnegative(value):
    value = clean(value)
    if value is None:
        return None, "NOT_PROVIDED"
    if not re.fullmatch(r"[0-9]+", value) or len(value.lstrip("0")) > 19:
        return None, "INVALID_VALUE"
    parsed = int(value.lstrip("0") or "0")
    return (parsed, "VALID") if parsed <= 2**63 - 1 else (None, "INVALID_VALUE")


def area(value):
    value = clean(value)
    if value is None:
        return None, "NOT_PROVIDED"
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        return None, "INVALID_VALUE"
    integer, _, fraction = value.partition(".")
    if len(integer.lstrip("0")) > 14 or len(fraction.rstrip("0")) > 4:
        return None, "INVALID_VALUE"
    return Decimal(value), "VALID"


def standardize(row, original, c04, input_row, number, args):
    pk = clean(row[PK])
    district = clean(row[DISTRICT])
    source_district = clean(original[DISTRICT])
    kind = clean(original[KIND])
    record = {
        "registry_pk": pk, "registry_kind_code": kind, "sido_code": "11", "sigungu_code": district,
        "region_status": "IN_SCOPE", "region_code_system": "KR_LEGAL_DONG", "region_code_version": None,
        "region_code_version_status": "UNVERIFIED", "region_code_raw": original[DONG] or None,
        "source_dataset_id": DATASET, "source_archive_name": args.raw.name, "source_file_name": MEMBER,
        "source_record_id": original[PK], "source_row_number": number, "source_locator": f"{MEMBER}:line={number}",
        "source_version": PERIOD, "reference_period": PERIOD, "preprocessing_version": VERSION,
        "record_id": digest([DATASET, PERIOD, pk]), "input_file_name": args.input.name, "input_row_number": input_row,
        "c04_file_name": args.c04.name, "c04_row_number": c04[0] if c04 else None,
        "basic_archive_name": clean(row["기본개요_원본_파일"]), "basic_source_file_name": "mart_djy_01.txt",
        "basic_source_row_number": ordinal(row["기본개요_원본_행"]), "basic_link_status_raw": clean(row["건물_행정동_연결_상태"]),
        "title_source_fields_json": dump(original),
        "basic_linked_fields_json": dump({field: row[field] for field in BASIC_OUTPUT_COLUMNS}),
        "previous_derived_fields_json": dump({field: row[field] for field in DERIVED_COLUMNS}),
        "c04_quantities_json": dump({field: c04[1][field] for field in QUANTITY_COLUMNS}) if c04 else None,
        "prior_quantity_fields_json": dump({field: row[field] for field in QUANTITY_COLUMNS}),
    }
    warnings = set()
    if source_district != district:
        warnings.add("TITLE_AND_BASIC_DISTRICT_DIFFER")
    if not (record["basic_archive_name"] and record["basic_source_row_number"]):
        warnings.add("BASIC_LINK_PROVENANCE_INCOMPLETE")
    if c04 is None:
        warnings.add("C04_NOT_MATCHED")
    for name, field in TEXT_FIELDS.items():
        put(record, name, clean(original[field]))
    put(record, "parent_registry_pk", clean(row[PARENT]))
    put(record, "address", record["road_address"] or record["land_address"])
    record["address_type"] = "ROAD_NAME" if record["road_address"] else "LAND_LOT" if record["address"] else None
    legal_suffix = clean(original[DONG])
    legal = clean(row["결합_법정동코드"])
    valid_legal = bool(legal_suffix and legal_suffix != "00000" and legal == district + legal_suffix
                       and re.fullmatch(r"[0-9]{10}", legal) and source_district == district)
    put(record, "legal_dong_code", legal if valid_legal else None,
        "VALID" if valid_legal else "CONFLICT" if legal else "UNVERIFIED")
    for name, column, pattern, states in (
        ("building_mgmt_no", "건물관리번호", r"[0-9]{25}", {"건물·행정동 확정", "건물만 확정"}),
        ("admin_dong_id", "행정동코드", district + r"[0-9]{5}", {"건물·행정동 확정", "행정동만 확정"}),
    ):
        value = clean(row[column])
        valid = bool(value and re.fullmatch(pattern, value) and record["basic_source_row_number"]
                     and record["basic_archive_name"] and record["basic_link_status_raw"] in states)
        put(record, name, value if valid else None, "VALID" if valid else "UNVERIFIED")
        if value and not valid:
            warnings.add(f"PREVIOUS_{name.upper()}_UNVERIFIED")
    record["admin_dong_code_system"] = "KR_MOIS_ADMIN_DONG" if record["admin_dong_id"] else None
    record["admin_dong_code_version"] = PERIOD if record["admin_dong_id"] else None
    for field in ("building_role", "housing_type", "housing_subtype"):
        put(record, field, clean(row[field]), "VALID" if clean(row[field]) else "UNVERIFIED")

    approval, year, month, precision, state = approval_fields(original["사용승인_일"])
    status = {"정상": "VALID", "결측": "NOT_PROVIDED", "기준월 이후": "TIME_MISMATCH"}.get(state, "INVALID_VALUE")
    put(record, "approval_date", date.fromisoformat(approval) if approval else None,
        "NOT_APPLICABLE" if status == "VALID" and not approval else status)
    put(record, "approval_year", year or None, "VALID" if year else status)
    put(record, "approval_month", month or None, "NOT_APPLICABLE" if status == "VALID" and not month else status)
    put(record, "approval_precision", precision or None, "VALID" if precision else status)
    if (str(approval), str(year), str(month), str(precision), state) != tuple(
        row[name].strip() for name in ("approval_date", "approval_year", "approval_month", "approval_precision", "승인일_상태")
    ):
        warnings.add("PREVIOUS_APPROVAL_FIELDS_DIFFER")
    for name, (field, _) in COUNTS.items():
        put(record, name, *nonnegative(original[field]))
    for name, field in AREAS.items():
        put(record, name, *area(original[field]))
        if record[name] == 0:
            warnings.add("ZERO_AREA_REPORTED")
    for name, (field, _) in QUANTITIES.items():
        raw_value = original[field].strip()
        prior_value = row[field].strip()
        if c04 is None:
            put(record, name, None, "UNVERIFIED")
        elif raw_value != prior_value or c04[1][field].strip() != prior_value:
            put(record, name, None, "CONFLICT")
        else:
            put(record, name, *nonnegative(raw_value))
    for key, value in record.items():
        if key.endswith("_status") and value in {"CONFLICT", "INVALID_VALUE", "TIME_MISMATCH"}:
            warnings.add(f"{key.removesuffix('_status').upper()}_{value}")
    if any(record[name] is None for name in ("main_use_code", "approval_year", *QUANTITIES)):
        warnings.add("INCOMPLETE_TITLE_FIELDS")
    record["warning_reasons"] = sorted(warnings)
    record["quality_status"] = "WARNING" if warnings else "PASS"
    return record


def reconcile(db, args, national, c04, rejected, excluded, counts, reasons):
    raw_number, payload = 0, None
    check = next(c04, None)
    with closing(ordered_rows(args.input, OUTPUT_COLUMNS)) as rows:
        for input_row, number, row in rows:
            counts["input"] += 1
            if input_row % 100_000 == 0:
                print(f"전국 원본·C04 대사 {input_row:,}행", flush=True)
            pk, district, kind = (clean(row[field]) for field in (PK, DISTRICT, KIND))
            trace = {"input_row_number": input_row, "source_record_id": pk, "source_archive_name": args.raw.name,
                     "source_file_name": MEMBER, "source_row_number": number}
            disposition, details = "rejected", {}
            if not pk or number is None or row["기준월"].strip() != SNAPSHOT or kind not in BUILDING_KINDS:
                reason = "INVALID_REQUIRED_FIELD"
            elif clean(row["표제부_입력_파일"]) != clean(args.c04.name):
                reason = "C04_FILE_NAME_MISMATCH"
            elif not district or not re.fullmatch(r"[0-9]{5}", district):
                reason = "UNVERIFIED_DISTRICT"
            elif not SEOUL_DISTRICT.fullmatch(district):
                disposition, reason = "out_of_scope", "OUTSIDE_SEOUL"
            else:
                while raw_number < number and (item := next(national, None)) is not None:
                    raw_number, payload = item
                original, error = parse_row(payload, TITLE) if raw_number == number else (None, "원본 행 없음")
                if original is None:
                    reason, details = "SOURCE_ROW_UNREADABLE", {"source_error": error}
                else:
                    differences = [field for field in (*TITLE.kept, KIND) if original[field] != row[field]]
                    original_district = clean(original[DISTRICT])
                    if differences:
                        reason, details = "SOURCE_ROW_MISMATCH", {"columns": differences}
                    elif original_district and re.fullmatch(r"[0-9]{5}", original_district) and not SEOUL_DISTRICT.fullmatch(original_district):
                        reason = "SOURCE_AND_LINKED_BASIC_SCOPE_CONFLICT"
                    else:
                        counts["source_verified"] += 1
                        conflict, kept = db.execute("SELECT conflict,kept FROM title WHERE pk=?", (pk,)).fetchone()
                        if conflict:
                            reason = "CONFLICTING_REGISTRY_PK"
                        elif kept is not None:
                            disposition, reason = "duplicate", "IDENTICAL_REGISTRY_PK"
                            details = {"kept_input_row_number": kept}
                        else:
                            while check is not None and check[1] < number:
                                check = next(c04, None)
                            match = (check[0], check[2]) if check is not None and check[1] == number and all(
                                check[2][field] == row[field] for field in TITLE.kept
                            ) else None
                            counts["c04_matched" if match else "c04_unmatched"] += 1
                            db.execute("UPDATE title SET kept=? WHERE pk=?", (input_row, pk))
                            counts["accepted"] += 1
                            yield standardize(row, original, match, input_row, number, args)
                            continue
            counts[disposition] += 1
            reasons[reason] += 1
            log = rejected if disposition == "rejected" else excluded
            log.write(dump({**trace, "disposition": disposition, "reason": reason, **details,
                            "quality_status": "FAIL" if disposition == "rejected" else None}) + "\n")


def audit_basic_coverage(db, source, log):
    counts = Counter(dict.fromkeys(("building_rows", "without_input_title", "with_input_title_not_accepted"), 0))
    seen = set()
    print("기존 기본개요의 표제부 존재 여부 확인", flush=True)
    for _, row in csv_rows(source, (PK, KIND, DISTRICT, "기준월", ORIGINAL_ROW, "원본_파일")):
        if row[KIND].strip() not in BUILDING_KINDS:
            continue
        pk = clean(row[PK])
        number = ordinal(row[ORIGINAL_ROW])
        if not pk or pk in seen or not number or not SEOUL_DISTRICT.fullmatch(row[DISTRICT].strip()) or row["기준월"].strip() != SNAPSHOT:
            raise ValueError(f"{source.name} 기본개요 건물동의 PK·서울 범위·원본 행 또는 기준월 오류")
        seen.add(pk)
        counts["building_rows"] += 1
        hit = db.execute("SELECT kept FROM title WHERE pk=?", (pk,)).fetchone()
        if hit is not None and hit[0] is not None:
            continue
        reason = "without_input_title" if hit is None else "with_input_title_not_accepted"
        counts[reason] += 1
        log.write(dump({"basic_registry_pk": pk, "basic_source_row_number": number,
                        "basic_archive_name": row["원본_파일"], "reason": reason}) + "\n")
    if not counts["building_rows"]:
        raise ValueError(f"{source.name}에 서울 기본개요 건물동이 없습니다.")
    return dict(counts)


def arrow_schema(pa):
    required = """registry_pk registry_kind_code sido_code sigungu_code region_status region_code_system
        source_dataset_id source_archive_name source_file_name source_record_id source_row_number source_locator
        source_version reference_period preprocessing_version record_id input_file_name input_row_number c04_file_name
        basic_source_file_name title_source_fields_json basic_linked_fields_json previous_derived_fields_json
        prior_quantity_fields_json quality_status warning_reasons""".split()
    nullable = """region_code_version region_code_version_status region_code_raw c04_row_number c04_quantities_json
        basic_archive_name basic_source_row_number basic_link_status_raw address_type admin_dong_code_system
        admin_dong_code_version""".split()
    integer = "source_row_number input_row_number c04_row_number basic_source_row_number approval_year".split()
    typed = {field: pa.int64() for field in (*integer, *COUNTS, *QUANTITIES)}
    typed.update({field: pa.decimal128(18, 4) for field in AREAS})
    typed.update(approval_date=pa.date32(), warning_reasons=pa.list_(pa.string()))
    field_types = [pa.field(field, typed.get(field, pa.string()), nullable=False) for field in required]
    field_types.extend(pa.field(field, typed.get(field, pa.string())) for field in nullable)
    with_status = (*TEXT_FIELDS, *COUNTS, *QUANTITIES, *AREAS, "parent_registry_pk", "address", "legal_dong_code",
                   "building_mgmt_no", "admin_dong_id", "approval_date", "approval_year", "approval_month",
                   "approval_precision", "building_role", "housing_type", "housing_subtype")
    for field in with_status:
        field_types.extend((pa.field(field, typed.get(field, pa.string())),
                            pa.field(f"{field}_status", pa.string(), nullable=False)))
    return pa.schema(field_types)


def schema_document(schema):
    mapping = {field: (column, "national_title", None) for field, column in TEXT_FIELDS.items()}
    mapping.update({field: (column, "national_title", unit) for field, (column, unit) in COUNTS.items()})
    mapping.update({field: (column, "national_title_and_c04", unit) for field, (column, unit) in QUANTITIES.items()})
    mapping.update({field: (column, "national_title", "㎡") for field, column in AREAS.items()})
    for field in ("approval_date", "approval_year", "approval_month", "approval_precision"):
        mapping[field] = ("사용승인_일", "national_title", None)
    for field in ("building_role", "housing_type", "housing_subtype"):
        mapping[field] = (field, "previous_seoul_title", None)
    mapping.update(registry_pk=(PK, "national_title", None), registry_kind_code=(KIND, "national_title", None),
                   parent_registry_pk=(PARENT, "previous_basic_link", None),
                   building_mgmt_no=("건물관리번호", "previous_basic_link", None),
                   admin_dong_id=("행정동코드", "previous_basic_link", None),
                   legal_dong_code=("결합_법정동코드", "previous_basic_link_and_national_title", None))
    fields = []
    for field in schema:
        column, source, unit = mapping.get(field.name.removesuffix("_status"), (None, None, None))
        fields.append({"name": field.name, "type": str(field.type), "nullable": field.nullable,
                       "source_column": column, "source": source, "unit": unit if not field.name.endswith("_status") else None})
    return {"dataset_id": DATASET, "preprocessing_version": VERSION,
            "logical_key": ["source_dataset_id", "source_version", "registry_pk"], "primary_key": ["record_id"],
            "fields": fields, "rules": {"approval_date": "DAY 정밀도에만 날짜 부여. MONTH·YEAR 정밀도 별도 보존",
                                        "area": "decimal128(18,4), 원천 0 유지, 초과 정밀도는 NULL 및 오류 상태",
                                        "quantities": "전국 원본·서울 정제본·C04 합치 시 보존, 단위별 분리",
                                        "source_row_number": "ZIP 내부 TXT 물리 행 번호, 1부터 시작",
                                        "input_row_number": "서울 정제 CSV의 헤더 제외 논리 행 번호, 1부터 시작"}}


def export(args):
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as error:
        raise ValueError("Parquet 저장에 pyarrow가 필요합니다.") from error

    inputs = {"seoul_title": args.input, "national_title": args.raw, "c04": args.c04, "basic_coverage": args.basic}
    print("서울 정제본·전국 원본·C04·기본개요 파일 확인", flush=True)
    sources = {name: {"name": path.name, "sha256": file_hash(path)} for name, path in inputs.items()}
    sources["national_title"].update(provider="국토교통부", member=MEMBER, reference_period=PERIOD)
    identity = {"dataset_id": DATASET, "version": VERSION, "inputs": sources, "script_sha256": file_hash(Path(__file__)),
                "runtime": {"python": platform.python_version(), "pyarrow": pa.__version__}}
    run_id = f"{DATASET}_{SNAPSHOT}_{digest(identity)[:16]}"
    output = args.output / run_id
    if output.exists():
        raise ValueError(f"같은 입력과 설정의 결과가 이미 있습니다. {output}")
    args.output.mkdir(parents=True, exist_ok=True)
    counts = Counter(dict.fromkeys(("input", "accepted", "duplicate", "rejected", "out_of_scope", "source_verified",
                                    "c04_matched", "c04_unmatched"), 0))
    quality, reasons, warnings, kinds, zeros = Counter(), Counter(), Counter(), Counter(), Counter()
    statuses = defaultdict(Counter)
    schema = arrow_schema(pa)
    with TemporaryDirectory(prefix=".title-", dir=args.output) as work:
        stage = Path(work) / "result"
        (stage / "rejected").mkdir(parents=True)
        data = stage / f"{DATASET}_cleaned.parquet"
        with ExitStack() as stack:
            db = stack.enter_context(closing(sqlite3.connect(Path(work) / "title.sqlite")))
            index_title(db, args.input)
            raw = stack.enter_context(closing(zip_rows(args.raw, TITLE)))
            c04 = stack.enter_context(closing(ordered_rows(args.c04, TITLE_INPUT_COLUMNS, row_numbers=True)))
            rejected = stack.enter_context((stage / "rejected/rejected_records.jsonl").open("w", encoding="utf-8"))
            excluded = stack.enter_context((stage / "excluded_records.jsonl").open("w", encoding="utf-8"))
            missing = stack.enter_context((stage / "basic_without_title.jsonl").open("w", encoding="utf-8"))
            batch = []
            with data.open("wb") as stream, pq.ParquetWriter(stream, schema, compression="zstd") as writer:
                for record in reconcile(db, args, raw, c04, rejected, excluded, counts, reasons):
                    quality[record["quality_status"]] += 1
                    kinds[record["registry_kind_code"]] += 1
                    warnings.update(record["warning_reasons"])
                    for field, value in record.items():
                        if field.endswith("_status"):
                            statuses[field][value] += 1
                    for field in (*QUANTITIES, *COUNTS, *AREAS):
                        zeros[field] += int(record[field] == 0)
                    batch.append(record)
                    if len(batch) == BATCH_SIZE:
                        writer.write_table(pa.Table.from_pylist(batch, schema=schema))
                        batch.clear()
                if batch:
                    writer.write_table(pa.Table.from_pylist(batch, schema=schema))
            coverage = audit_basic_coverage(db, args.basic, missing)
        with data.open("rb") as stream:
            saved = pq.read_metadata(stream).num_rows
        classified = sum(counts[key] for key in ("accepted", "duplicate", "rejected", "out_of_scope"))
        if saved != counts["accepted"] or classified != counts["input"] or not saved:
            raise ValueError(f"입력·분류·Parquet 건수 대사 실패 또는 정상 결과 없음. {dict(counts)} / {saved:,}")
        if any(file_hash(path) != sources[name]["sha256"] for name, path in inputs.items()):
            raise ValueError("실행 중 입력 파일이 변경되었습니다.")

        validation_scope = {"sources": ["국토교통부 전국 표제부 ZIP", "수도권 수량보강 정제본 C04"],
                            "a30": {"availability": "NOT_ACQUIRED", "comparison": "NOT_PERFORMED"}}
        json_file(stage / "schema.json", schema_document(schema))
        json_file(stage / "validation_report.json", {
            "run_id": run_id, "reference_period": PERIOD, "rows": dict(counts), "parquet_rows": saved,
            "issue_31_expected_input_rows": EXPECTED_ROWS, "issue_31_input_difference": counts["input"] - EXPECTED_ROWS,
            "issue_31_expected_basic_without_title": EXPECTED_MISSING_BASIC,
            "basic_coverage": coverage, "quality_status": dict(quality), "registry_kind_counts": dict(kinds),
            "disposition_reasons": dict(reasons), "warning_reasons": dict(warnings), "zero_counts": dict(zeros),
            "field_status_counts": statuses, "validation_scope": validation_scope,
        })
        files = {path.relative_to(stage).as_posix(): {"bytes": path.stat().st_size, "sha256": file_hash(path)}
                 for path in sorted(stage.rglob("*")) if path.is_file()}
        json_file(stage / "manifest.json", {**identity, "run_id": run_id, "validation_scope": validation_scope,
                                           "processed_at": datetime.now(timezone.utc).isoformat(), "artifacts": files})
        stage.rename(output)
    print(f"서울 표제부 {saved:,}행 저장 / 격리 {counts['rejected']:,}행 / 출력 {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="기존 서울 표제부 정제 CSV")
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW, help="전국 표제부 원본 ZIP")
    parser.add_argument("--c04", type=Path, default=DEFAULT_C04, help="수도권 표제부 수량보강 정제 CSV")
    parser.add_argument("--basic", type=Path, default=DEFAULT_BASIC, help="표제부 미연결 PK를 확인할 서울 기본개요 보강 CSV")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="실행별 결과 디렉터리의 상위 경로")
    try:
        export(parser.parse_args())
    except (OSError, ValueError, KeyError, BadZipFile, csv.Error, sqlite3.Error) as error:
        parser.exit(1, f"서울 표제부 전처리 실패: {error}\n")


if __name__ == "__main__":
    main()
