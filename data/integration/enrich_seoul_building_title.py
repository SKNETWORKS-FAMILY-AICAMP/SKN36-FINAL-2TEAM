"""수도권 표제부 수량보강 정제본과 서울 기본개요 보강본을 대장 PK로 연결한다."""

import argparse
import csv
import json
import re
import sqlite3
from calendar import monthrange
from collections import Counter
from contextlib import closing
from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from data.integration.enrich_rent import TITLE as DEFAULT_TITLE, csv_rows
from data.integration.enrich_seoul_building_basic import (
    AUDIT,
    BUILDING_KINDS,
    DEFAULT_OUTPUT as DEFAULT_BASIC,
    OUTPUT_COLUMNS as BASIC_INPUT_COLUMNS,
)
from data.preprocessing.preprocess_seoul_building_basic import ORIGINAL_ROW, SNAPSHOT
from data.preprocessing.subset_building_data import DATASETS, KIND, NON_HOUSING, PK


STORAGE = Path(__file__).resolve().parents[1] / "storage"
BUILDING_PROCESSED = STORAGE / "processed"
DEFAULT_OUTPUT = BUILDING_PROCESSED / f"서울특별시_건축물대장_표제부_{SNAPSHOT}_정제.csv"
QUANTITY_COLUMNS = ("세대_수(세대)", "가구_수(가구)", "호_수(호)")
TITLE_FIELDS = (*DATASETS["title"].kept, ORIGINAL_ROW)
TITLE_INPUT_COLUMNS = (*TITLE_FIELDS, "주거_조회_상태", *QUANTITY_COLUMNS)
PARKING_COLUMNS = DATASETS["title"].kept[-4:]
TITLE_OUTPUT_COLUMNS = (*TITLE_FIELDS, *QUANTITY_COLUMNS, "표제부_입력_파일")
BASIC_COLUMNS = tuple(column for column in BASIC_INPUT_COLUMNS if column not in {PK, AUDIT})
BASIC_OUTPUT_COLUMNS = tuple(
    f"기본개요_{column}" if column in {"원본_파일", ORIGINAL_ROW} else column
    for column in BASIC_COLUMNS
)
DERIVED_COLUMNS = (
    "approval_date", "approval_year", "approval_month", "approval_precision", "승인일_상태",
    "building_role", "housing_type", "housing_subtype", "주택유형_대분류", "주택유형_상태",
    "floor_count", "floors_below_ground", "building_area_m2", "total_area_m2",
    "parking_count", "주차대수_상태", "household_count", "family_count", "unit_count",
)
OUTPUT_COLUMNS = (*TITLE_OUTPUT_COLUMNS, *BASIC_OUTPUT_COLUMNS, *DERIVED_COLUMNS)
UINT = re.compile(r"[0-9]+")
AREA = re.compile(r"[0-9]+(?:\.[0-9]+)?")
SEOUL_DISTRICT = re.compile(r"11[0-9]{3}")
SNAPSHOT_YEAR, SNAPSHOT_MONTH = int(SNAPSHOT[:4]), int(SNAPSHOT[4:])
APPROVAL_LIMIT = date(SNAPSHOT_YEAR, SNAPSHOT_MONTH, monthrange(SNAPSHOT_YEAR, SNAPSHOT_MONTH)[1])

# 공식 상위 용도와 명시적으로 확인되는 세부 유형만 서비스 분류로 연결한다.
USE_GROUPS = {"01": "단독주택", "01000": "단독주택", "02": "공동주택", "02000": "공동주택",
              "14": "업무시설", "14000": "업무시설"}
USE_DETAILS = {
    "아파트": ("공동주택", "APARTMENT", "APARTMENT"),
    "연립": ("공동주택", "MULTI_FAMILY", "ROW_HOUSE"),
    "연립주택": ("공동주택", "MULTI_FAMILY", "ROW_HOUSE"),
    "다세대": ("공동주택", "MULTI_FAMILY", "MULTI_HOUSE"),
    "다세대주택": ("공동주택", "MULTI_FAMILY", "MULTI_HOUSE"),
    "다가구": ("단독주택", "DETACHED", "MULTI_HOUSEHOLD"),
    "다가구주택": ("단독주택", "DETACHED", "MULTI_HOUSEHOLD"),
    "다가구용단독주택": ("단독주택", "DETACHED", "MULTI_HOUSEHOLD"),
    "기숙사": ("공동주택", "OTHER", ""),
    "다중주택": ("단독주택", "OTHER", ""),
    "공관": ("단독주택", "OTHER", ""),
    "오피스텔": ("업무시설", "OFFICETEL", "OFFICETEL"),
}
NONRESIDENTIAL = NON_HOUSING | {
    "제1종근린생활시설", "제2종근린생활시설", "근린생활시설", "숙박시설",
    "점포", "사무소", "사무실", "공공업무시설", "일반업무시설",
}


def approval_fields(value):
    value = value.strip()
    if not value:
        return "", "", "", "", "결측"
    if not re.fullmatch(r"[0-9]{4}(?:[0-9]{2}){0,2}", value):
        return "", "", "", "", "형식 오류"
    year = int(value[:4])
    if not 1900 <= year <= APPROVAL_LIMIT.year:
        return "", "", "", "", "연도 범위 오류"
    month = int(value[4:6] or "0")
    day = int(value[6:8] or "0")
    if month == 0 and day == 0:
        return "", year, "", "YEAR", "정상"
    try:
        first = date(year, month, 1)
        precise = date(year, month, day) if day else None
    except ValueError:
        return "", year, "", "YEAR", "불가능 날짜"
    if (precise or first) > APPROVAL_LIMIT:
        return "", year, "", "YEAR", "기준월 이후"
    return precise.isoformat() if precise else "", year, first.isoformat()[:7], "DAY" if precise else "MONTH", "정상"


def housing_fields(row):
    main_code = row["주_용도_코드"].strip()
    main_name = re.sub(r"\s+", "", row["주_용도_코드_명"])
    other = re.sub(r"\s+", "", row["기타_용도"])
    tokens = set(re.split(r"[,;/·()\[\]＋+]+|및", other)) - {""}
    main_detail = USE_DETAILS.get(main_name)
    main_group = main_detail[0] if main_detail else main_name
    main_group = main_group if main_group in USE_GROUPS.values() else ""
    code_group = USE_GROUPS.get(main_code, "")
    group = code_group or main_group
    if code_group and main_name and main_group != code_group:
        return "", "", "", "주용도 코드·명칭 충돌"
    if group and main_code and main_code not in USE_GROUPS:
        return "", "", "", "주용도 코드·명칭 충돌"
    details = {USE_DETAILS[token] for token in tokens | {main_name} if token in USE_DETAILS}
    other_groups = tokens & set(USE_GROUPS.values())
    other_groups.update(detail[0] for detail in details)
    if len(details) > 1 or (group and other_groups - {group}) or (not group and other_groups):
        return "", "", "", "용도 충돌 또는 주용도 불명"
    if details:
        _, housing_type, subtype = details.pop()
        return housing_type, subtype, group, "세부 확인"
    if group in {"단독주택", "공동주택"}:
        if tokens & NONRESIDENTIAL and not tokens & {group, "주택"}:
            return "", "", "", "주용도·기타용도 충돌"
        housing_type = "DETACHED" if group == "단독주택" else ""
        return housing_type, "", group, "대분류 확인"
    if group == "업무시설" or main_name in NONRESIDENTIAL:
        return "OTHER", "", group, "공식 주용도 확인"
    return "", "", "", "용도 불명"


def nonnegative_integer(value):
    value = value.strip()
    return int(value) if UINT.fullmatch(value) else ""


def positive_area(value):
    value = value.strip()
    return value if AREA.fullmatch(value) and Decimal(value) > 0 else ""


def derive_fields(row):
    parking_parts = [nonnegative_integer(row[column]) for column in PARKING_COLUMNS]
    if "" not in parking_parts:
        parking, parking_status = sum(parking_parts), "4개 성분 확인"
    else:
        parking = ""
        parking_status = (
            "성분 오류" if any(part == "" and row[column].strip() for part, column in zip(parking_parts, PARKING_COLUMNS))
            else "성분 결측"
        )
    return (
        *approval_fields(row["사용승인_일"]),
        {"0": "MAIN", "1": "ANNEX"}.get(row["주_부속_구분_코드"].strip(), ""),
        *housing_fields(row),
        nonnegative_integer(row["지상_층_수"]), nonnegative_integer(row["지하_층_수"]),
        positive_area(row["건축_면적(㎡)"]), positive_area(row["연면적(㎡)"]),
        parking, parking_status,
        *(nonnegative_integer(row[column]) for column in QUANTITY_COLUMNS),
    )


def index_basic(db, source, counts):
    db.execute("CREATE TABLE basic (pk TEXT PRIMARY KEY, payload TEXT) WITHOUT ROWID")

    def records():
        for number, row in csv_rows(source, BASIC_INPUT_COLUMNS):
            pk, kind = row[PK].strip(), row[KIND].strip()
            if (not pk or kind not in BUILDING_KINDS | {"1"} or row["기준월"] != SNAPSHOT
                    or not SEOUL_DISTRICT.fullmatch(row["시군구_코드"].strip())
                    or not re.fullmatch(r"[1-9][0-9]*", row[ORIGINAL_ROW].strip())):
                raise ValueError(f"{source.name} {number:,}행 서울 코드·기준월·대장 키 또는 원본 행 오류")
            if kind == "1":
                counts["총괄 기본개요"] += 1
                yield pk, None
                continue
            counts["서울 건물동 기본개요"] += 1
            yield pk, json.dumps([row[column] for column in BASIC_COLUMNS], ensure_ascii=False)

    try:
        with db, closing(records()) as rows:
            db.executemany("INSERT INTO basic VALUES (?, ?)", rows)
    except sqlite3.IntegrityError as error:
        raise ValueError(f"{source.name}에 중복 대장 PK가 있습니다.") from error
    if not counts["서울 건물동 기본개요"]:
        raise ValueError(f"{source.name}에 서울 건물동 기본개요가 없습니다.")


def write_titles(db, writer, source, counts):
    seen = set()
    lookup = db.cursor()
    for number, row in csv_rows(source, TITLE_INPUT_COLUMNS):
        counts["수도권 표제부 입력"] += 1
        if number % 500_000 == 0:
            print(f"표제부 {number:,}행 확인, 서울 {len(seen):,}행 연결", flush=True)
        pk = row[PK].strip()
        if not pk:
            raise ValueError(f"{source.name} {number:,}행 대장 PK 공란")
        match = lookup.execute("SELECT payload FROM basic WHERE pk = ?", (pk,)).fetchone()
        if match is None or match[0] is None:
            continue
        if pk in seen:
            raise ValueError(f"{source.name} {number:,}행 서울 대상 대장 PK 중복: {pk}")
        original = row[ORIGINAL_ROW].strip()
        if not re.fullmatch(r"[1-9][0-9]*", original):
            raise ValueError(f"{source.name} {number:,}행 서울 대상 원본_행 오류")
        seen.add(pk)
        writer.writerow((
            *(row[column] for column in TITLE_FIELDS), *(row[column] for column in QUANTITY_COLUMNS),
            source.name, *json.loads(match[0]), *derive_fields(row),
        ))
    counts["서울 표제부 저장"] = len(seen)
    if not seen:
        raise ValueError("대장 PK로 연결된 서울 표제부가 없습니다.")


def export(title, basic, output):
    for source in (title, basic):
        if not source.is_file():
            raise FileNotFoundError(source)
        if output.resolve() == source.resolve() or (output.exists() and output.samefile(source)):
            raise ValueError(f"입력 파일과 같은 위치에 저장할 수 없습니다: {source}")
    output.parent.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    try:
        with TemporaryDirectory(prefix="seoul-title-", dir=output.parent) as work:
            with closing(sqlite3.connect(Path(work) / "basic.sqlite")) as db:
                print("서울 기본개요 보강본 대장 PK 확인", flush=True)
                index_basic(db, basic, counts)
                print("수도권 표제부에서 서울 건물동 연결", flush=True)
                with NamedTemporaryFile(
                    mode="w", encoding="utf-8-sig", newline="", dir=work, suffix=".csv", delete=False,
                ) as pending:
                    writer = csv.writer(pending)
                    writer.writerow(OUTPUT_COLUMNS)
                    write_titles(db, writer, title, counts)
            Path(pending.name).replace(output)
    except csv.Error as error:
        raise ValueError(f"입력 CSV 형식 오류: {error}") from error
    print(f"서울 표제부 {counts['서울 표제부 저장']:,}행 저장: {output}")
    unmatched = counts["서울 건물동 기본개요"] - counts["서울 표제부 저장"]
    print(f"표제부가 연결되지 않은 서울 건물동 기본개요 {unmatched:,}행, 총괄 기본개요 제외 {counts['총괄 기본개요']:,}행")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--title", type=Path, default=DEFAULT_TITLE, help="수도권 표제부 수량보강 정제 CSV")
    parser.add_argument("--basic", type=Path, default=DEFAULT_BASIC, help="서울 기본개요 보강 CSV")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="서울 표제부 정제 CSV 저장 경로")
    args = parser.parse_args()
    try:
        export(args.title, args.basic, args.output)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"서울 표제부 정제 실패: {error}\n")


if __name__ == "__main__":
    main()
