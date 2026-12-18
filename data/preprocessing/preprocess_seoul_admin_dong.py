"""행안부 서울 활성 행정동코드를 수도권 CSV·전국 TXT와 대사해 표준화한다."""

import argparse
import csv
import platform
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from data.integration.enrich_rent import csv_rows
from data.preprocessing.extract_official_admin_codes import (
    AS_OF, METRO_OUTPUT, MONTH, OUTPUT_COLUMNS, REGIONS,
    SEOUL_OUTPUT, SOURCE_COLUMNS, SOURCE_NAME, STORAGE, fields, select_rows, source_date,
)
from data.preprocessing.preprocess_seoul_legal_dong import clean, digest, json_text, sha256_file, write_json


DATASET = "mois_seoul_admin_dong"
VERSION = "1.2.0"
SYSTEM = "MOIS_ADMIN_DONG"
DEFAULT_RAW = STORAGE / "raw" / SOURCE_NAME
DEFAULT_OUTPUT = STORAGE / "interim" / "region"
PERIOD = AS_OF.strftime("%Y-%m")
SOURCE_EDITION = "2026-10-26"
EXPECTED_REGIONS = {"11": 427, "28": 158, "41": 603}
CODE = re.compile(r"[0-9]{10}")


def read_index(path, allowed):
    index, duplicates = {}, []
    for number, row in csv_rows(path, OUTPUT_COLUMNS, exact=True):
        values = tuple(clean(row[field]) for field in OUTPUT_COLUMNS)
        code, province, district, locality, created, expired, month, reference, file_name = values
        if not CODE.fullmatch(code) or code[:2] not in allowed:
            raise ValueError(f"{path.name} {number}행의 코드 형식 또는 범위 오류")
        if province != REGIONS[code[:2]] or not district or not locality.endswith(("읍", "면", "동")):
            raise ValueError(f"{path.name} {number}행의 행정구역 계층 오류")
        if (month, reference, file_name.casefold()) != (MONTH, AS_OF.isoformat(), SOURCE_NAME.casefold()):
            raise ValueError(f"{path.name} {number}행의 기준일·기준월 또는 원천 판본 불일치")
        created_date = source_date(created)
        expired_date = source_date(expired) if expired else None
        if created_date > AS_OF or (expired_date and expired_date <= AS_OF):
            raise ValueError(f"{path.name} {number}행은 기준일에 활성 코드가 아닙니다.")
        original = index.get(code)
        if original is None:
            index[code] = (number, row, values)
        elif values != original[2]:
            raise ValueError(f"{path.name}의 동일 코드 {code}에 서로 다른 값이 있습니다. {original[0]}행, {number}행")
        else:
            duplicates.append({"input_file_name": path.name, "input_row_number": number, "admin_dong_id": code,
                               "kept_input_row_number": original[0], "disposition": "DUPLICATE",
                               "reason": "IDENTICAL_CODE_AND_VERSION"})
    return index, duplicates


def national_reference(path):
    selected, exclusions = select_rows(path)
    payloads = {row[0]: tuple(clean(value) for value in row[:len(SOURCE_COLUMNS)]) for row in selected}
    # 전국 추출기와 같은 활성 판정을 사용하고, 선별된 레코드의 TXT 물리 행만 복원한다.
    locators = {}
    with path.open("rb") as stream:
        next(stream)
        for number, line in enumerate(stream, 2):
            code_bytes = line[:10]
            if code_bytes[:2] not in {b"11", b"28", b"41"}:
                continue
            code = code_bytes.decode("ascii")
            record = tuple(clean(value) for value in fields(line, number))
            if payloads.get(code) == record:
                if code in locators:
                    raise ValueError(f"전국 TXT에서 활성 코드 {code}의 원본 행이 중복됩니다.")
                locators[code] = number
    if locators.keys() != payloads.keys():
        raise ValueError("전국 TXT 활성 코드의 물리 행 번호를 복원할 수 없습니다.")
    return payloads, locators, dict(exclusions)


def compare(left, right, label):
    missing, extra = right.keys() - left.keys(), left.keys() - right.keys()
    if missing or extra:
        raise ValueError(f"{label} 코드 집합 불일치. 누락 {len(missing)}건, 추가 {len(extra)}건")
    for code, value in left.items():
        if right[code] != value:
            changed = [field for field, a, b in zip(SOURCE_COLUMNS, value, right[code], strict=True) if a != b]
            raise ValueError(f"{label} {code}의 원천 값 불일치 ({', '.join(changed)})")


def create_records(seoul, metro, locations, args, sources):
    for code, (number, raw, values) in seoul.items():
        _, province, district, locality, created, retired, *_ = values
        official_number = locations.get(code)
        source_name = args.raw.name if official_number else args.input.name
        source_sha = sources["national_txt" if official_number else "seoul_csv"]["sha256"]
        yield {
            "record_id": digest([SYSTEM, code, AS_OF.isoformat()]), "source_dataset_id": DATASET,
            "source_file_name": source_name, "source_record_id": code, "source_row_number": official_number or number,
            "source_locator": f"txt:line={official_number}" if official_number else f"csv:record={number}",
            "source_version": source_sha, "preprocessing_version": VERSION,
            "input_file_name": args.input.name, "input_row_number": number, "input_locator": f"csv:record={number}",
            "metro_file_name": args.metro.name, "metro_row_number": metro[code][0],
            "official_source_file_name": raw["원본_파일"], "official_source_edition": SOURCE_EDITION,
            "official_source_row_number": official_number,
            "official_source_row_number_status": "VALID" if official_number else "UNVERIFIED",
            "admin_dong_id": code, "admin_dong_id_status": "VALID", "region_code_raw": raw["행정동코드"],
            "region_code_system": SYSTEM, "region_code_version": AS_OF.isoformat(), "region_status": "IN_SCOPE",
            "region_level": "EUP_MYEON_DONG", "sido_code": code[:2], "sigungu_code": code[:5],
            "sido_name": province, "sigungu_name": district, "eup_myeon_dong_name": locality,
            "reference_date": AS_OF, "reference_period": PERIOD, "date_precision": "DAY",
            "created_date": source_date(created), "created_date_status": "VALID", "created_date_raw": raw["생성일자"],
            "abolished_date": source_date(retired) if retired else None,
            "abolished_date_status": "VALID" if retired else "NOT_PROVIDED", "abolished_date_raw": raw["말소일자"] or None,
            "quality_status": "PASS" if official_number else "WARNING",
        }


def schema_for(pa):
    strings = """record_id source_dataset_id source_file_name source_record_id source_locator source_version
        preprocessing_version input_file_name input_locator metro_file_name official_source_file_name official_source_edition
        official_source_row_number_status admin_dong_id admin_dong_id_status region_code_raw region_code_system
        region_code_version region_status region_level sido_code sigungu_code sido_name sigungu_name eup_myeon_dong_name
        reference_period date_precision created_date_status created_date_raw abolished_date_status quality_status""".split()
    return pa.schema([
        *(pa.field(name, pa.string(), nullable=False) for name in strings),
        *(pa.field(name, pa.int64(), nullable=False) for name in ("source_row_number", "input_row_number", "metro_row_number")),
        *(pa.field(name, pa.date32(), nullable=False) for name in ("reference_date", "created_date")),
        pa.field("abolished_date", pa.date32()), pa.field("abolished_date_raw", pa.string()),
        pa.field("official_source_row_number", pa.int64()),
    ])


def schema_document(schema):
    rules = {
        "admin_dong_id": ("행정동코드", "10자리 문자열, 선행 0 유지"),
        "region_code_raw": ("행정동코드", "서울 활성 CSV에 저장된 원래 표현"),
        "sido_name": ("시도명", "NFC와 앞뒤 공백 정리"),
        "sigungu_name": ("시군구명", "NFC와 앞뒤 공백 정리"),
        "eup_myeon_dong_name": ("읍면동명", "NFC와 앞뒤 공백 정리"),
        "reference_date": ("기준일", "활성 여부를 판단한 날짜"),
        "reference_period": ("기준월", "YYYY-MM"),
        "created_date": ("생성일자", "YYYYMMDD를 Arrow 날짜로 변환"),
        "abolished_date": ("말소일자", "공란은 NULL. 값이 있으면 기준일보다 뒤인 유효 날짜"),
        "official_source_edition": ("원본_파일", "공표 파일명에 있는 판본 날짜로, 활성 기준일과 구분"),
        "official_source_row_number": ("전국 TXT", "헤더 포함 물리 행 번호. 미대사 시 NULL"),
        "source_row_number": ("실제 대사 원천", "전국 TXT 물리 행. 미대사 시 서울 CSV 논리 행"),
        "input_row_number": ("서울 CSV", "헤더 제외 논리 레코드 번호"),
        "metro_row_number": ("수도권 CSV", "헤더 제외 논리 레코드 번호"),
    }
    return {"dataset_id": DATASET, "logical_key": ["region_code_system", "admin_dong_id", "region_code_version"],
            "primary_key": ["record_id"], "fields": [
                {"name": f.name, "type": str(f.type), "nullable": f.nullable,
                 "source": rules.get(f.name, (None, None))[0], "rule": rules.get(f.name, (None, None))[1]} for f in schema
            ]}


def export(args):
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as error:
        raise ValueError("Parquet 저장에 pyarrow가 필요합니다.") from error

    paths = {"seoul_csv": args.input, "metro_csv": args.metro}
    if args.raw is not None:
        paths["national_txt"] = args.raw
    sources = {role: {"name": path.name, "sha256": sha256_file(path)} for role, path in paths.items()}
    seoul, duplicates = read_index(args.input, {"11"})
    metro, metro_duplicates = read_index(args.metro, REGIONS)
    regional = Counter(code[:2] for code in metro)
    if regional != EXPECTED_REGIONS:
        raise ValueError(f"수도권 활성 코드 행 수 불일치. 기준 {EXPECTED_REGIONS}, 실제 {dict(regional)}")
    seoul_values = {code: values[:len(SOURCE_COLUMNS)] for code, (_, _, values) in seoul.items()}
    metro_values = {code: values[:len(SOURCE_COLUMNS)] for code, (_, _, values) in metro.items()}
    compare(seoul_values, {c: v for c, v in metro_values.items() if c.startswith("11")}, "서울 CSV·수도권 CSV")

    locations, excluded_source = {}, None
    if args.raw is not None:
        national, locations, excluded_source = national_reference(args.raw)
        compare(metro_values, national, "수도권 CSV·전국 TXT")

    metadata = {"dataset_id": DATASET, "preprocessing_version": VERSION, "sources": sources, "provider": "행정안전부",
                "reference_date": AS_OF.isoformat(), "official_source_edition": SOURCE_EDITION,
                "national_txt_comparison": "VERIFIED" if locations else "NOT_PERFORMED",
                "script_sha256": sha256_file(Path(__file__)),
                "runtime": {"python": platform.python_version(), "pyarrow": pa.__version__}}
    run_id = f"{DATASET}_{MONTH}_{digest(metadata)[:16]}"
    destination = args.output / run_id
    if destination.exists():
        raise ValueError(f"같은 입력과 설정의 결과가 이미 있습니다. {destination}")
    records = list(create_records(seoul, metro, locations, args, sources))
    if len({r["record_id"] for r in records}) != EXPECTED_REGIONS["11"]:
        raise ValueError("정상 결과의 행 수 또는 레코드 ID 고유성 오류")
    schema = schema_for(pa)
    table = pa.Table.from_pylist(records, schema=schema)
    table.validate(full=True)
    if any(table[field.name].null_count for field in schema if not field.nullable):
        raise ValueError("정상 결과의 필수값에 NULL이 있습니다.")

    args.output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".admin-", dir=args.output) as work:
        stage = Path(work) / "result"
        (stage / "rejected").mkdir(parents=True)
        data = stage / f"{DATASET}_cleaned.parquet"
        with data.open("wb") as stream:
            pq.write_table(table, stream, compression="zstd")
        with data.open("rb") as stream:
            saved = pq.read_metadata(stream).num_rows
        if saved != len(seoul):
            raise ValueError("Parquet 저장 건수 불일치")
        (stage / "rejected/rejected_records.jsonl").write_text("", encoding="utf-8")
        events = [*duplicates, *metro_duplicates]
        (stage / "excluded_records.jsonl").write_text("".join(json_text(row) + "\n" for row in events), encoding="utf-8")
        write_json(stage / "schema.json", schema_document(schema))
        write_json(stage / "validation_report.json", {
            "run_id": run_id, "reference_date": AS_OF.isoformat(), "input_rows": len(seoul) + len(duplicates),
            "accepted_rows": saved, "excluded_duplicate_rows": len(duplicates), "rejected_rows": 0, "out_of_scope_rows": 0,
            "reconciliation_difference": len(seoul) + len(duplicates) - saved - len(duplicates),
            "metro_active_codes": len(metro), "metro_region_counts": dict(regional), "metro_duplicate_rows": len(metro_duplicates),
            "seoul_metro_match": True, "national_txt_comparison": metadata["national_txt_comparison"],
            "national_verified_seoul_rows": sum(code in locations for code in seoul), "national_selection_exclusions": excluded_source,
            "abolished_date_nulls": table["abolished_date"].null_count,
            "quality_status": dict(Counter(row["quality_status"] for row in records)),
        })
        artifacts = {path.relative_to(stage).as_posix(): {"sha256": sha256_file(path), "bytes": path.stat().st_size}
                     for path in sorted(stage.rglob("*")) if path.is_file()}
        write_json(stage / "manifest.json", {**metadata, "run_id": run_id, "records": saved, "artifacts": artifacts,
                                              "processed_at": datetime.now(timezone.utc).isoformat()})
        if any(sha256_file(path) != sources[role]["sha256"] for role, path in paths.items()):
            raise ValueError("처리 중 입력 파일이 변경됐습니다.")
        stage.rename(destination)
    print(f"서울 활성 행정동 {saved:,}행 저장 {destination}")
    print(f"전국 TXT 대사 상태 {metadata['national_txt_comparison']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=SEOUL_OUTPUT, help="기존 서울 활성 코드 CSV")
    parser.add_argument("--metro", type=Path, default=METRO_OUTPUT, help="기존 수도권 활성 코드 CSV")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--raw", type=Path, help=f"압축을 푼 전국 원본 TXT (기본 data/storage/raw/{SOURCE_NAME})")
    source.add_argument("--allow-csv-only", action="store_true", help="전국 TXT 없이 CSV끼리 대사하고 미대사 상태를 기록")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="실행별 결과 디렉터리의 상위 경로")
    args = parser.parse_args()
    if args.raw is None and not args.allow_csv_only:
        args.raw = DEFAULT_RAW
        if not args.raw.is_file():
            parser.exit(1, f"전국 TXT가 없습니다. {args.raw}\n다른 위치의 원본은 --raw로 지정하세요.\n")
    try:
        export(args)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"행정동코드 전처리 실패: {error}\n")


if __name__ == "__main__":
    main()
