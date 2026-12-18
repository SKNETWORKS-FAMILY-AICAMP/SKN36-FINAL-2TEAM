"""이슈 #28 및 전처리 v1.2 기준 SGIS 서울 행정동 경계 GeoParquet 생성."""

import argparse
import codecs
import csv
import hashlib
import io
import json
import math
import re
import struct
import sys
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


STORAGE = Path(__file__).resolve().parents[1] / "storage"
DEFAULT_INPUT = STORAGE / "raw" / "SGIS_서울_행정동경계_20250630.zip"
DEFAULT_REFERENCE = STORAGE / "interim" / "SGIS_수도권_행정동_20250630.csv"
DEFAULT_OUTPUT = STORAGE / "interim" / "region"
REFERENCE_DATE = date(2025, 6, 30)
DATASET = "sgis_seoul_admin_boundary"
VERSION = "1.2.0"
COMPONENTS = (".shp", ".shx", ".dbf", ".prj", ".cpg")
SOURCE_FIELDS = ("ADM_CD", "ADM_NM", "BASE_DATE")
POLYGONS = {"Polygon", "MultiPolygon"}
CODE = re.compile(r"[0-9]{8}")  # 이 배포본에서 확인한 8자리 SGIS 코드


@dataclass
class BoundaryRecord:
    number: int
    row: dict
    fingerprint: str
    errors: list


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def nfc(value):
    return "" if value is None else unicodedata.normalize("NFC", str(value)).strip()


def read_archive(path):
    with ZipFile(path) as archive:
        files = [PurePosixPath(item.filename) for item in archive.infolist() if not item.is_dir()]
        shapefiles = [name for name in files if name.suffix.lower() == ".shp"]
        if len(shapefiles) != 1:
            raise ValueError("입력 ZIP에는 경계 SHP 파일이 정확히 하나 있어야 합니다.")
        shp = shapefiles[0]
        members = {}
        for extension in COMPONENTS:
            matches = [name for name in files if name.parent == shp.parent and name.stem == shp.stem
                       and name.suffix.lower() == extension]
            if len(matches) != 1:
                raise ValueError(f"같은 이름의 {extension} 구성 파일이 없거나 중복됐습니다.")
            members[extension] = str(matches[0])
        return members, {extension: archive.read(name) for extension, name in members.items()}


def validate_structure(parts):
    shp, shx, dbf = (parts[extension] for extension in (".shp", ".shx", ".dbf"))
    for file, data in (("SHP", shp), ("SHX", shx)):
        if (len(data) < 100 or struct.unpack_from(">i", data)[0] != 9994
                or struct.unpack_from(">i", data, 24)[0] * 2 != len(data)
                or struct.unpack_from("<2i", data, 28) != (1000, 5)):
            raise ValueError(f"{file} 파일 헤더·길이 또는 2차원 Polygon 형식 오류")
    if (len(shx) - 100) % 8 or len(dbf) < 33:
        raise ValueError("SHX 인덱스 또는 DBF 헤더 형식 오류")
    dbf_count, header_length, record_length = struct.unpack_from("<IHH", dbf, 4)
    if header_length < 33 or record_length < 1 or len(dbf) < header_length + dbf_count * record_length:
        raise ValueError("DBF 헤더·행 길이 또는 행 수 오류")
    offsets = []
    expected = 100
    for number, (offset, length) in enumerate(struct.iter_unpack(">2i", shx[100:]), 1):
        start, end = offset * 2, offset * 2 + 8 + length * 2
        if (start != expected or length < 2 or end > len(shp)
                or struct.unpack_from(">2i", shp, start) != (number, length)):
            raise ValueError(f"SHP·SHX의 {number:,}번째 도형 위치 또는 길이가 일치하지 않습니다.")
        offsets.append((start + 8, end))
        expected = end
    if expected != len(shp) or len(offsets) != dbf_count or not offsets:
        raise ValueError(f"SHP·SHX 도형과 DBF 속성 건수 대사 실패: 도형 {len(offsets):,}개, 속성 {dbf_count:,}개")
    return offsets


def encoding_from_cpg(raw):
    label = raw.decode("utf-8-sig").strip().strip('"')
    aliases = {"65001": "utf-8", "949": "cp949", "ansi 949": "cp949", "ks_c_5601-1987": "cp949"}
    return codecs.lookup(aliases.get(label.lower(), label)).name


def load_reference(path):
    names = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        required = {"행정동코드", "시도명", "읍면동명"}
        header = reader.fieldnames or ()
        if len(header) != len(set(header)) or not required.issubset(header):
            raise ValueError(f"{path.name} 대조용 CSV 헤더 불일치")
        for number, row in enumerate(reader, 1):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name} {number:,}행 열 수 불일치")
            code, province, name = (nfc(row[key]) for key in ("행정동코드", "시도명", "읍면동명"))
            if not code.startswith("11") and province != "서울특별시":
                continue
            if not CODE.fullmatch(code) or not code.startswith("11") or province != "서울특별시" or not name or code in names:
                raise ValueError(f"{path.name} {number:,}행의 서울 SGIS 코드·명칭 또는 중복 오류")
            names[code] = name
    if not names:
        raise ValueError(f"{path.name}에 대조할 서울 SGIS 코드가 없습니다.")
    return names


def checked_geometry(geometry, shapely, *, geographic=False):
    if geometry.is_empty or geometry.geom_type not in POLYGONS or geometry.has_z:
        raise ValueError("빈 도형 또는 지원하지 않는 경계 도형")
    if not all(math.isfinite(float(axis)) for point in shapely.get_coordinates(geometry) for axis in point):
        raise ValueError("유한하지 않은 도형 좌표")
    if not geometry.is_valid or geometry.area <= 0:
        raise ValueError(f"유효하지 않은 도형: {shapely.is_valid_reason(geometry)}")
    if geographic:
        west, south, east, north = geometry.bounds
        if not (-180 <= west <= east <= 180 and -90 <= south <= north <= 90):
            raise ValueError("WGS84 변환 좌표가 유효 범위를 벗어남")
    return geometry


def spatial_row(reader, index, shapely, transformer, source_crs):
    from shapefile import organize_polygon_rings
    from shapely.geometry import MultiPolygon, Polygon
    from shapely.ops import transform

    boundary = reader.shape(index)
    if boundary.shapeType != 5 or not boundary.points or not boundary.parts:
        raise ValueError("SHP 레코드가 비어 있거나 Polygon 코드가 아님")
    rings = []
    for start, end in zip(boundary.parts, (*boundary.parts[1:], len(boundary.points)), strict=True):
        ring = boundary.points[start:end]
        if len(ring) < 4 or ring[0] != ring[-1]:
            raise ValueError("원천 도형에 닫히지 않았거나 점이 부족한 링이 있음")
        if not all(math.isfinite(axis) for point in ring for axis in point):
            raise ValueError("유한하지 않은 원천 도형 좌표")
        rings.append(ring)
    ring_errors = {}
    groups = organize_polygon_rings(rings, return_errors=ring_errors)
    if ring_errors:
        raise ValueError(f"원천 폴리곤의 외곽·내부 링 구성이 유효하지 않음: {', '.join(sorted(ring_errors))}")
    polygons = [Polygon(exterior, holes) for exterior, *holes in groups]
    polygon = polygons[0] if len(polygons) == 1 else MultiPolygon(polygons)
    original = checked_geometry(polygon, shapely, geographic=source_crs.is_geographic)
    geographic = checked_geometry(
        transform(lambda x, y: transformer.transform(x, y, errcheck=True), original), shapely, geographic=True,
    )
    domain = source_crs.area_of_use
    west, south, east, north = geographic.bounds
    if domain and not (domain.west <= west <= east <= domain.east and domain.south <= south <= north <= domain.north):
        raise ValueError("변환 도형이 원천 CRS 적용 범위를 벗어남")
    return original, geographic


def read_boundaries(parts, members, encoding, reference_date, shapefile, shapely, pyproj):
    offsets = validate_structure(parts)
    source_crs = pyproj.CRS.from_wkt(parts[".prj"].decode("utf-8-sig").strip())
    if len(source_crs.axis_info) != 2 or not (source_crs.is_projected or source_crs.is_geographic):
        raise ValueError("원천 PRJ가 지원되는 2차원 수평 CRS가 아닙니다.")
    target_crs = pyproj.CRS.from_epsg(4326)
    transformer = pyproj.Transformer.from_crs(source_crs, target_crs, always_xy=True)
    candidates = defaultdict(list)
    events = []
    shape_bytes, dbf = parts[".shp"], parts[".dbf"]
    dbf_header, dbf_row_size = struct.unpack_from("<HH", dbf, 8)
    with closing(shapefile.Reader(shp=io.BytesIO(shape_bytes), shx=io.BytesIO(parts[".shx"]),
                                  dbf=io.BytesIO(dbf), encoding=encoding, encodingErrors="strict")) as reader:
        fields = {column[0] for column in reader.fields}
        if not set(SOURCE_FIELDS).issubset(fields):
            raise ValueError("DBF에 ADM_CD, ADM_NM, BASE_DATE 속성이 모두 필요합니다.")
        for index, (start, end) in enumerate(offsets):
            number = index + 1
            locator = f"{members['.dbf']}#record={number};{members['.shp']}#record={number}"
            row = {"source_row_number": number, "source_locator": locator}
            try:
                record = reader.record(index)
                if record is None:
                    raise ValueError("삭제 표시된 DBF 행")
                attributes = record.as_dict()
                code, name, period = (nfc(attributes[key]) for key in SOURCE_FIELDS)
                row.update(region_code_raw=str(attributes["ADM_CD"]), reference_date_raw=str(attributes["BASE_DATE"]))
                if not CODE.fullmatch(code):
                    raise ValueError("이 판본의 8자리 SGIS 코드 형식 오류")
            except (ValueError, shapefile.ShapefileException, struct.error) as error:
                events.append(event(row, "REJECTED", str(error)))
                continue
            if not code.startswith("11"):
                events.append(event(row, "OUT_OF_SCOPE", "SGIS 서울 코드 범위 밖"))
                continue
            try:
                if not re.fullmatch(r"[0-9]{8}", period) or date.fromisoformat(period) != reference_date:
                    raise ValueError("DBF 기준일과 대상 판본이 다름")
            except ValueError as error:
                events.append(event(row, "REJECTED", f"기준일 오류: {error}"))
                continue
            row.update(sgis_code=code, admin_dong_name=name)
            errors = []
            if not name:
                errors.append("행정동명 누락")
            try:
                original, geographic = spatial_row(reader, index, shapely, transformer, source_crs)
                row.update(geometry_source=shapely.to_wkb(original, byte_order=1),
                           geometry=shapely.to_wkb(geographic, byte_order=1), geometry_type=geographic.geom_type)
            except (ValueError, shapefile.ShapefileException, struct.error, shapely.errors.ShapelyError,
                    pyproj.exceptions.ProjError) as error:
                errors.append(str(error))
            attributes_start = dbf_header + index * dbf_row_size
            fingerprint = hashlib.sha256(dbf[attributes_start:attributes_start + dbf_row_size] + shape_bytes[start:end]).hexdigest()
            candidates[code].append(BoundaryRecord(number, row, fingerprint, errors))
    return candidates, events, len(offsets), source_crs, target_crs


def event(row, disposition, reason, **details):
    return {**{key: row[key] for key in ("source_row_number", "source_locator", "region_code_raw") if key in row},
            "disposition": disposition, "reason": reason, **details}


def resolve_rows(candidates, events, reference, source, source_version, source_crs, reference_date, reference_file):
    rows = []
    reference_date_value = reference_date.isoformat()
    authority = source_crs.to_authority()
    for code, group in candidates.items():
        if len({candidate.fingerprint for candidate in group}) > 1:
            lines = [candidate.number for candidate in group]
            events.extend(event(candidate.row, "REJECTED", "같은 코드·판본의 원천 속성 또는 도형 충돌", related_rows=lines)
                          for candidate in group)
            continue
        first, *duplicates = group
        if first.errors:
            events.extend(event(candidate.row, "REJECTED", "; ".join(candidate.errors or first.errors)) for candidate in group)
            continue
        events.extend(event(candidate.row, "DUPLICATE", "동일 코드·판본·속성·도형의 반복 관측", kept_row=first.number)
                      for candidate in duplicates)
        row = first.row
        status = "NOT_PROVIDED" if code not in reference else "VALID" if reference[code] == row["admin_dong_name"] else "CONFLICT"
        row.update(
            record_id=hashlib.sha256(json_text([DATASET, reference_date_value, code]).encode()).hexdigest(),
            source_dataset_id=DATASET, source_file_name=source.name, source_version=source_version,
            source_record_id=None, source_record_id_status="NOT_PROVIDED", preprocessing_version=VERSION,
            reference_date=reference_date, region_code_system="SGIS", region_code_version=reference_date_value,
            region_status="IN_SCOPE", source_crs=":".join(authority) if authority else source_crs.name,
            geometry_status="VALID", reference_csv_name=reference_file.name, reference_name_status=status,
            quality_status="PASS" if status == "VALID" else "WARNING",
        )
        rows.append(row)
    return sorted(rows, key=lambda row: row["source_row_number"])


def geo_column(rows, name, crs, shapely):
    geometries = shapely.from_wkb([row[name] for row in rows])
    return {"encoding": "WKB", "geometry_types": sorted({geometry.geom_type for geometry in geometries}),
            "crs": crs.to_json_dict(), "bbox": shapely.total_bounds(geometries).tolist()}


def arrow_schema(pa, geo):
    strings = (
        "record_id", "source_dataset_id", "source_file_name", "source_locator", "source_version",
        "source_record_id_status", "preprocessing_version", "sgis_code", "region_code_raw", "admin_dong_name",
        "reference_date_raw", "region_code_system", "region_code_version", "region_status", "source_crs",
        "geometry_type", "geometry_status", "reference_csv_name", "reference_name_status", "quality_status",
    )
    return pa.schema([
        *(pa.field(field, pa.string(), nullable=False) for field in strings),
        pa.field("source_record_id", pa.string()),
        pa.field("source_row_number", pa.int64(), nullable=False),
        pa.field("reference_date", pa.date32(), nullable=False),
        pa.field("geometry", pa.binary(), nullable=False),
        pa.field("geometry_source", pa.binary(), nullable=False),
    ], metadata={b"geo": json_text(geo).encode()})


def quality_report(rows, events, expected, candidates, reference):
    counters = Counter(item["disposition"] for item in events)
    accepted_codes = {row["sgis_code"] for row in rows}
    if not rows or len(rows) != len(accepted_codes) or len(rows) != len({row["record_id"] for row in rows}):
        raise ValueError("정상 경계가 없거나 코드·정제 식별자가 중복됐습니다.")
    if len(rows) + sum(counters.values()) != expected:
        raise ValueError("원본 도형과 정상·중복·격리·범위 외 건수 대사 실패")
    names = Counter(row["reference_name_status"] for row in rows)
    return {
        "input_geometry_count": expected, "input_attribute_count": expected,
        "accepted": len(rows), "duplicate_excluded": counters["DUPLICATE"], "rejected": counters["REJECTED"],
        "out_of_scope": counters["OUT_OF_SCOPE"], "reconciliation_difference": 0, "accepted_duplicate_codes": 0,
        "accepted_invalid_geometry_count": 0, "quality_status": dict(Counter(row["quality_status"] for row in rows)),
        "reference_name_status": dict(names), "reference_only_codes": sorted(reference.keys() - candidates.keys()),
        "boundary_only_codes": sorted(candidates.keys() - reference.keys()),
        "name_conflict_codes": [row["sgis_code"] for row in rows if row["reference_name_status"] == "CONFLICT"],
        "reason_counts": dict(Counter(item["reason"] for item in events)),
        "geometry_types": dict(Counter(row["geometry_type"] for row in rows)),
    }


def schema_report(schema, geo):
    source_fields = {
        "sgis_code": "DBF.ADM_CD (8자리 문자열)", "region_code_raw": "DBF.ADM_CD 원문",
        "admin_dong_name": "DBF.ADM_NM (NFC·앞뒤 공백 정리)",
        "reference_date_raw": "DBF.BASE_DATE 원문", "reference_date": "DBF.BASE_DATE (date32)",
        "geometry_source": "SHP 도형과 PRJ 원천 CRS (WKB)", "geometry": "SHP 도형을 WGS84 경도·위도로 변환 (WKB)",
        "source_row_number": "원천 DBF·SHP의 대응 객체 순서 (1부터 시작)",
        "source_record_id": "별도 공식 경계 객체 ID 미제공. 코드와 판본은 다른 열에 기록",
        "source_locator": "ZIP의 DBF·SHP 멤버와 객체 번호",
        "record_id": "데이터셋 ID + 기준일 + SGIS 코드의 SHA-256",
        "reference_name_status": "대조 CSV와 서울 SGIS 코드별 명칭 대조 결과",
    }
    return {"dataset": DATASET, "columns": [
        {"name": field.name, "type": str(field.type), "nullable": field.nullable, "source": source_fields.get(field.name)}
        for field in schema], "geo": geo}


def run(source, reference_file, output, reference_date, pa, pq, shapefile, shapely, pyproj):
    source_hash, reference_hash = file_hash(source), file_hash(reference_file)
    metadata = {
        "dataset": DATASET, "preprocessing_version": VERSION, "source_provider": "통계지리정보서비스(SGIS)",
        "rule_document": "escape_home_preprocessing_final_v1.2.md", "reference_date": reference_date.isoformat(),
        "implementation_sha256": file_hash(Path(__file__)), "source_file": source.name, "source_sha256": source_hash,
        "reference_csv": reference_file.name, "reference_csv_sha256": reference_hash,
        "runtime": {"python": sys.version.split()[0], "pyarrow": pa.__version__, "pyshp": shapefile.__version__,
                    "shapely": shapely.__version__, "geos": shapely.geos_version_string,
                    "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str},
    }
    run_id = hashlib.sha256(json_text(metadata).encode()).hexdigest()
    result = output / run_id
    if result.exists():
        raise FileExistsError(f"같은 실행의 결과 경로가 이미 있습니다: {result}")
    members, parts = read_archive(source)
    encoding = encoding_from_cpg(parts[".cpg"])
    reference = load_reference(reference_file)
    records, events, count, source_crs, target_crs = read_boundaries(
        parts, members, encoding, reference_date, shapefile, shapely, pyproj,
    )
    rows = resolve_rows(records, events, reference, source, source_hash, source_crs, reference_date, reference_file)
    report = quality_report(rows, events, count, records, reference)
    geo = {"version": "1.1.0", "primary_column": "geometry", "columns": {
        "geometry": geo_column(rows, "geometry", target_crs, shapely),
        "geometry_source": geo_column(rows, "geometry_source", source_crs, shapely),
    }}
    schema = arrow_schema(pa, geo)
    table = pa.Table.from_pylist(rows, schema=schema)
    table.validate(full=True)
    if any(table[field.name].null_count for field in schema if not field.nullable):
        raise ValueError("정상 결과에서 필수값 NULL 발견")

    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".sgis-boundary-", dir=output) as work:
        staged = Path(work) / "result"
        (staged / "rejected").mkdir(parents=True)
        parquet = staged / f"{DATASET}_cleaned.parquet"
        with parquet.open("wb") as stream:
            pq.write_table(table, stream, compression="zstd")
        with parquet.open("rb") as stream, pq.ParquetFile(stream) as saved:
            if saved.metadata.num_rows != len(rows) or json.loads(saved.schema_arrow.metadata[b"geo"]) != geo:
                raise ValueError("GeoParquet 저장 후 행 수 또는 공간 메타데이터 검증 실패")
        rejected = [item for item in events if item["disposition"] == "REJECTED"]
        excluded = [item for item in events if item["disposition"] != "REJECTED"]
        for name, entries in (("rejected/rejected_records.jsonl", rejected), ("excluded_records.jsonl", excluded)):
            (staged / name).write_text("".join(json_text({**item, "source_file_name": source.name,
                                                        "source_version": source_hash}) + "\n" for item in entries),
                                       encoding="utf-8")
        write_json(staged / "validation_report.json", {**report, "run_id": run_id, "reference_date": reference_date.isoformat()})
        write_json(staged / "schema.json", schema_report(schema, geo))
        write_json(staged / "manifest.json", {**metadata, "run_id": run_id, "processed_at": datetime.now(timezone.utc).isoformat(),
                                               "source_members": members, "source_encoding": encoding,
                                               "source_crs_wkt": parts[".prj"].decode("utf-8-sig").strip(),
                                               "records": len(rows)})
        if source_hash != file_hash(source) or reference_hash != file_hash(reference_file):
            raise ValueError("처리 중 입력 ZIP 또는 대조 CSV가 변경됐습니다.")
        staged.rename(result)
    return result, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="SGIS 서울 행정동 경계 ZIP")
    parser.add_argument("--reference-csv", type=Path, default=DEFAULT_REFERENCE, help="동일 판본의 SGIS 행정동 대조 CSV")
    parser.add_argument("--reference-date", type=date.fromisoformat, default=REFERENCE_DATE, help="경계 기준일 YYYY-MM-DD")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="실행 결과 상위 폴더")
    args = parser.parse_args()
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
        import pyproj
        import shapefile
        import shapely
    except ImportError as error:
        parser.exit(1, f"공간 전처리 의존성을 설치하세요: pyarrow, pyshp, shapely, pyproj. ({error})\n")
    try:
        destination, report = run(args.input, args.reference_csv, args.output, args.reference_date,
                                  pa, pq, shapefile, shapely, pyproj)
    except (OSError, ValueError, LookupError, BadZipFile, csv.Error, shapefile.ShapefileException,
            pyproj.exceptions.ProjError, shapely.errors.ShapelyError, pa.ArrowException) as error:
        parser.exit(1, f"SGIS 서울 경계 전처리 실패: {error}\n")
    print(f"서울 행정동 경계 {report['accepted']:,}건 저장: {destination}")
    print(f"중복 제외 {report['duplicate_excluded']:,}건 / 격리 {report['rejected']:,}건 / 범위 외 {report['out_of_scope']:,}건")


if __name__ == "__main__":
    main()
