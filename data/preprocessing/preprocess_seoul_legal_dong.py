"""이슈 #29 및 전처리 v1.2 기준 서울 법정동코드 Parquet 생성."""

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory


STORAGE = Path(__file__).resolve().parents[1] / "storage"
DEFAULT_INPUT = STORAGE / "interim" / "국토교통부_수도권_법정동_20260630.csv"
DEFAULT_RAW = STORAGE / "raw" / "국토교통부_전국 법정동_20260630.csv"
DEFAULT_OUTPUT = STORAGE / "interim" / "region"
REFERENCE_DATE = date(2026, 6, 30)
DATASET = "molit_seoul_legal_dong"
VERSION = "1.2.0"
CODE_SYSTEM = "MOLIT_LEGAL_DONG"
CODE = re.compile(r"[0-9]{10}")
METRO_PREFIXES = {"11", "28", "41"}
BASE_COLUMNS = ("법정동코드", "시도명", "시군구명", "읍면동명", "리명")
RAW_COLUMNS = (*BASE_COLUMNS, "순번", "생성일자")
NAME_COLUMNS = ("sido_name", "sigungu_name", "eup_myeon_dong_name", "ri_name")


def sha256_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(json_text(value).encode("utf-8")).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def clean(value):
    return unicodedata.normalize("NFC", value).strip()


def load_csv(path, headers):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = tuple(next(reader, ()))
        if header not in headers:
            raise ValueError(f"{path.name}의 법정동 CSV 헤더가 명세와 일치하지 않습니다.")
        records = []
        for number, values in enumerate(reader, 1):
            if len(values) != len(header):
                raise ValueError(f"{path.name} 논리 행 {number:,}의 열 수가 일치하지 않습니다.")
            records.append((number, dict(zip(header, values, strict=True))))
    if not records:
        raise ValueError(f"{path.name}에 데이터 행이 없습니다.")
    return header, records


def index_raw(records):
    by_code = defaultdict(list)
    for number, row in records:
        code = clean(row["법정동코드"])
        if not CODE.fullmatch(code):
            raise ValueError(f"전국 원본 논리 행 {number:,}의 법정동코드 형식 오류")
        if code[:2] in METRO_PREFIXES:
            by_code[code].append((number, row))
    return by_code


def event(row_number, disposition, reason, code=None, **context):
    return {"input_row_number": row_number, "input_locator": f"csv:record={row_number}",
            "disposition": disposition, "reason": reason, "legal_dong_code": code, **context}


def row_signature(row, fields):
    return tuple(clean(row[key]) for key in fields)


def parse_level(code, names):
    sido, sigungu, locality, village = names
    level = (
        "SIDO" if code[2:] == "00000000" else
        "SIGUNGU" if code[5:] == "00000" else
        "EUP_MYEON_DONG" if code[8:] == "00" else "RI"
    )
    required_names = {"SIDO": 1, "SIGUNGU": 2, "EUP_MYEON_DONG": 3, "RI": 4}[level]
    if sido != "서울특별시" or tuple(bool(name) for name in (sido, sigungu, locality, village)) != tuple(
        position < required_names for position in range(4)
    ):
        raise ValueError("법정동코드와 지역명 계층이 일치하지 않음")
    return level


def standardized(code, metro_row, raw_row, reference_date):
    names = tuple(clean(metro_row[column]) or None for column in BASE_COLUMNS[1:])
    level = parse_level(code, names)
    sequence_raw, created_raw = raw_row["순번"], raw_row["생성일자"]
    sequence = clean(sequence_raw)
    if not re.fullmatch(r"[0-9]{1,19}", sequence) or int(sequence) > 2**63 - 1:
        raise ValueError("순번이 0 이상 Int64 정수가 아님")
    created = clean(created_raw)
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", created):
        raise ValueError("생성일자가 YYYY-MM-DD 형식이 아님")
    try:
        created_date = date.fromisoformat(created)
    except ValueError as error:
        raise ValueError("생성일자가 달력상 유효하지 않음") from error
    if created_date > reference_date:
        raise ValueError("생성일자가 원천 기준일 이후임")
    return {
        **dict(zip(NAME_COLUMNS, names, strict=True)),
        **{f"{field}_status": "VALID" if value is not None else "NOT_APPLICABLE"
           for field, value in zip(NAME_COLUMNS, names, strict=True)},
        "legal_dong_code": code, "region_code_raw": raw_row["법정동코드"], "region_level": level,
        "sido_code": code[:2], "sigungu_code": None if level == "SIDO" else code[:5],
        "region_code_system": CODE_SYSTEM, "region_code_version": reference_date.isoformat(), "region_status": "IN_SCOPE",
        "sequence_number": int(sequence), "sequence_number_raw": sequence_raw,
        "created_date": created_date, "created_date_raw": created_raw, "reference_date": reference_date,
    }


def reconcile(metro_records, raw_index, metro_header, reference_date, provenance):
    by_code = defaultdict(list)
    results, events = [], []
    for number, row in metro_records:
        code = clean(row["법정동코드"])
        if not CODE.fullmatch(code):
            events.append(event(number, "REJECTED", "10자리 법정동코드 형식 오류", code))
            continue
        by_code[code].append((number, row))

    imported_metro_codes = {code for code in by_code if code[:2] in METRO_PREFIXES}
    missing, extra = raw_index.keys() - imported_metro_codes, imported_metro_codes - raw_index.keys()
    if missing or extra:
        raise ValueError(f"전국 원본과 수도권 추출본의 코드 집합 불일치: 누락 {len(missing):,}건, 추가 {len(extra):,}건")

    for code, group in by_code.items():
        original = raw_index.get(code, ())
        metro_signatures = {row_signature(row, metro_header) for _, row in group}
        original_signatures = {row_signature(row, RAW_COLUMNS) for _, row in original}
        if not code.startswith("11"):
            if code[:2] in METRO_PREFIXES and (
                len(metro_signatures) != 1 or len(original_signatures) != 1
                or row_signature(original[0][1], metro_header) not in metro_signatures
            ):
                raise ValueError(f"수도권 대조 실패: 서울 외 코드 {code}의 명칭 또는 원본 레코드 충돌")
            events.extend(event(number, "OUT_OF_SCOPE", "서울 코드 범위 밖", code) for number, _ in group)
            continue
        raw_rows = [number for number, _ in original]
        if len(metro_signatures) != 1 or len(original_signatures) != 1:
            events.extend(event(number, "REJECTED", "동일 코드·판본의 원천 값 충돌", code, source_row_numbers=raw_rows)
                          for number, _ in group)
            continue
        raw_number, raw_row = original[0]
        if row_signature(raw_row, metro_header) not in metro_signatures:
            events.extend(event(number, "REJECTED", "기존 추출본과 전국 원본의 공유 컬럼 값 불일치", code,
                                source_row_numbers=raw_rows) for number, _ in group)
            continue
        kept_number, input_row = group[0]
        try:
            row = standardized(code, input_row, raw_row, reference_date)
        except ValueError as error:
            events.extend(event(number, "REJECTED", str(error), code, source_row_numbers=raw_rows)
                          for number, _ in group)
            continue
        row.update(
            **provenance, record_id=digest([CODE_SYSTEM, code, reference_date.isoformat()]),
            source_dataset_id=DATASET, source_record_id=code, source_row_number=raw_number,
            source_record_id_status="VALID", source_locator=f"csv:record={raw_number}",
            input_row_number=kept_number, input_locator=f"csv:record={kept_number}",
            preprocessing_version=VERSION, quality_status="PASS",
        )
        results.append(row)
        events.extend(event(number, "DUPLICATE", "동일 코드·판본·내용의 반복 행", code, kept_input_row_number=kept_number,
                            source_row_numbers=raw_rows) for number, _ in group[1:])

    return sorted(results, key=lambda row: row["input_row_number"]), sorted(events, key=lambda item: item["input_row_number"])


def arrow_schema(pa):
    strings = (
        "record_id", "source_dataset_id", "source_file_name", "source_record_id", "source_record_id_status",
        "source_locator", "source_version", "preprocessing_version", "input_file_name", "input_locator", "input_version",
        "legal_dong_code", "region_code_raw", "region_code_system", "region_code_version", "region_status",
        "region_level", "sido_code", "sigungu_code", *NAME_COLUMNS, *(f"{field}_status" for field in NAME_COLUMNS),
        "sequence_number_raw", "created_date_raw", "quality_status",
    )
    nullable = {"sigungu_code", "sigungu_name", "eup_myeon_dong_name", "ri_name"}
    return pa.schema([
        *(pa.field(name, pa.string(), nullable=name in nullable) for name in strings),
        *(pa.field(name, pa.int64(), nullable=False) for name in ("source_row_number", "input_row_number", "sequence_number")),
        pa.field("created_date", pa.date32(), nullable=False), pa.field("reference_date", pa.date32(), nullable=False),
    ])


def schema_report(schema):
    rules = {
        "legal_dong_code": ("법정동코드", "10자리 ASCII 문자열, 선행 0 보존"),
        "region_code_raw": ("전국 원본.법정동코드", "원천 표현 보존"),
        "region_level": ("법정동코드·지역명", "SIDO, SIGUNGU, EUP_MYEON_DONG, RI"),
        "sido_code": ("법정동코드", "앞 2자리, 정상 서울 값 11"),
        "sigungu_code": ("법정동코드", "앞 5자리, 시도 수준은 NULL"),
        **{name: (column, "NFC·앞뒤 공백 정리, 미적용 계층 값은 NULL")
           for name, column in zip(NAME_COLUMNS, BASE_COLUMNS[1:], strict=True)},
        "sequence_number": ("전국 원본.순번", "0 이상 Int64, 0 보존"),
        "sequence_number_raw": ("전국 원본.순번", "원천 표현 보존"),
        "created_date": ("전국 원본.생성일자", "유효한 YYYY-MM-DD, 기준일 이내"),
        "created_date_raw": ("전국 원본.생성일자", "원천 표현 보존"),
        "reference_date": ("실행 설정", "기준일. 생성일자와 구분"),
        "record_id": ("코드 체계·법정동코드·판본", "조합의 SHA-256"),
        "source_record_id": ("전국 원본.법정동코드", "원천 코드 ID"),
        "source_dataset_id": ("실행 설정", "원천 데이터셋 식별자"),
        "source_file_name": ("전국 원본", "원천 CSV 파일명"),
        "source_version": ("전국 원본", "원천 CSV의 SHA-256"),
        "source_row_number": ("전국 원본", "헤더 제외 1부터 시작하는 CSV 논리 행 번호"),
        "source_locator": ("전국 원본", "CSV 논리 행 위치"),
        "input_file_name": ("수도권 추출본", "재사용 입력 CSV 파일명"),
        "input_version": ("수도권 추출본", "재사용 입력 CSV의 SHA-256"),
        "input_row_number": ("수도권 추출본", "헤더 제외 1부터 시작하는 CSV 논리 행 번호"),
        "input_locator": ("수도권 추출본", "CSV 논리 행 위치"),
        "region_code_system": ("실행 설정", "국토교통부 법정동코드 체계"),
        "region_code_version": ("reference_date", "원천 코드 판본을 나타내는 ISO 날짜"),
        "region_status": ("법정동코드", "확정된 서울 범위는 IN_SCOPE"),
        "quality_status": ("검증 결과", "유효한 정상 행은 PASS, 격리 행은 별도 기록"),
        **{f"{name}_status": (name, "해당 계층에 값이 존재하면 VALID, 계층상 미적용이면 NOT_APPLICABLE")
           for name in NAME_COLUMNS},
    }
    return {"dataset": DATASET, "null_representation": "Parquet NULL", "logical_key": [
        "region_code_system", "legal_dong_code", "region_code_version",
    ], "columns": [
        {"name": field.name, "type": str(field.type), "nullable": field.nullable,
         "source": rules.get(field.name, (None, None))[0], "rule": rules.get(field.name, (None, None))[1]}
        for field in schema
    ]}


def report_results(rows, events, metro_records, raw_records, raw_index, metro_header):
    counts = Counter(item["disposition"] for item in events)
    expected = {code for code in raw_index if code.startswith("11")}
    actual = {row["legal_dong_code"] for row in rows}
    if not rows or len(rows) != len(actual) or len(rows) != len({row["record_id"] for row in rows}):
        raise ValueError("정상 서울 행이 없거나 정상 결과의 법정동코드·record_id 중복 발견")
    if len(rows) + sum(counts.values()) != len(metro_records):
        raise ValueError("수도권 추출본과 정상·중복·격리·범위 외 건수 대사 실패")
    if not counts["REJECTED"] and actual != expected:
        raise ValueError("정상 결과 코드 집합과 전국 원본의 서울 범위 불일치")
    return {
        "input": len(metro_records), "national_source_rows": len(raw_records),
        "national_source_seoul_codes": len(expected), "accepted": len(rows), "duplicate_excluded": counts["DUPLICATE"],
        "rejected": counts["REJECTED"], "out_of_scope": counts["OUT_OF_SCOPE"], "reconciliation_difference": 0,
        "accepted_duplicate_codes": 0, "seoul_code_set_matches_raw": actual == expected,
        "seoul_codes_missing_from_accepted": sorted(expected - actual),
        "identical_national_reference_duplicates": [
            {"legal_dong_code": code, "kept_source_row_number": group[0][0],
             "duplicate_source_row_numbers": [number for number, _ in group[1:]]}
            for code, group in raw_index.items() if code in actual and len(group) > 1
        ],
        "restored_source_columns": {field: len(rows) if field not in metro_header else 0 for field in RAW_COLUMNS[-2:]},
        "region_level_counts": dict(Counter(row["region_level"] for row in rows)),
        "reason_counts": dict(Counter(item["reason"] for item in events)),
        "quality_status": "WARNING" if counts["REJECTED"] else "PASS",
    }


def run(metro, raw, output, reference_date, pa, pq):
    if metro.resolve() == raw.resolve() or metro.samefile(raw):
        raise ValueError("수도권 추출본과 전국 원본은 서로 다른 파일이어야 합니다.")
    for path in (metro, raw):
        stamp = re.search(r"_([0-9]{8})$", path.stem)
        if stamp and stamp[1] != reference_date.strftime("%Y%m%d"):
            raise ValueError(f"{path.name} 파일명 기준일이 --reference-date와 다릅니다.")
    provenance = {
        "source_file_name": raw.name, "source_version": sha256_file(raw),
        "input_file_name": metro.name, "input_version": sha256_file(metro),
    }
    metadata = {**provenance, "dataset": DATASET, "reference_date": reference_date.isoformat(),
                "rule_document": "escape_home_preprocessing_final_v1.2.md", "preprocessing_version": VERSION,
                "source_provider": "국토교통부", "implementation_sha256": sha256_file(Path(__file__)),
                "runtime": {"python": sys.version.split()[0], "pyarrow": pa.__version__}}
    run_id = digest(metadata)
    destination = output / run_id
    if destination.exists():
        raise FileExistsError(f"같은 실행의 결과 경로가 이미 있습니다: {destination}")

    metro_header, metro_records = load_csv(metro, (BASE_COLUMNS, RAW_COLUMNS))
    _, raw_records = load_csv(raw, (RAW_COLUMNS,))
    raw_index = index_raw(raw_records)
    rows, events = reconcile(metro_records, raw_index, metro_header, reference_date, provenance)
    report = report_results(rows, events, metro_records, raw_records, raw_index, metro_header)
    schema = arrow_schema(pa)
    table = pa.Table.from_pylist(rows, schema=schema)
    table.validate(full=True)
    if any(table[field.name].null_count for field in schema if not field.nullable):
        raise ValueError("정상 결과의 필수값에 NULL이 있습니다.")

    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".seoul-legal-", dir=output) as work:
        stage = Path(work) / "result"
        (stage / "rejected").mkdir(parents=True)
        parquet = stage / f"{DATASET}_cleaned.parquet"
        with parquet.open("wb") as stream:
            pq.write_table(table, stream, compression="zstd")
        with parquet.open("rb") as stream, pq.ParquetFile(stream) as saved:
            if saved.metadata.num_rows != len(rows) or saved.schema_arrow != schema:
                raise ValueError("저장한 Parquet의 행 수 또는 스키마가 일치하지 않습니다.")
        for filename, rejected in (("rejected/rejected_records.jsonl", True), ("excluded_records.jsonl", False)):
            with (stage / filename).open("w", encoding="utf-8", newline="\n") as stream:
                for item in events:
                    if (item["disposition"] == "REJECTED") == rejected:
                        stream.write(json_text({**provenance, **item}) + "\n")
        write_json(stage / "schema.json", schema_report(schema))
        write_json(stage / "validation_report.json", {**report, "run_id": run_id})
        write_json(stage / "manifest.json", {**metadata, "run_id": run_id, "records": len(rows),
                                              "processed_at": datetime.now(timezone.utc).isoformat()})
        if sha256_file(metro) != provenance["input_version"] or sha256_file(raw) != provenance["source_version"]:
            raise ValueError("처리 중 입력 파일이 변경됐습니다.")
        stage.rename(destination)
    return destination, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="기존 수도권 법정동코드 추출 CSV")
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW, help="동일 기준일 국토교통부 전국 법정동코드 CSV")
    parser.add_argument("--reference-date", type=date.fromisoformat, default=REFERENCE_DATE, help="원천 기준일 YYYY-MM-DD")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="정제 결과 상위 폴더")
    args = parser.parse_args()
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as error:
        parser.exit(1, f"Parquet 저장에 pyarrow가 필요합니다. ({error})\n")
    try:
        destination, report = run(args.input, args.raw, args.output, args.reference_date, pa, pq)
    except (OSError, ValueError, csv.Error, pa.ArrowException) as error:
        parser.exit(1, f"서울 법정동코드 전처리 실패: {error}\n")
    print(f"서울 법정동코드 {report['accepted']:,}행 저장: {destination}")
    print(f"중복 제외 {report['duplicate_excluded']:,}행 / 격리 {report['rejected']:,}행 / 범위 외 {report['out_of_scope']:,}행")


if __name__ == "__main__":
    main()
