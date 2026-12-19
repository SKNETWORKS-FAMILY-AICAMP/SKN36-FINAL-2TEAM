"""2026년 10월 서울 내비게이션용 건물·지번 TXT를 개별 Parquet으로 표준화한다."""

import argparse
import hashlib
import math
import platform
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from data.integration.enrich_seoul_building_basic import DEFAULT_NAV, STORAGE
from data.preprocessing.preprocess_seoul_legal_dong import clean, digest, json_text, sha256_file, write_json


PERIOD = "2026-10"
VERSION = "1.2.0"
DEFAULT_OUTPUT = STORAGE / "interim" / "housing"
GUIDE_NAME = "[가이드]내비게이션용DB 활용방법.pdf"
BUILDING_ID = re.compile(r"[0-9]{25}")
REGION_CODE = r"[0-9]{10}"
BUILDING_FIELDS = tuple("""
    address_legal_dong_code sido_name sigungu_name eup_myeon_dong_name road_code road_name road_level_code
    road_main_no road_sub_no postal_code building_mgmt_no sigungu_building_name building_use_name admin_dong_id
    admin_dong_name floors_above_ground floors_below_ground multi_unit_type_code building_count
    detailed_building_name building_name_history detailed_building_name_history residential_code building_center_x
    building_center_y entrance_x entrance_y sido_name_en sigungu_name_en eup_myeon_dong_name_en road_name_en
    eup_myeon_dong_type_code change_reason_code
""".split())
PARCEL_FIELDS = tuple("""
    legal_dong_code sido_name sigungu_name eup_myeon_dong_name ri_name mountain_code lot_main_no lot_sub_no
    road_code road_level_code road_main_no road_sub_no parcel_sequence sido_name_en sigungu_name_en
    eup_myeon_dong_name_en ri_name_en change_reason_code building_mgmt_no address_legal_dong_code
""".split())
ROAD_FIELDS = ("road_code", "road_level_code", "road_main_no", "road_sub_no")
PARCEL_KEY_FIELDS = (*ROAD_FIELDS, "parcel_sequence", "address_legal_dong_code", "building_mgmt_no",
                     "legal_dong_code", "mountain_code", "lot_main_no", "lot_sub_no")
COORDINATES = ("building_center", "entrance")
COUNTS = ("floors_above_ground", "floors_below_ground", "building_count")
BATCH_SIZE = 8192


@dataclass(frozen=True)
class Dataset:
    name: str
    filename: str
    expected: int
    fields: tuple[str, ...]
    key_fields: tuple[str, ...]
    scope_code: str
    code_system: str


BUILDINGS = Dataset("juso_seoul_navigation_building", "match_build_seoul.txt", 592_679,
                    BUILDING_FIELDS, ("building_mgmt_no",), "address_legal_dong_code", "MOIS_ADMIN_DONG")
PARCELS = Dataset("juso_seoul_navigation_parcel", "match_jibun_seoul.txt", 612_542,
                  PARCEL_FIELDS, PARCEL_KEY_FIELDS, "legal_dong_code", "MOLIT_LEGAL_DONG")


def text_rows(path, dataset):
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            try:
                values = line.rstrip(b"\r\n").decode("cp949").split("|")
            except UnicodeDecodeError:
                yield number, None, "INVALID_CP949"
                continue
            if len(values) != len(dataset.fields):
                yield number, None, "INVALID_FIELD_COUNT"
            else:
                yield number, dict(zip(dataset.fields, values, strict=True)), None


def parse_key(raw, dataset):
    row = {field: clean(value) for field, value in raw.items()}
    code, province = row[dataset.scope_code], row["sido_name"]
    if not re.fullmatch(REGION_CODE, code) or not province:
        return row, None, "REJECTED", "UNVERIFIED_SEOUL_SCOPE"
    if code.startswith("11") != (province == "서울특별시"):
        return row, None, "REJECTED", "SCOPE_NAME_CODE_CONFLICT"
    if not code.startswith("11"):
        return row, None, "OUT_OF_SCOPE", "OUTSIDE_SEOUL"
    if not BUILDING_ID.fullmatch(row["building_mgmt_no"]):
        return row, None, "REJECTED", "INVALID_BUILDING_MGMT_NO"
    if dataset == PARCELS:
        patterns = {"road_code": r"[0-9]{12}", "road_level_code": r"[0-3]", "road_main_no": r"[0-9]{1,5}",
                    "road_sub_no": r"[0-9]{1,5}", "parcel_sequence": r"[0-9]{1,10}",
                    "address_legal_dong_code": REGION_CODE, "mountain_code": r"[01]",
                    "lot_main_no": r"[0-9]{1,4}", "lot_sub_no": r"[0-9]{1,4}"}
        if any(not re.fullmatch(pattern, row[field]) for field, pattern in patterns.items()):
            return row, None, "REJECTED", "INVALID_PARCEL_RELATION_KEY"
        if not int(row["lot_main_no"]) or not int(row["road_main_no"]):
            return row, None, "REJECTED", "INVALID_PARCEL_OR_ROAD_MAIN_NUMBER"
    for field in ("road_main_no", "road_sub_no", "lot_main_no", "lot_sub_no", "parcel_sequence"):
        if field in row and re.fullmatch(r"[0-9]{1,10}", row[field]):
            row[field] = str(int(row[field]))
    return row, digest([dataset.name, PERIOD, *(row[field] for field in dataset.key_fields)]), None, None


def fingerprint(raw):
    return hashlib.sha256(json_text(list(raw.values())).encode("utf-8")).hexdigest()


def index_source(db, path, dataset):
    db.execute("CREATE TABLE records (key TEXT PRIMARY KEY, fingerprint TEXT, first_line INTEGER, conflict INTEGER DEFAULT 0)")

    def entries():
        for number, raw, _ in text_rows(path, dataset):
            if raw is not None:
                _, key, _, _ = parse_key(raw, dataset)
                if key is not None:
                    yield key, fingerprint(raw), number

    with db:
        db.executemany("""INSERT INTO records(key,fingerprint,first_line) VALUES (?,?,?)
            ON CONFLICT(key) DO UPDATE SET conflict = records.conflict OR (records.fingerprint <> excluded.fingerprint)""", entries())


def coord_values(row, prefix, transformer, bounds):
    x, y = (row[f"{prefix}_{axis}"] for axis in ("x", "y"))
    if not x or not y:
        return None, None, None, None, "NOT_PROVIDED" if not (x or y) else "UNVERIFIED"
    try:
        east, north = float(x), float(y)
        if not (math.isfinite(east) and math.isfinite(north)):
            return None, None, None, None, "INVALID_VALUE"
        lon, lat = transformer.transform(east, north, errcheck=True)
    except (ValueError, RuntimeError):
        return None, None, None, None, "PARSE_FAILED"
    west, south, east_limit, north_limit = bounds
    if not west <= lon <= east_limit or not south <= lat <= north_limit:
        return east, north, None, None, "INVALID_VALUE"
    return east, north, lon, lat, "VALID"


def standardize(raw, row, key, number, dataset, source_sha, georeference):
    primary = "admin_dong_id" if dataset == BUILDINGS else "legal_dong_code"
    code = row[dataset.scope_code]
    record = {field: value or None for field, value in row.items() if field not in coordinate_input_fields(dataset)}
    record.update(record_id=key, source_record_id=row["building_mgmt_no"] if dataset == BUILDINGS else None,
                  source_record_id_status="VALID" if dataset == BUILDINGS else "NOT_PROVIDED",
                  source_dataset_id=dataset.name, source_file_name=dataset.filename, source_row_number=number,
                  source_locator=f"txt:line={number}", source_version=source_sha, reference_period=PERIOD,
                  date_precision="MONTH", preprocessing_version=VERSION, raw_fields=raw,
                  sido_code=code[:2], sigungu_code=code[:5], region_status="IN_SCOPE",
                  region_code_system=dataset.code_system, region_code_version=PERIOD, region_code_raw=raw[primary] or None,
                  address_legal_dong_code_system="MOLIT_LEGAL_DONG", address_legal_dong_code_version=PERIOD)
    warnings = []
    for field in {primary, "address_legal_dong_code"}:
        value = row[field]
        status = "NOT_PROVIDED" if not value else "VALID" if value.startswith("11") and re.fullmatch(REGION_CODE, value) else "INVALID_VALUE"
        record[f"{field}_status"] = status
        if status != "VALID":
            record[field] = None
            warnings.append(f"{field.upper()}_{status}")

    road_code, level, main, sub = (row[field] for field in ROAD_FIELDS)
    if (re.fullmatch(r"[0-9]{12}", road_code) and level in {"0", "1", "2", "3"}
        and re.fullmatch(r"[0-9]{1,5}", main) and int(main) and re.fullmatch(r"[0-9]{1,5}", sub)):
        record.update(road_address_key=f"{road_code}:{level}:{main}:{sub}", road_address_key_status="VALID")
    else:
        status = "NOT_PROVIDED" if not any((road_code, level, main, sub)) else "UNVERIFIED"
        record.update(road_address_key=None, road_address_key_status=status)
        warnings.append(f"ROAD_ADDRESS_KEY_{status}")

    if dataset == BUILDINGS:
        convert, bounds = georeference
        record["coordinate_source_crs"] = "EPSG:5179"
        record["coordinate_target_crs"] = "EPSG:4326"
        for prefix in COORDINATES:
            x, y, lon, lat, status = coord_values(row, prefix, convert, bounds)
            for suffix, value in zip(("x", "y", "lon", "lat", "status"), (x, y, lon, lat, status), strict=True):
                record[f"{prefix}_{suffix}"] = value
            if status != "VALID":
                warnings.append(f"{prefix.upper()}_{status}")
        record["lon"], record["lat"] = record["building_center_lon"], record["building_center_lat"]
        for field in COUNTS:
            value = row[field]
            record[field] = int(value) if re.fullmatch(r"[0-9]{1,10}", value) else None
            status = "VALID" if record[field] is not None else "INVALID_VALUE" if value else "NOT_PROVIDED"
            record[f"{field}_status"] = status
            if status != "VALID":
                warnings.append(f"{field.upper()}_{status}")
    else:
        legal, land, main, sub = (row[field] for field in ("legal_dong_code", "mountain_code", "lot_main_no", "lot_sub_no"))
        record["parcel_key"] = f"{legal}{land}{main.zfill(4)}{sub.zfill(4)}"
    record["quality_status"] = "WARNING" if warnings else "PASS"
    return record, warnings


def coordinate_input_fields(dataset):
    return {f"{prefix}_{axis}" for prefix in COORDINATES for axis in ("x", "y")} if dataset == BUILDINGS else set()


def schema_for(pa, dataset):
    required = ("record_id", "source_dataset_id", "source_file_name", "source_locator", "source_version",
                "source_record_id_status", "reference_period", "date_precision", "preprocessing_version", "sido_code",
                "sigungu_code", "region_status", "region_code_system", "region_code_version", "address_legal_dong_code_system",
                "address_legal_dong_code_version", "road_address_key_status", "quality_status")
    primary = "admin_dong_id" if dataset == BUILDINGS else "legal_dong_code"
    schema = [pa.field(name, pa.string(), nullable=False) for name in (*required, f"{primary}_status", "address_legal_dong_code_status")]
    schema.extend(pa.field(name, pa.string()) for name in ("source_record_id", "region_code_raw", "road_address_key"))
    schema.append(pa.field("source_row_number", pa.int64(), nullable=False))
    schema.extend(pa.field(name, pa.int64() if name in COUNTS else pa.string(),
                           nullable=name not in {"building_mgmt_no", "sido_name", dataset.scope_code})
                  for name in dataset.fields if name not in coordinate_input_fields(dataset))
    schema.append(pa.field("raw_fields", pa.struct([pa.field(name, pa.string(), nullable=False) for name in dataset.fields]), nullable=False))
    if dataset == BUILDINGS:
        schema.extend(pa.field(f"{prefix}_{suffix}", pa.float64()) for prefix in COORDINATES for suffix in ("x", "y", "lon", "lat"))
        schema.extend(pa.field(name, pa.float64()) for name in ("lon", "lat"))
        schema.extend(pa.field(name, pa.string(), nullable=False) for name in (
            "coordinate_source_crs", "coordinate_target_crs", "building_center_status", "entrance_status",
            *(f"{field}_status" for field in COUNTS)))
    else:
        schema.append(pa.field("parcel_key", pa.string(), nullable=False))
    return pa.schema(schema)


def process_source(pa, pq, stage, work, path, dataset, source_sha, georeference):
    schema = schema_for(pa, dataset)
    counts = Counter(dict.fromkeys(("ACCEPTED", "DUPLICATE", "REJECTED", "OUT_OF_SCOPE"), 0))
    issues, quality = Counter(), Counter()
    statuses = defaultdict(Counter)
    output = stage / f"{dataset.name}_cleaned.parquet"
    log_base = stage / dataset.name
    (log_base / "rejected").mkdir(parents=True)
    print(f"{path.name} 식별키 확인", flush=True)
    with closing(sqlite3.connect(work / f"{dataset.name}.sqlite")) as db:
        index_source(db, path, dataset)
        with (
            output.open("wb") as stream,
            pq.ParquetWriter(stream, schema, compression="zstd") as writer,
            (log_base / "rejected/rejected_records.jsonl").open("w", encoding="utf-8") as rejected,
            (log_base / "excluded_records.jsonl").open("w", encoding="utf-8") as excluded,
        ):
            batch = []
            number = 0
            for number, raw, error in text_rows(path, dataset):
                if number % 100_000 == 0:
                    print(f"{path.name} {number:,}행 확인", flush=True)
                key, kept = None, None
                disposition, reason = "REJECTED", error
                if raw is not None:
                    row, key, disposition, reason = parse_key(raw, dataset)
                if key is not None:
                    conflict, kept = db.execute("SELECT conflict,first_line FROM records WHERE key=?", (key,)).fetchone()
                    if conflict:
                        disposition, reason = "REJECTED", "CONFLICTING_LOGICAL_KEY"
                    elif kept != number:
                        disposition, reason = "DUPLICATE", "IDENTICAL_LOGICAL_KEY_AND_CONTENT"
                    else:
                        record, warnings = standardize(raw, row, key, number, dataset, source_sha, georeference)
                        issues.update(warnings)
                        quality[record["quality_status"]] += 1
                        for field, value in record.items():
                            if field.endswith("_status"):
                                statuses[field][value] += 1
                        batch.append(record)
                        counts["ACCEPTED"] += 1
                        if len(batch) >= BATCH_SIZE:
                            write_batch(pa, writer, batch, schema)
                        continue
                counts[disposition] += 1
                issues[reason] += 1
                event = {"source_file_name": path.name, "source_row_number": number, "source_locator": f"txt:line={number}",
                         "source_version": source_sha, "reference_period": PERIOD, "record_id": key,
                         "disposition": disposition, "reason": reason}
                if disposition == "DUPLICATE":
                    event["kept_source_row_number"] = kept
                if disposition == "REJECTED":
                    event["quality_status"] = "FAIL"
                log = rejected if disposition == "REJECTED" else excluded
                log.write(json_text(event) + "\n")
            if batch:
                write_batch(pa, writer, batch, schema)
    with output.open("rb") as stream, pq.ParquetFile(stream) as saved:
        if saved.metadata.num_rows != counts["ACCEPTED"] or saved.schema_arrow != schema:
            raise ValueError(f"{path.name} Parquet의 행 수 또는 스키마 불일치")
    if number != sum(counts.values()) or not counts["ACCEPTED"]:
        raise ValueError(f"{path.name} 입력 건수 대사 실패 또는 정상 행 없음")
    return schema, {"input_rows": number, "observed_reference_rows": dataset.expected,
                    "input_difference_from_issue": number - dataset.expected, "disposition_counts": dict(counts),
                    "quality_counts": dict(quality), "status_counts": statuses, "reason_counts": dict(issues),
                    "reconciliation_difference": number - sum(counts.values())}


def write_batch(pa, writer, batch, schema):
    table = pa.Table.from_pylist(batch, schema=schema)
    if any(table[field.name].null_count for field in schema if not field.nullable):
        raise ValueError("정상 결과의 필수 컬럼에 NULL이 있습니다.")
    writer.write_table(table)
    batch.clear()


def describe_schema(schema, dataset):
    return {
        "dataset_id": dataset.name, "source_file_name": dataset.filename, "reference_period": PERIOD,
        "encoding": "CP949", "delimiter": "|", "header": False, "logical_key": dataset.key_fields,
        "source_row_number": "TXT 물리 행 번호, 1부터 시작",
        "source_column_order": [{"position": index, "raw_field": name} for index, name in enumerate(dataset.fields, 1)],
        "coordinate_definition": {"source_crs": "EPSG:5179", "target_crs": "EPSG:4326",
                                  "source_axes": ["easting", "northing"], "target_axes": ["longitude", "latitude"],
                                  "lat_lon_reference": "building_center"} if dataset == BUILDINGS else None,
        "rules": {"raw_fields": "구분자로 나눈 원천 값 보존", "region_codes": "지역코드 체계·배포월·형식만 확인",
                  "road_address_key": "도로명코드:지하여부:건물본번:건물부번", "parcel_key": "법정동코드+산여부+지번 본번·부번 각 4자리",
                  "duplicate": "같은 논리 키·원천 값은 첫 행 유지, 서로 다른 내용은 해당 키 전체 격리"},
        "fields": [{"name": field.name, "type": str(field.type), "nullable": field.nullable} for field in schema],
    }


def export(args):
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
        import pyproj
    except ImportError as error:
        raise ValueError("Parquet과 좌표계 변환에 pyarrow와 pyproj가 필요합니다.") from error

    source_crs = pyproj.CRS.from_epsg(5179)
    transform = pyproj.Transformer.from_crs(source_crs, 4326, always_xy=True)
    georeference = (transform, source_crs.area_of_use.bounds)
    datasets = (BUILDINGS, PARCELS)
    paths = {dataset.name: args.input / dataset.filename for dataset in datasets}
    paths["guide"] = args.guide or args.input / GUIDE_NAME
    sources = {name: {"name": path.name, "sha256": sha256_file(path)} for name, path in paths.items()}
    identity = {"preprocessing_version": VERSION, "reference_period": PERIOD, "source_provider": "행정안전부 주소정보산업지원서비스",
                "sources": sources, "script_sha256": sha256_file(Path(__file__)),
                "runtime": {"python": platform.python_version(), "pyarrow": pa.__version__, "pyproj": pyproj.__version__,
                            "proj": pyproj.proj_version_str}}
    run_id = f"juso_seoul_navigation_202610_{digest(identity)[:16]}"
    output = args.output / run_id
    if output.exists():
        raise ValueError(f"같은 입력과 설정의 결과가 이미 있습니다. {output}")
    args.output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".nav-", dir=args.output) as folder:
        work = Path(folder)
        stage = work / "result"
        stage.mkdir()
        validation, descriptions = {}, {}
        for dataset in datasets:
            schema, report = process_source(pa, pq, stage, work, paths[dataset.name], dataset,
                                            sources[dataset.name]["sha256"], georeference)
            descriptions[dataset.name] = describe_schema(schema, dataset)
            validation[dataset.name] = report
        if any(sha256_file(path) != sources[name]["sha256"] for name, path in paths.items()):
            raise ValueError("실행 중 입력 파일이 변경됐습니다.")
        write_json(stage / "schema.json", descriptions)
        write_json(stage / "validation_report.json", {"run_id": run_id, "reference_period": PERIOD, "coverage": "서울특별시",
                                                     "datasets": validation, "legal_admin_mapping": "DEFERRED"})
        artifacts = {file.relative_to(stage).as_posix(): {"bytes": file.stat().st_size, "sha256": sha256_file(file)}
                     for file in sorted(stage.rglob("*")) if file.is_file()}
        write_json(stage / "manifest.json", {**identity, "run_id": run_id, "artifacts": artifacts,
                                             "processed_at": datetime.now(timezone.utc).isoformat()})
        stage.rename(output)
    print(f"서울 내비 건물·지번 전처리 완료 {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_NAV, help="서울 건물·지번 TXT 입력 폴더")
    parser.add_argument("--guide", type=Path, help="배포 가이드 PDF (기본 입력 폴더의 가이드)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="실행별 결과 디렉터리의 상위 경로")
    try:
        export(parser.parse_args())
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"서울 내비게이션용DB 전처리 실패: {error}\n")


if __name__ == "__main__":
    main()
