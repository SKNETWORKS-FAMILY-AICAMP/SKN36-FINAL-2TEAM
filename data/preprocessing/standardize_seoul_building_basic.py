"""서울 기본개요 보강본을 전국 원본에 대사하고 표준 Parquet으로 저장한다."""

import argparse
import csv
import hashlib
import json
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from contextlib import ExitStack, closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from data.integration.enrich_rent import csv_rows
from data.integration.enrich_seoul_building_basic import (
    ADDITIONS, ADMIN, ADMIN_ID, AUDIT, BUILDING, BUILDING_ID, LINK_STATE,
    DEFAULT_OUTPUT as DEFAULT_INPUT, OUTPUT_COLUMNS as INPUT_COLUMNS,
)
from data.preprocessing.preprocess_seoul_building_basic import (
    BASIC, DEFAULT_RAW, LEGAL_KEY, ORIGINAL_ROW, PARCEL_KEY, RAW_COLUMNS,
    ROAD_FIELDS, SNAPSHOT, STORAGE, road_key,
)
from data.preprocessing.subset_building_data import KIND, LOT, PARENT, PK, parse_row, zip_rows


DATASET = "molit_seoul_building_basic"
VERSION = "1.2"
PERIOD = f"{SNAPSHOT[:4]}-{SNAPSHOT[4:]}"
MEMBER = f"mart_djy_{BASIC.member_no:02d}.txt"
DEFAULT_OUTPUT = STORAGE / "interim" / "housing"
KINDS = {"1": "SUMMARY_REGISTER", "2": "GENERAL_BUILDING", "3": "COLLECTIVE_BUILDING"}
COMPARED = (*BASIC.kept, *RAW_COLUMNS)
DISTRICT, LEGAL_SUFFIX, LOT_TYPE, LOT_MAIN, LOT_SUB = LOT
ROAD_KEY = "도로명주소_키"
TEXT_FIELDS = {
    "parent_registry_pk": PARENT,
    "registry_division_code": "대장_구분_코드",
    "land_address": "대지_위치",
    "road_address": "도로명_대지_위치",
    "building_name": "건물_명",
    "legal_dong_suffix": LEGAL_SUFFIX,
    "lot_type_code": LOT_TYPE,
    "lot_main_no": LOT_MAIN,
    "lot_sub_no": LOT_SUB,
    "special_lot_name": "특수지_명",
    "block": "블록",
    "lot": "로트",
    "road_code": ROAD_FIELDS[0],
    "road_level_code": ROAD_FIELDS[1],
    "road_main_no": ROAD_FIELDS[2],
    "road_sub_no": ROAD_FIELDS[3],
}
KEY_FIELDS = {"legal_dong_code": LEGAL_KEY, "parcel_key": PARCEL_KEY, "road_address_key": ROAD_KEY}
ENRICHED_FIELDS = {
    "enriched_parent_registry_pk": PARENT,
    "enriched_building_name": "건물_명",
    "enriched_road_address": "도로명_대지_위치",
    "enriched_road_address_key": ROAD_KEY,
    "enriched_legal_dong_code": LEGAL_KEY,
    "enriched_parcel_key": PARCEL_KEY,
}
BATCH_SIZE = 8192
EXPECTED_INPUT_ROWS = 603_151


def cleaned(value):
    return unicodedata.normalize("NFC", value.strip()) or None


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def index_registry(db, source):
    db.execute("""CREATE TABLE registry (
        pk TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, conflict INTEGER DEFAULT 0,
        accepted_row INTEGER
    )""")
    previous_line = 0

    def entries():
        nonlocal previous_line
        fields = [field for field in INPUT_COLUMNS if field != ORIGINAL_ROW]
        for number, row in csv_rows(source, INPUT_COLUMNS, exact=True):
            locator = row[ORIGINAL_ROW].strip()
            if re.fullmatch(r"[1-9][0-9]{0,17}", locator):
                line = int(locator)
                if line < previous_line:
                    raise ValueError(f"보강 CSV {number:,}번째 레코드의 원본_행 순서가 바뀌었습니다.")
                previous_line = line
            if number % 100_000 == 0:
                print(f"보강본 PK 색인 {number:,}행", flush=True)
            if pk := cleaned(row[PK]):
                yield pk, digest([row[field] for field in fields])

    with db:
        db.executemany("""INSERT INTO registry(pk, fingerprint) VALUES (?, ?)
            ON CONFLICT(pk) DO UPDATE SET conflict = registry.conflict OR
            (registry.fingerprint <> excluded.fingerprint)""", entries())


def audited_status(evidence, default="UNVERIFIED"):
    return {"보완불가": "NOT_PROVIDED", "진위불명": "UNVERIFIED"}.get(evidence.get("판정"), default)


def existing_link(row, audit, field):
    value = cleaned(row[field])
    evidence = audit.get(field, {})
    if value is None:
        if evidence.get("기본개요_시군구코드") and evidence.get("후보_시군구코드"):
            return None, "CONFLICT"
        return None, audited_status(evidence)
    pattern = ADMIN_ID if field == ADMIN else BUILDING_ID
    if not pattern.fullmatch(value):
        return None, "INVALID_VALUE"
    if field == ADMIN and value[:5] != row[DISTRICT].strip():
        return None, "CONFLICT"
    if evidence.get("판정") != "보완":
        return None, "UNVERIFIED"
    if evidence.get("기준월") != SNAPSHOT:
        return None, "TIME_MISMATCH" if evidence.get("기준월") else "UNVERIFIED"
    if evidence.get(field) != value:
        return None, "CONFLICT" if evidence.get(field) else "UNVERIFIED"
    if field == ADMIN and not evidence.get("행정동_기준표"):
        return None, "UNVERIFIED"
    if not (evidence.get("건물_파일") or evidence.get("파일")):
        return None, "UNVERIFIED"
    return value, "VALID"


def put(record, field, value, status=None):
    record[field] = value
    record[f"{field}_status"] = status or ("VALID" if value is not None else "NOT_PROVIDED")


def parcel_key(legal, row):
    lot_type, main, sub = (row[field].strip() for field in (LOT_TYPE, LOT_MAIN, LOT_SUB))
    if (
        legal and lot_type in {"0", "1"} and re.fullmatch(r"[0-9]{1,4}", main)
        and int(main) and re.fullmatch(r"[0-9]{1,4}", sub)
    ):
        return legal + lot_type + main.zfill(4) + sub.zfill(4)
    return None


def standardize(row, raw, locator, raw_name, prior_name):
    number, input_row = locator
    pk, kind, district = (cleaned(raw[field]) for field in (PK, KIND, DISTRICT))
    record = {
        "registry_pk": pk, "registry_kind_code": kind, "registry_kind": KINDS[kind],
        "sido_code": "11", "sigungu_code": district, "region_status": "IN_SCOPE",
        "region_code_system": "KR_LEGAL_DONG", "region_code_version": None,
        "region_code_version_status": "UNVERIFIED",
        "region_code_raw": raw[LEGAL_SUFFIX] or None,
        "reference_period": PERIOD, "date_precision": "MONTH",
        "source_dataset_id": DATASET, "source_archive_name": raw_name, "source_file_name": MEMBER,
        "source_record_id": raw[PK], "source_row_number": number,
        "source_locator": f"{MEMBER}:line={number}", "source_version": PERIOD,
        "preprocessing_version": VERSION, "record_id": digest([DATASET, PERIOD, pk]),
        "enriched_source_file_name": prior_name, "enriched_source_row_number": input_row,
        "previous_link_status_raw": cleaned(row[LINK_STATE]),
        "building_mgmt_no_raw": row[BUILDING] or None, "admin_dong_id_raw": row[ADMIN] or None,
        "enrichment_audit_raw": row[AUDIT] or None,
        "original_fields_json": encode(raw),
        "previous_key_checks_json": encode({field: row[field] for field in (
            LEGAL_KEY, PARCEL_KEY, ROAD_KEY, "법정동키_상태", "지번키_상태", "도로명주소키_상태",
        )}),
    }
    audit = {}
    audit_status = "NOT_PROVIDED"
    if row[AUDIT].strip():
        try:
            parsed = json.loads(row[AUDIT])
            if not isinstance(parsed, dict) or any(not isinstance(evidence, dict) for evidence in parsed.values()):
                raise ValueError("보강 판정 객체 형식 오류")
            audit = parsed
            audit_status = "VALID"
        except ValueError:
            audit_status = "PARSE_FAILED"
    put(record, "enrichment_audit_json", encode(audit) if audit_status == "VALID" else None, audit_status)

    for field, source in TEXT_FIELDS.items():
        value = cleaned(raw[source])
        if field in {"land_address", "road_address", "building_name"} and value == "-":
            value = None
        if field == "parent_registry_pk" and value == pk:
            put(record, field, None, "CONFLICT")
        else:
            put(record, field, value)
    address = record["road_address"] or record["land_address"]
    put(record, "address", address)
    record["address_type"] = "ROAD_NAME" if record["road_address"] else "LAND_LOT" if address else None

    legal_candidate = district + (cleaned(raw[LEGAL_SUFFIX]) or "")
    legal = legal_candidate if re.fullmatch(r"[0-9]{10}", legal_candidate) and legal_candidate[5:] != "00000" else None
    expected_keys = (legal, parcel_key(legal, raw), road_key(raw)[0])
    for (field, source), expected in zip(KEY_FIELDS.items(), expected_keys, strict=True):
        value = cleaned(row[source])
        status = ("VALID" if value == expected else "CONFLICT") if value else "UNVERIFIED"
        put(record, field, value if status == "VALID" else None, status)

    for field, source in ENRICHED_FIELDS.items():
        value = cleaned(row[ADDITIONS[source]])
        evidence = audit.get(source, {})
        status = audited_status(evidence)
        if value and evidence.get("판정") == "보완":
            status = "VALID"
        put(record, field, value if status == "VALID" else None, status)
    record["previous_enriched_fields_json"] = encode({key: row[key] for key in ADDITIONS.values()})

    for field, source in (("building_mgmt_no", BUILDING), ("admin_dong_id", ADMIN)):
        put(record, field, *existing_link(row, audit, source))
    evidence = audit.get(ADMIN, {})
    record["admin_dong_code_system"] = "KR_MOIS_ADMIN_DONG" if record["admin_dong_id"] else None
    record["admin_dong_code_version"] = PERIOD if record["admin_dong_id"] else None
    record["admin_dong_reference_file"] = cleaned(str(evidence.get("행정동_기준표") or ""))

    value = cleaned(raw["생성_일자"])
    try:
        if value and not re.fullmatch(r"[0-9]{8}", value):
            raise ValueError("원본 생성일 형식 오류")
        put(record, "created_date", datetime.strptime(value, "%Y%m%d").date() if value else None)
    except ValueError:
        put(record, "created_date", None, "INVALID_VALUE")
    value = cleaned(raw["외필지_수"])
    if value and not re.fullmatch(r"[0-9]{1,18}", value):
        put(record, "associated_lot_count", None, "INVALID_VALUE")
    else:
        put(record, "associated_lot_count", int(value) if value is not None else None)

    relevant = ("address", "legal_dong_code", "building_mgmt_no", "admin_dong_id", "created_date")
    severe = {"CONFLICT", "INVALID_VALUE", "PARSE_FAILED", "TIME_MISMATCH"}
    record["quality_status"] = "WARNING" if (
        any(record[f"{field}_status"] != "VALID" for field in relevant)
        or any(status in severe for key, status in record.items() if key.endswith("_status"))
    ) else "PASS"
    return record


def arrow_schema(pa):
    required = """registry_pk registry_kind_code registry_kind sido_code sigungu_code region_status
        reference_period date_precision source_dataset_id source_archive_name source_file_name
        source_record_id source_row_number source_locator source_version preprocessing_version
        record_id enriched_source_file_name enriched_source_row_number quality_status""".split()
    strings = """region_code_system region_code_version region_code_version_status region_code_raw
        previous_link_status_raw building_mgmt_no_raw admin_dong_id_raw enrichment_audit_raw original_fields_json
        previous_key_checks_json previous_enriched_fields_json address_type admin_dong_code_system
        admin_dong_code_version admin_dong_reference_file""".split()
    integer = {"source_row_number", "enriched_source_row_number"}
    field_types = [pa.field(name, pa.int64() if name in integer else pa.string(), nullable=False) for name in required]
    field_types.extend(pa.field(name, pa.string()) for name in strings)
    optional = (*TEXT_FIELDS, *KEY_FIELDS, *ENRICHED_FIELDS, "enrichment_audit_json", "address",
                "building_mgmt_no", "admin_dong_id", "created_date", "associated_lot_count")
    typed = {"created_date": pa.date32(), "associated_lot_count": pa.int64()}
    for name in optional:
        field_types.extend((pa.field(name, typed.get(name, pa.string())),
                            pa.field(f"{name}_status", pa.string(), nullable=False)))
    return pa.schema(field_types)


def reconcile(db, args, national, rejected, excluded, counts, reasons):
    raw_number, raw_line = 0, None
    for input_row, row in csv_rows(args.input, INPUT_COLUMNS, exact=True):
        counts["input"] += 1
        if input_row % 100_000 == 0:
            print(f"전국 원본 대사 {input_row:,}행", flush=True)
        locator = row[ORIGINAL_ROW].strip()
        number = int(locator) if re.fullmatch(r"[1-9][0-9]{0,17}", locator) else None
        pk, district, kind = (cleaned(row[field]) for field in (PK, DISTRICT, KIND))
        trace = {
            "enriched_source_row_number": input_row,
            "enriched_source_file_name": args.input.name,
            "source_archive_name": args.raw.name,
            "source_file_name": MEMBER,
            "source_row_number": number,
            "source_record_id": pk,
        }
        detail = {}
        disposition, reason = "rejected", ""
        if row["기준월"].strip() != SNAPSHOT or cleaned(row["원본_파일"]) != cleaned(args.raw.name):
            reason = "SOURCE_VERSION_OR_ARCHIVE_MISMATCH"
        elif number is None or pk is None:
            reason = "MISSING_OR_INVALID_SOURCE_LOCATOR_OR_PK"
        else:
            while raw_number < number and (item := next(national, None)) is not None:
                raw_number, raw_line = item
            raw, error = parse_row(raw_line, BASIC) if raw_number == number else (None, "원본 행 없음")
            if raw is None:
                reason, detail = "SOURCE_ROW_UNREADABLE", {"source_error": error}
            else:
                differences = [field for field in COMPARED if raw[field] != row[field]]
                if differences:
                    reason, detail = "SOURCE_ROW_MISMATCH", {"columns": differences}
                elif district is None or not re.fullmatch(r"[0-9]{5}", district):
                    reason = "UNVERIFIED_DISTRICT"
                elif not district.startswith("11"):
                    disposition, reason = "out_of_scope", "OUTSIDE_SEOUL"
                else:
                    counts["source_verified_seoul"] += 1
                    conflict, accepted_row = db.execute(
                        "SELECT conflict, accepted_row FROM registry WHERE pk = ?", (pk,)
                    ).fetchone()
                    if conflict:
                        reason = "CONFLICTING_REGISTRY_PK"
                    elif kind not in KINDS:
                        reason = "UNSUPPORTED_REGISTRY_KIND"
                    elif accepted_row is not None:
                        disposition, reason = "duplicate", "IDENTICAL_REGISTRY_PK"
                        detail = {"kept_enriched_source_row_number": accepted_row}
                    else:
                        db.execute("UPDATE registry SET accepted_row = ? WHERE pk = ?", (input_row, pk))
                        counts["accepted"] += 1
                        yield standardize(row, raw, (number, input_row), args.raw.name, args.input.name)
                        continue

        counts[disposition] += 1
        reasons[reason] += 1
        stream = rejected if disposition == "rejected" else excluded
        stream.write(encode({**trace, "quality_status": "FAIL" if disposition == "rejected" else None,
                             "disposition": disposition, "reason": reason, **detail}) + "\n")


def output_schema(schema):
    field_sources = {
        **TEXT_FIELDS, **KEY_FIELDS, **{field: ADDITIONS[source] for field, source in ENRICHED_FIELDS.items()},
        "registry_pk": PK, "source_record_id": PK, "registry_kind": KIND, "registry_kind_code": KIND,
        "sigungu_code": DISTRICT, "sido_code": DISTRICT, "region_code_raw": LEGAL_SUFFIX,
        "created_date": "생성_일자", "associated_lot_count": "외필지_수", "building_mgmt_no": BUILDING,
        "admin_dong_id": ADMIN, "source_row_number": ORIGINAL_ROW, "enrichment_audit_json": AUDIT,
        "address": "도로명_대지_위치 / 대지_위치", "original_fields_json": MEMBER,
    }
    return {
        "dataset_id": DATASET, "preprocessing_version": VERSION,
        "primary_key": ["record_id"], "logical_key": ["source_dataset_id", "source_version", "registry_pk"],
        "fields": [{"name": field.name, "type": str(field.type), "nullable": field.nullable,
                    "source_column": field_sources.get(field.name.removesuffix("_status"))} for field in schema],
        "rules": {
            "registry_kind": KINDS, "registry_pk": "대장 유형·판본 내 고유. 같은 필지의 다른 PK는 유지",
            "address": "원천 도로명주소 우선. 없으면 원천 지번주소. 주소 유형 분리",
            "region_code_raw": "원천 법정동 5자리 부분. 시군구 부분과 분리 보존",
            "region_code_version": "행별 법정동 코드표 판본이 확인되지 않으면 NULL",
            "admin_dong_id": "기존 보완 판정·시군구·기준월·공식 코드표 근거가 모두 일치한 10자리 문자열",
            "building_mgmt_no": "기존 보완 판정과 서울 내비 건물 근거가 일치한 25자리 문자열",
            "created_date": "원천 생성일 YYYYMMDD를 날짜로 파싱",
            "associated_lot_count": "0을 포함한 원천 비음수 정수, 단위 필지",
            "source_row_number": "ZIP 내부 TXT의 1부터 시작하는 물리 행",
            "enriched_source_row_number": "보강 CSV의 헤더를 제외한 1부터 시작하는 논리 레코드 번호",
        },
    }


def export(args):
    import platform

    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as error:
        raise ValueError("Parquet 저장에 pyarrow가 필요합니다.") from error

    print("입력 지문 계산 및 원본 ZIP 확인", flush=True)
    sources = {
        "enriched_csv": {"name": args.input.name, "sha256": file_hash(args.input)},
        "national_registry_zip": {"name": args.raw.name, "sha256": file_hash(args.raw), "member": MEMBER,
                                  "provider": "국토교통부", "reference_period": PERIOD},
    }
    runtime = {"python": platform.python_version(), "pyarrow": pa.__version__}
    identity = {"dataset_id": DATASET, "preprocessing_version": VERSION, "inputs": sources,
                "runtime": runtime, "script_sha256": file_hash(Path(__file__))}
    run_id = f"{DATASET}_{SNAPSHOT}_{digest(identity)[:16]}"
    output = args.output / run_id
    if output.exists():
        raise ValueError(f"같은 입력과 설정의 결과가 이미 있습니다. {output}")
    args.output.mkdir(parents=True, exist_ok=True)
    counts = Counter(dict.fromkeys(("input", "accepted", "rejected", "duplicate", "out_of_scope", "source_verified_seoul"), 0))
    quality, kinds, reasons = Counter(), Counter(), Counter()
    statuses = defaultdict(Counter)
    schema = arrow_schema(pa)

    with TemporaryDirectory(prefix=".basic-", dir=args.output) as work:
        stage = Path(work) / "result"
        rejection_dir = stage / "rejected"
        rejection_dir.mkdir(parents=True)
        data = stage / f"{DATASET}_cleaned.parquet"
        with ExitStack() as stack:
            db = stack.enter_context(closing(sqlite3.connect(Path(work) / "index.sqlite")))
            index_registry(db, args.input)
            national = stack.enter_context(closing(zip_rows(args.raw, BASIC)))
            rejected = stack.enter_context((rejection_dir / "rejected_records.jsonl").open("w", encoding="utf-8", newline="\n"))
            excluded = stack.enter_context((stage / "excluded_records.jsonl").open("w", encoding="utf-8", newline="\n"))
            stream = stack.enter_context(data.open("wb"))
            writer = stack.enter_context(pq.ParquetWriter(stream, schema, compression="zstd"))
            batch = []
            for record in reconcile(db, args, national, rejected, excluded, counts, reasons):
                quality[record["quality_status"]] += 1
                kinds[record["registry_kind"]] += 1
                for field, value in record.items():
                    if field.endswith("_status"):
                        statuses[field][value] += 1
                batch.append(record)
                if len(batch) == BATCH_SIZE:
                    writer.write_table(pa.Table.from_pylist(batch, schema=schema))
                    batch.clear()
            if batch:
                writer.write_table(pa.Table.from_pylist(batch, schema=schema))

        reconciled = sum(counts[key] for key in ("accepted", "rejected", "duplicate", "out_of_scope"))
        with data.open("rb") as stream:
            saved = pq.read_metadata(stream).num_rows
        if counts["input"] != reconciled or saved != counts["accepted"] or not saved:
            raise ValueError(f"입력·분류·저장 건수 대사 실패 또는 정제 결과 없음. {dict(counts)}, 저장 {saved:,}행")
        if file_hash(args.input) != sources["enriched_csv"]["sha256"] or file_hash(args.raw) != sources["national_registry_zip"]["sha256"]:
            raise ValueError("실행 중 입력 파일이 변경되었습니다.")

        write_json(stage / "schema.json", output_schema(schema))
        write_json(stage / "validation_report.json", {
            "run_id": run_id, "reference_period": PERIOD, "rows": dict(counts), "parquet_rows": saved,
            "issue_30_expected_input_rows": EXPECTED_INPUT_ROWS,
            "issue_30_input_row_difference": counts["input"] - EXPECTED_INPUT_ROWS,
            "input_row_count_matches": True, "quality_status": dict(quality), "registry_kind": dict(kinds),
            "disposition_reasons": dict(reasons), "field_status_counts": statuses,
            "scope": "서울 보강본에 포함된 레코드를 전국 원본과 대사",
            "national_seoul_coverage": None,
        })
        artifacts = {file.relative_to(stage).as_posix(): {"bytes": file.stat().st_size, "sha256": file_hash(file)}
                     for file in sorted(stage.rglob("*")) if file.is_file()}
        write_json(stage / "manifest.json", {**identity, "run_id": run_id,
                   "processed_at": datetime.now(timezone.utc).isoformat(), "artifacts": artifacts})
        stage.rename(output)
    print(f"서울 건축물대장 기본개요 {saved:,}행 저장 {output}", flush=True)
    print(f"격리 {counts['rejected']:,}행, 중복 {counts['duplicate']:,}행, 서울 외 {counts['out_of_scope']:,}행")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="서울 기본개요 보강 CSV")
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW, help="전국 기본개요 원본 ZIP")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="실행별 결과 경로의 상위 폴더")
    try:
        export(parser.parse_args())
    except (ValueError, OSError, KeyError, csv.Error, sqlite3.Error, BadZipFile) as error:
        parser.exit(1, f"전처리 실패: {error}\n")


if __name__ == "__main__":
    main()
