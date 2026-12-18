"""행안부 2026-10-30 기준 자료에서 수도권·서울 활성 행정동 CSV를 생성한다."""

import argparse
import csv
import re
from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory


STORAGE = Path(__file__).resolve().parents[1] / "storage"
RAW_DIR = STORAGE / "raw"
REGION_INTERIM = STORAGE / "interim"
SOURCE_NAME = "KIKcd_H.20261026"
DEFAULT_INPUT = RAW_DIR / "jscode20261026" / "jscode20261026" / SOURCE_NAME
AS_OF = date(2026, 10, 30)
MONTH = AS_OF.strftime("%Y%m")
REGIONS = {"11": "서울특별시", "28": "인천광역시", "41": "경기도"}
METRO_OUTPUT = REGION_INTERIM / f"행정안전부_수도권_행정동코드_{MONTH}.csv"
SEOUL_OUTPUT = REGION_INTERIM / f"행정안전부_서울특별시_행정동코드_{MONTH}.csv"
SOURCE_COLUMNS = ("행정동코드", "시도명", "시군구명", "읍면동명", "생성일자", "말소일자")
OUTPUT_COLUMNS = (*SOURCE_COLUMNS, "기준월", "기준일", "원본_파일")
# 공백으로 채운 CP949 고정폭 레코드의 바이트 범위다.
FIELD_SLICES = (slice(0, 10), slice(11, 42), slice(42, 73), slice(73, 104), slice(104, 112), slice(113, 121))


def fields(line, number):
    record = line.rstrip(b"\r\n")
    if len(record) != 300:
        raise ValueError(f"원본 {number:,}번째 줄의 고정폭 형식 오류")
    return tuple(record[section].decode("cp949").strip() for section in FIELD_SLICES)


def source_date(value):
    if not re.fullmatch(r"[0-9]{8}", value):
        raise ValueError(f"원본 일자 형식 오류 ({value})")
    return date.fromisoformat(value)


def select_rows(source):
    if source.name.casefold() != SOURCE_NAME.casefold():
        raise ValueError(f"{SOURCE_NAME} 원본 TXT를 지정하세요.")
    selected = {}
    excluded = Counter()
    with source.open("rb") as stream:
        if fields(next(stream, b""), 1) != SOURCE_COLUMNS:
            raise ValueError("행정동 원본 헤더 불일치")
        for number, line in enumerate(stream, 2):
            record = fields(line, number)
            code, province, district, locality, created, expired = record
            if not re.fullmatch(r"[0-9]{10}", code):
                raise ValueError(f"원본 {number:,}번째 줄의 행정동코드 형식 오류")
            if code[:2] not in REGIONS:
                continue
            if not district or not locality.endswith(("읍", "면", "동")):
                excluded["시도·시군구·출장소 등"] += 1
                continue
            if province != REGIONS[code[:2]]:
                raise ValueError(f"원본 {number:,}번째 줄의 시도명과 코드 불일치")
            if source_date(created) > AS_OF or (expired and source_date(expired) <= AS_OF):
                excluded["기준일 비활성"] += 1
                continue
            if code in selected:
                raise ValueError(f"원본 {number:,}번째 줄의 행정동코드 중복 ({code})")
            selected[code] = (*record, MONTH, AS_OF.isoformat(), source.name)
    if {code[:2] for code in selected} != REGIONS.keys():
        raise ValueError("서울·인천·경기 중 행정동이 없는 지역이 있습니다.")
    return [selected[code] for code in sorted(selected)], excluded


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(OUTPUT_COLUMNS)
        writer.writerows(rows)


def export(source, metro_output, seoul_output):
    for output in (metro_output, seoul_output):
        if output.resolve() == source.resolve() or (output.exists() and output.samefile(source)):
            raise ValueError("출력이 원본 파일과 같은 경로입니다.")
    metro, excluded = select_rows(source)
    seoul = [row for row in metro if row[0].startswith("11")]
    with TemporaryDirectory(prefix=".행정동코드_", dir=metro_output.parent) as directory:
        pending = Path(directory)
        metro_csv, seoul_csv = pending / metro_output.name, pending / seoul_output.name
        write_csv(metro_csv, metro)
        write_csv(seoul_csv, seoul)
        metro_csv.replace(metro_output)
        seoul_csv.replace(seoul_output)
    counts = Counter(row[1] for row in metro)
    print(f"수도권 {len(metro):,}행 ({', '.join(f'{region} {counts[region]:,}' for region in REGIONS.values())})")
    print(f"서울 {len(seoul):,}행 / 수도권 제외 {sum(excluded.values()):,}행")
    print(metro_output)
    print(seoul_output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help=f"압축을 푼 {SOURCE_NAME} 원본 경로")
    args = parser.parse_args()
    try:
        export(args.input, METRO_OUTPUT, SEOUL_OUTPUT)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"행정동코드 추출 실패 ({error})\n")


if __name__ == "__main__":
    main()
