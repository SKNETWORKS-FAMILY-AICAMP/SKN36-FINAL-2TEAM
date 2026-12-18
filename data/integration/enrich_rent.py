"""월별 수도권 전월세 원본에서 서울특별시를 추출하고 참조값을 보강한다."""

import argparse
import csv
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

STORAGE = Path(__file__).resolve().parents[1] / "storage"
BUILDING_INTERIM = STORAGE / "interim"
RAW_DIR = STORAGE / "raw"
RENT_INTERIM = STORAGE / "interim"
RENT_RAW = RAW_DIR / "전월세_실거래가"
RAW = RENT_RAW
FILE_NAME = re.compile(r"수도권_전월세_실거래가_([0-9]{6})\.csv")
BUILDING_SNAPSHOT = "202610"
LEGAL = RAW_DIR / "국토교통부_전국 법정동_20260630.csv"
BASIC = BUILDING_INTERIM / "수도권_건축물대장_기본개요_202610_정제.csv"
TITLE = BUILDING_INTERIM / "수도권_건축물대장_표제부_202610_수량보강_정제.csv"
OUTPUT_DIR = RENT_INTERIM
CITY, YEAR, NAME = "보강_시군구명", "보강_대장_사용승인연도", "보강_내비_참고건물명"
EXTRA = ("원본_행", CITY, YEAR, NAME, "보강_판정_JSON")
PK = "관리_건축물대장_PK"
OFFICE = "오피스텔"
SOURCE_FIELDS = (
    "계약년월", "LAWD_CD", "주택유형", "sggCd", "sggNm", "umdNm", "aptNm",
    "mhouseNm", "offiNm", "houseType", "jibun", "buildYear", "floor",
    "excluUseAr", "totalFloorAr", "dealYear", "dealMonth", "dealDay", "deposit",
    "monthlyRent", "contractTerm", "contractType", "useRRRight", "preDeposit",
    "preMonthlyRent", "기타필드_JSON",
)
PARCEL = re.compile(r"(산\s*)?([0-9]{1,4})(?:\s*-\s*([0-9]{1,4}))?")


def normalized(value):
    return " ".join(unicodedata.normalize("NFC", value).split())


def legal_lookup(path):
    names = defaultdict(set)
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        required = {"법정동코드", "읍면동명", "리명"}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError("법정동 원본에 필요한 코드·지역명 열이 없습니다.")
        for row in reader:
            code, locality, village = [normalized(row[key] or "") for key in
                                       ("법정동코드", "읍면동명", "리명")]
            if not re.fullmatch(r"[0-9]{10}", code) or code in seen:
                raise ValueError("법정동 원본에 잘못되거나 중복된 코드가 있습니다.")
            seen.add(code)
            if code[:2] not in {"11", "28", "41"} or not locality:
                continue
            if village:
                names[code[:5], village].add(code)
                names[code[:5], f"{locality} {village}"].add(code)
            else:
                names[code[:5], locality].add(code)
    return names


def parcel_key(legal_code, value):
    match = PARCEL.fullmatch(value)
    if not legal_code or not match or int(match[2]) == 0:
        return None
    land_code = "1" if match[1] else "0"
    return f"{legal_code}{land_code}{match[2].zfill(4)}{(match[3] or '0').zfill(4)}"


def csv_rows(path, required, *, exact=False):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        header = tuple(reader.fieldnames or ())
        if (
            len(set(header)) != len(header) or not set(required) <= set(header)
            or (exact and header != required)
        ):
            raise ValueError(f"{path.name} 헤더 불일치")
        for number, row in enumerate(reader, 1):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{path.name} {number:,}행 열 수 불일치")
            yield number, row


def name_key(value):
    return "".join(normalized(value).split()).casefold()


def missing(column, value):
    return not value.strip() or (column == "mhouseNm" and value.strip() == "-")


def unique(values):
    return next(iter(values)) if len(values) == 1 else None


def trade_parcel(row, legal_names):
    district = row["sggCd"].strip()
    if district != row["LAWD_CD"].strip():
        return ""
    legal = unique(legal_names.get((district, normalized(row["umdNm"])), ()))
    return parcel_key(legal, normalized(row["jibun"])) or ""


def approval_year(raw, trade):
    value = raw.strip()
    if not re.fullmatch(r"[0-9]{4}(?:[0-9]{4})?", value):
        return ""
    year = int(value[:4])
    try:
        contract = date(*(int(trade[key]) for key in ("dealYear", "dealMonth", "dealDay")))
        if len(value) == 8 and date(year, int(value[4:6]), int(value[6:])) > contract:
            return ""
    except ValueError:
        return ""
    return value[:4] if 1900 <= year <= contract.year else ""


def registry_candidates(wanted):
    addresses = defaultdict(list)
    basic_counts = Counter()
    basic_fields = (PK, "대장_종류_코드", "결합_지번키", "건물_명", "원본_행")
    if not wanted:
        return {}, {}, {}, {}
    for _, row in csv_rows(BASIC, basic_fields):
        pk = row[PK].strip()
        basic_counts[pk] += 1
        if not pk or row["대장_종류_코드"].strip() not in {"2", "3"}:
            continue
        parcel = row["결합_지번키"].strip()
        if parcel in wanted:
            key = parcel, name_key(row["건물_명"])
            addresses[key].append((pk, row["원본_행"]))

    ids = {pk for entries in addresses.values() for pk, _ in entries}
    titles = defaultdict(list)
    title_counts = Counter()
    fields = (PK, "주_부속_구분_코드", "주_용도_코드_명", "기타_용도", "사용승인_일", "원본_행")
    if ids:
        for _, row in csv_rows(TITLE, fields):
            pk = row[PK].strip()
            if pk not in ids:
                continue
            title_counts[pk] += 1
            if row["주_부속_구분_코드"].strip() == "0" and (
                OFFICE in row["주_용도_코드_명"] or OFFICE in row["기타_용도"]
            ):
                titles[pk].append((row["사용승인_일"], row["원본_행"]))
    return addresses, titles, basic_counts, title_counts


def city_values():
    cities = defaultdict(set)
    for _, row in csv_rows(LEGAL, ("법정동코드", "시군구명")):
        code, city = row["법정동코드"].strip(), normalized(row["시군구명"])
        if code[:2] in {"11", "28", "41"} and re.fullmatch(r"[0-9]{10}", code) and city:
            cities[code[:5]].add(city)
    return cities


def enrich_row(row, number, cities, legal_names, registry, *, building_snapshot_available=True):
    addresses, titles, basic_counts, title_counts = registry
    data = dict.fromkeys(EXTRA, "")
    data["원본_행"] = number
    decisions = {}
    office = row["주택유형"] == OFFICE
    parcel = trade_parcel(row, legal_names) if office else ""

    for column in SOURCE_FIELDS:
        if not missing(column, row[column]):
            continue
        status, reason = "보완불가", "해당 유형 미제공 또는 개별 거래를 복원할 원천 없음"
        evidence = {}
        if column == "sggNm":
            code = row["sggCd"].strip()
            city = unique(cities.get(code, ())) if code == row["LAWD_CD"].strip() else None
            status, reason = "진위불명", "시군구코드 불일치 또는 공식 시군구명 미확정"
            if city:
                data[CITY] = city
                status, reason = "보완", "시군구코드의 공식 명칭 유일"
                evidence = {"파일": LEGAL.name, "시군구코드": code}
        elif column == "buildYear" and office:
            name = name_key(row["offiNm"])
            candidates = [
                (pk, basic_row, raw_year, title_row)
                for pk, basic_row in addresses.get((parcel, name), ())
                for raw_year, title_row in titles.get(pk, ())
            ] if name and name != "-" else []
            match = unique(candidates)
            status = "진위불명"
            reason = ("대장 연결·사용승인 시점 미확정" if building_snapshot_available
                      else "거래월과 같은 월의 건축물대장 참조본 없음")
            if match:
                pk, basic_row, raw_year, title_row = match
                year = approval_year(raw_year, row)
                if basic_counts[pk] == title_counts[pk] == 1 and year:
                    data[YEAR] = year
                    status, reason = "보완", "동일 지번·건물명의 주건축물 사용승인연도"
                    evidence = {
                        "대장_PK": pk, "지번키": parcel, "기본개요": BASIC.name,
                        "기본개요_원본_행": basic_row, "표제부": TITLE.name,
                        "표제부_원본_행": title_row, "사용승인_원문": raw_year,
                    }
        elif column == "offiNm" and office:
            status, reason = "진위불명", "서울 오피스텔에 적용할 내비 참고명 보강 규칙 없음"
        elif (column == "jibun" and office) or (column == "mhouseNm" and row["주택유형"] == "연립·다세대"):
            status, reason = "진위불명", "참조 주소·이름만으로 개별 계약의 원본 값 확정 불가"

        decisions[column] = {"판정": status, "사유": reason, **evidence}

    data["보강_판정_JSON"] = json.dumps(decisions, ensure_ascii=False)
    return {**row, **data}, decisions


def select_inputs(argument):
    if argument == "all":
        paths = sorted(path for path in RAW.iterdir() if path.is_file() and FILE_NAME.fullmatch(path.name))
        if not paths:
            raise ValueError(f"월별 완성본이 없습니다 ({RAW})")
    else:
        path = Path(argument)
        if path.parent == Path(".") and not path.is_file():
            path = RAW / path
        paths = [path]
    selected = []
    for path in paths:
        match = FILE_NAME.fullmatch(path.name)
        if match is None:
            raise ValueError(f"월별 완성본 파일명이 아닙니다 ({path.name})")
        month = match[1]
        date(int(month[:4]), int(month[4:]), 1)
        selected.append((path, month))
    return selected


def run(source, month):
    output = OUTPUT_DIR / f"서울특별시_전월세_실거래가_{month}_보강.csv"
    building_snapshot_available = month == BUILDING_SNAPSHOT
    inputs = (source, LEGAL, BASIC, TITLE) if building_snapshot_available else (source, LEGAL)
    for path in inputs:
        if not path.is_file():
            raise FileNotFoundError(path)
        if output.resolve() == path.resolve() or (output.exists() and output.samefile(path)):
            raise ValueError("출력 경로가 원천 파일과 같습니다.")
    rows = []
    scanned = 0
    for scanned, row in csv_rows(source, SOURCE_FIELDS, exact=True):
        district = row["sggCd"].strip()
        if row["계약년월"].strip() != month:
            raise ValueError(f"{source.name} {scanned:,}행 계약년월 불일치")
        if not re.fullmatch(r"[0-9]{5}", district) or district != row["LAWD_CD"].strip():
            raise ValueError(f"{source.name} {scanned:,}행 시군구 코드 누락·불일치")
        if district.startswith("11"):
            rows.append((scanned, row))
    if not scanned:
        raise ValueError(f"{source.name}에 거래 행이 없습니다.")
    cities, legal_names = city_values(), legal_lookup(LEGAL)
    year_parcels = {
        trade_parcel(row, legal_names) for _, row in rows
        if building_snapshot_available and row["주택유형"] == OFFICE and missing("buildYear", row["buildYear"])
    } - {""}
    registry = registry_candidates(year_parcels)
    counts = Counter()
    temporary = None
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=output.parent, delete=False) as stream:
            temporary = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=(*SOURCE_FIELDS, *EXTRA))
            writer.writeheader()
            for number, row in rows:
                result, decisions = enrich_row(
                    row, number, cities, legal_names, registry,
                    building_snapshot_available=building_snapshot_available,
                )
                writer.writerow(result)
                counts.update((column, item["판정"]) for column, item in decisions.items())
        temporary.replace(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"수도권 {scanned:,}행 중 서울특별시 {len(rows):,}행 보강·저장 ({output})")
    for (column, status), count in sorted(counts.items()):
        print(f"{column} {status} {count:,}건")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", metavar="all|파일명", help="all 또는 수도권_전월세_실거래가_YYYYMM.csv")
    args = parser.parse_args()
    try:
        for source, month in select_inputs(args.input):
            print(f"{month} {source.name} 보강 시작", flush=True)
            run(source, month)
    except (OSError, ValueError, csv.Error) as error:
        parser.exit(1, f"보강 실패 ({error})\n")


if __name__ == "__main__":
    main()
