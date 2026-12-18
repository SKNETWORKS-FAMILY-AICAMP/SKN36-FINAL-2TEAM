"""서울 기본개요 정제본에 검증된 대장·주소 참조값을 보강한다."""

import argparse
import csv
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import BadZipFile

from data.integration.enrich_rent import csv_rows, normalized
from data.preprocessing.preprocess_seoul_building_basic import (
    BASIC, DEFAULT_LEGAL, DEFAULT_OUTPUT as DEFAULT_INPUT, DEFAULT_RAW,
    LEGAL_KEY, ORIGINAL_ROW, OUTPUT_COLUMNS as INPUT_COLUMNS, PARCEL_KEY,
    RAW_COLUMNS, ROAD_FIELDS, SNAPSHOT, SPECIAL_ADDRESS, road_key,
)
from data.preprocessing.subset_building_data import ANNEX, DATASETS, KIND, LOT, PARENT, PK, PROGRESS_INTERVAL, Geography, parse_row, zip_rows


STORAGE = Path(__file__).resolve().parents[1] / "storage"
BUILDING_PROCESSED = STORAGE / "processed"
RAW_DIR = STORAGE / "raw"
DEFAULT_TITLE = RAW_DIR / "국토교통부_건축물대장_표제부+(2026년+10월).zip"
DEFAULT_ANNEX = RAW_DIR / "국토교통부_건축물대장_부속지번+(2026년+10월).zip"
DEFAULT_NAV = RAW_DIR / "202610_내비게이션용DB_수도권"
DEFAULT_OUTPUT = BUILDING_PROCESSED / (f"서울특별시_건축물대장_기본개요_{SNAPSHOT}_보강.csv")
ROAD, ROAD_KEY, NAME = "도로명_대지_위치", "도로명주소_키", "건물_명"
BUILDING, ADMIN, LINK_STATE = "건물관리번호", "행정동코드", "건물_행정동_연결_상태"
ADDITIONS = {
    PARENT: "보강_상위대장_PK", NAME: "보강_건물명", ROAD: "보강_도로명주소",
    ROAD_KEY: "보강_도로명주소_키", LEGAL_KEY: "보강_법정동코드", PARCEL_KEY: "보강_지번키",
}
AUDIT = "보강_판정_JSON"
OUTPUT_COLUMNS = (*INPUT_COLUMNS, *ADDITIONS.values(), AUDIT)
TITLE = DATASETS["title"]
BUILDING_KINDS = {"2", "3"}
BUILDING_ID = re.compile(r"[0-9]{25}")
ADMIN_ID = re.compile(r"11[0-9]{8}")
CONFLICT = "기존 키와 재계산 결과 불일치"


def absent(value):
    return not value.strip()


def missing_value(value):
    return value.strip() in {"", "-"}


def active_codes(path):
    if path is None:
        return set()
    codes = set()
    for number, row in csv_rows(path, ("행정동코드", "기준월")):
        code = row["행정동코드"].strip()
        if not ADMIN_ID.fullmatch(code) or row["기준월"].strip() != SNAPSHOT or code in codes:
            raise ValueError(f"{path.name} {number:,}행의 서울 행정동코드·기준월·중복 오류")
        codes.add(code)
    if not codes:
        raise ValueError(f"{path.name}에 활성 서울 행정동코드가 없습니다.")
    return codes


def registry_keys(row, geography):
    legal = geography.legal_dong(row)
    if row["법정동키_상태"] == CONFLICT or (row[LEGAL_KEY] and row[LEGAL_KEY] != legal):
        legal = ""
    parcel = geography.parcel(row) if legal else ""
    if row["지번키_상태"] == CONFLICT or (row[PARCEL_KEY] and row[PARCEL_KEY] != parcel):
        parcel = ""
    return legal, parcel


def input_records(path, raw_name):
    previous = 0
    for line, row in csv_rows(path, INPUT_COLUMNS, exact=True):
        pk, kind = row[PK], row[KIND]
        number = row[ORIGINAL_ROW]
        if (
            not re.fullmatch(r"11[0-9]{3}", row[LOT[0]].strip())
            or row["기준월"] != SNAPSHOT or row["원본_파일"] != raw_name
            or not pk or pk != pk.strip() or kind not in {"1", "2", "3"}
            or not re.fullmatch(r"[1-9][0-9]*", number) or int(number) <= previous
        ):
            raise ValueError(f"{path.name} {line:,}행의 서울 코드·기준월·대장 PK·원본_행 오류")
        previous = int(number)
        yield row


def reference_rows(path, dataset, ids):
    if not ids:
        return
    for number, raw in zip_rows(path, dataset):
        if number % PROGRESS_INTERVAL == 0:
            print(f"{dataset.name} 원본 {number:,}행 확인", flush=True)
        if raw.partition(b"|")[0].strip() in ids:
            row, reason = parse_row(raw, dataset)
            if row is None:
                raise ValueError(f"{path.name} 원본 {number:,}행 오류 ({reason})")
            yield number, row


def input_index(db, source, raw_name, geography):
    titles, annexes = set(), set()
    for row in input_records(source, raw_name):
        pk, kind = row[PK], row[KIND]
        _, parcel = registry_keys(row, geography)
        yield pk, kind, parcel, row[ROAD_KEY]
        if kind in BUILDING_KINDS:
            if missing_value(row[NAME]) or missing_value(row[ROAD]) or absent(row[ROAD_KEY]):
                titles.add(pk.encode("utf-8"))
            if parcel:
                annexes.add(pk.encode("utf-8"))
    db.executemany("INSERT INTO title_target VALUES (?)", ((pk,) for pk in titles))
    db.executemany("INSERT INTO annex_target VALUES (?)", ((pk,) for pk in annexes))


def address_components(row):
    return {field: row[field].strip() for field in ROAD_FIELDS}


def title_entries(db, path, geography):
    ids = {pk for (pk,) in db.execute("SELECT pk FROM title_target")}
    for number, row in reference_rows(path, TITLE, ids):
        key, _ = road_key(row)
        yield (
            row[PK], number, row[KIND], geography.parcel(row), row[NAME].strip(),
            row[ROAD].strip(), key, json.dumps(address_components(row), ensure_ascii=False),
        )


def annex_entries(db, path, geography):
    ids = {pk for (pk,) in db.execute("SELECT pk FROM annex_target")}
    for number, row in reference_rows(path, ANNEX, ids):
        primary, related = geography.parcel(row), geography.parcel(row, "부속_")
        if primary and related.startswith("11") and primary != related:
            yield row[PK], primary, related, number


def fields_at(row, indexes):
    return [row[index].decode("cp949").strip() for index in indexes]


def nav_rows(path, width):
    with path.open("rb") as stream:
        for number, raw in enumerate(stream, 1):
            row = raw.rstrip(b"\r\n").split(b"|")
            if len(row) != width:
                raise ValueError(f"{path.name} {number:,}행의 열 수 불일치")
            yield row


def nav_road(row, indexes):
    return dict(zip(ROAD_FIELDS, fields_at(row, indexes)))


def buildings(path):
    for number, row in enumerate(nav_rows(path, 33), 1):
        bid, province, district, street, admin = fields_at(row, (10, 1, 2, 5, 13))
        if not BUILDING_ID.fullmatch(bid):
            continue
        parts = nav_road(row, (4, 6, 7, 8))
        road, _ = road_key(parts)
        address = ""
        if road and province == "서울특별시" and district and street:
            _, level, main, sub = road.split(":")
            address = f"{province} {district} {street} "
            address += ("지하" if level == "1" else "") + main + (f"-{sub}" if sub != "0" else "")
        # 서울 아닌 주소도 후보 불일치 검출에 쓰기 위해 번호는 보존한다.
        yield bid, number, road, admin, address, province


def parcels(path, geography):
    for number, row in enumerate(nav_rows(path, 20), 1):
        legal, land, main, sub, bid = fields_at(row, (0, 5, 6, 7, 18))
        code = geography.parcel(dict(zip(LOT, (legal[:5], legal[5:], land, main, sub))))
        if code.startswith("11"):
            road, _ = road_key(nav_road(row, (8, 9, 10, 11)))
            yield code, bid, road, number


def build_index(db, args, geography):
    # 지번·건물 연결은 행별 검색용 임시 인덱스에 두고 서울 CSV 원문은 스트리밍한다.
    db.executescript("""
        CREATE TABLE registry(pk TEXT PRIMARY KEY, kind TEXT, parcel TEXT, road TEXT);
        CREATE TABLE title_target(pk BLOB PRIMARY KEY);
        CREATE TABLE annex_target(pk BLOB PRIMARY KEY);
        CREATE TABLE title(pk TEXT, line INTEGER, kind TEXT, parcel TEXT, name TEXT, address TEXT, road TEXT, parts TEXT);
        CREATE TABLE annex(pk TEXT, main TEXT, parcel TEXT, line INTEGER);
        CREATE TABLE building(bid TEXT, line INTEGER, road TEXT, admin TEXT, address TEXT, province TEXT);
        CREATE TABLE jibun(parcel TEXT, bid TEXT, road TEXT, line INTEGER);
    """)
    print("서울 정제본과 기본개요 대장 PK 확인", flush=True)
    db.executemany("INSERT INTO registry VALUES (?, ?, ?, ?)", input_index(db, args.input, args.raw.name, geography))
    if not db.execute("SELECT 1 FROM registry LIMIT 1").fetchone():
        raise ValueError("서울 정제본에 데이터 행이 없습니다.")
    print("표제부와 부속지번 참조 준비", flush=True)
    db.executemany("INSERT INTO title VALUES (?, ?, ?, ?, ?, ?, ?, ?)", title_entries(db, args.title, geography))
    db.executemany("INSERT INTO annex VALUES (?, ?, ?, ?)", annex_entries(db, args.annex, geography))
    print("서울 내비 건물·지번 참조 준비", flush=True)
    db.executemany("INSERT INTO building VALUES (?, ?, ?, ?, ?, ?)", buildings(args.nav_dir / "match_build_seoul.txt"))
    db.executemany("INSERT INTO jibun VALUES (?, ?, ?, ?)", parcels(args.nav_dir / "match_jibun_seoul.txt", geography))
    if not db.execute("SELECT 1 FROM building LIMIT 1").fetchone() or not db.execute("SELECT 1 FROM jibun LIMIT 1").fetchone():
        raise ValueError("서울 내비 건물·지번 TXT에서 검증 가능한 참조 행을 읽지 못했습니다.")
    db.executescript("""
        CREATE INDEX registry_road ON registry(road);
        CREATE INDEX title_pk ON title(pk);
        CREATE INDEX annex_pk_main ON annex(pk, main);
        CREATE INDEX building_bid ON building(bid);
        CREATE INDEX building_road ON building(road);
        CREATE INDEX jibun_parcel ON jibun(parcel);
    """)


def verified_inputs(args):
    with closing(zip_rows(args.raw, BASIC)) as raw_rows:
        for row in input_records(args.input, args.raw.name):
            wanted = int(row[ORIGINAL_ROW])
            for number, raw in raw_rows:
                if number == wanted:
                    break
                if number % PROGRESS_INTERVAL == 0:
                    print(f"전국 기본개요 {number:,}행 대사", flush=True)
            else:
                raise ValueError(f"전국 기본개요 {wanted:,}행을 찾을 수 없습니다.")
            original, reason = parse_row(raw, BASIC)
            if original is None:
                raise ValueError(f"전국 기본개요 {wanted:,}행 오류 ({reason})")
            check = (*BASIC.kept, *RAW_COLUMNS)
            if any(
                original[field] != row[field] for field in check
                if field != PARENT or not absent(row[PARENT])
            ):
                raise ValueError(f"전국 기본개요 {wanted:,}행의 PK 또는 정제 원문 불일치")
            yield row, original


def compatible_road(row, parts):
    for field in ROAD_FIELDS:
        old, new = row[field].strip(), parts[field]
        if not old or not new:
            continue
        if field in ROAD_FIELDS[2:] and re.fullmatch(r"[0-9]+", old) and re.fullmatch(r"[0-9]+", new):
            if int(old) == int(new):
                continue
        if old != new:
            return False
    return True


def connected_title(db, row, parcel):
    if row[KIND] not in BUILDING_KINDS or not parcel:
        return None
    candidates = db.execute("SELECT * FROM title WHERE pk=? LIMIT 2", (row[PK],)).fetchall()
    if len(candidates) != 1:
        return None
    match = candidates[0]
    _, _, kind, other_parcel, _, address, road, parts = match
    if kind != row[KIND] or other_parcel != parcel or not compatible_road(row, json.loads(parts)):
        return None
    if row[ROAD_KEY] and road and row[ROAD_KEY] != road:
        return None
    if not missing_value(row[ROAD]) and not missing_value(address):
        same_key = bool(road and road == row[ROAD_KEY])
        if not same_key and normalized(row[ROAD]) != normalized(address):
            return None
    return match


def navigation_candidates(db, pk, parcel):
    if not parcel:
        return {}, set()
    related = db.execute("SELECT parcel,line FROM annex WHERE pk=? AND main=?", (pk, parcel)).fetchall()
    pairs = {}
    for candidate, annex_line in [(parcel, None), *related]:
        for bid, road, line in db.execute("SELECT bid,road,line FROM jibun WHERE parcel=?", (candidate,)):
            pairs.setdefault((bid, road), (candidate, line, annex_line))
    buildings_by_id = defaultdict(list)
    for bid, _ in pairs:
        if bid not in buildings_by_id:
            buildings_by_id[bid] = db.execute("SELECT * FROM building WHERE bid=? LIMIT 2", (bid,)).fetchall()
    verified = {}
    for (bid, road), evidence in pairs.items():
        records = buildings_by_id[bid]
        if len(records) == 1 and road and records[0][2] == road and records[0][5] == "서울특별시":
            verified[bid] = (records[0], evidence)
    # 같은 번호에서 지번 파일의 도로명 근거끼리 충돌하면 그 번호도 보류한다.
    unresolved = set()
    for bid, road in pairs:
        if bid not in verified or verified[bid][0][2] != road:
            unresolved.add(bid)
            verified.pop(bid, None)
    return verified, unresolved


def resolve_navigation(db, row, parcel, road, codes):
    if (
        row["법정동키_상태"] == CONFLICT or row["지번키_상태"] == CONFLICT
        or (row[PARCEL_KEY] and not parcel) or (row[ROAD_KEY] and not road)
    ):
        return "", "", "", {}, {}, 0
    verified, unresolved = navigation_candidates(db, row[PK], parcel)
    all_ids = set(verified) | unresolved
    candidates = []
    if road:
        candidates = db.execute("SELECT * FROM building WHERE road=? LIMIT 2", (road,)).fetchall()
    bid, evidence = "", {}
    address = ""
    # 지번이 있는 거래는 두 주소가 같은 건물 번호를 가리켜야 한다.
    if len(candidates) == 1 and candidates[0][5] == "서울특별시":
        entry = candidates[0]
        existing = row[BUILDING].strip()
        road_count = db.execute(
            "SELECT count(*) FROM registry WHERE road=? AND kind IN ('2','3')", (road,)
        ).fetchone()[0]
        unique_build = db.execute("SELECT count(*) FROM building WHERE bid=?", (entry[0],)).fetchone()[0] == 1
        if (
            row[KIND] in BUILDING_KINDS and road_count <= 1 and unique_build
            and (not existing or existing == entry[0])
            and (not parcel or entry[0] in verified)
        ):
            bid, line, _, _, address, _ = entry
            evidence = {
                "건물관리번호": bid, "건물_파일": "match_build_seoul.txt", "건물_행": line,
                "도로명주소_키": road, "후보_수": 1, "연결_방법": "도로명 키·지번 대조" if parcel else "유일 도로명 키",
            }
            if parcel:
                matched_parcel, jibun_line, annex_line = verified[bid][1]
                evidence.update({"지번키": matched_parcel, "지번_파일": "match_jibun_seoul.txt", "지번_행": jibun_line})
                if annex_line is not None:
                    evidence["부속지번_전국_원본_행"] = annex_line

    admin, admin_evidence = "", {}
    if bid:
        code = candidates[0][3]
        if code in codes:
            admin, admin_evidence = code, evidence.copy()
    elif (
        verified and not unresolved and (not road or any(entry[2] == road for entry, _ in verified.values()))
        and (not row[BUILDING].strip() or row[BUILDING].strip() in verified)
    ):
        matched = {entry[3] for entry, _ in verified.values()}
        if len(matched) == 1 and (code := next(iter(matched))) in codes:
            admin = code
            admin_evidence = {
                "파일": "match_jibun_seoul.txt + match_build_seoul.txt", "지번키": parcel,
                "후보_수": len(all_ids), "연결_방법": "지번의 전체 건물 후보 행정동 일치",
            }
    return bid, admin, address, evidence, admin_evidence, len(all_ids) or len(candidates)


def enrich(db, row, original, geography, codes, args):
    result = {**row, **dict.fromkeys(ADDITIONS.values(), "")}
    decisions = {}

    def decide(field, status, reason, value="", evidence=None):
        decisions[field] = {"판정": status, "사유": reason, **(evidence or {})}
        if status == "보완":
            result[ADDITIONS.get(field, field)] = value

    legal, parcel = registry_keys(row, geography)
    if absent(row[LEGAL_KEY]):
        if legal:
            decide(LEGAL_KEY, "보완", "기존 주소 구성값과 공식 법정동코드 일치", legal,
                   {"파일": args.legal.name, "기준일": "2026-06-30", "법정동코드": legal})
        else:
            decide(LEGAL_KEY, "진위불명", "법정동코드 기준표 불일치 또는 구성값 부족")
    if absent(row[PARCEL_KEY]):
        if parcel:
            decide(PARCEL_KEY, "보완", "공식 법정동과 기존 일반·산 지번 구성값 확인", parcel,
                   {"파일": args.legal.name, "기준일": "2026-06-30", "원본_행": row[ORIGINAL_ROW],
                    **{field: row[field] for field in LOT}})
        else:
            decide(PARCEL_KEY, "진위불명", "대표 필지 구성값 또는 일반 지번 확인 불가")

    if absent(row[PARENT]):
        parent = original[PARENT].strip()
        found = db.execute("SELECT kind FROM registry WHERE pk=?", (parent,)).fetchone() if parent else None
        if parent and parent != row[PK] and found == ("1",) and row[KIND] in BUILDING_KINDS:
            decide(PARENT, "보완", "기본개요 공식 상위 대장의 직접 참조", parent,
                   {"파일": args.raw.name, "기준월": SNAPSHOT, "원본_행": row[ORIGINAL_ROW], "상위대장_PK": parent})
        elif not parent and row[KIND] in {"1", "2"}:
            decide(PARENT, "보완불가", "원천에서 상위 대장을 제공하지 않는 총괄·일반 대장")
        else:
            decide(PARENT, "진위불명", "공식 상위 대장 관계 미확정")

    title = connected_title(db, row, parcel)
    title_name, title_address, title_road = "", "", ""
    title_evidence = {}
    if title:
        _, number, _, _, title_name, title_address, title_road, parts = title
        title_evidence = {
            "파일": args.title.name, "기준월": SNAPSHOT, "전국_원본_행": number,
            "대장_PK": row[PK], "후보_수": 1, "도로명_구성값": json.loads(parts),
        }
    if missing_value(row[NAME]):
        if not missing_value(title_name):
            decide(NAME, "보완", "같은 대장 PK·종류·지번의 유일한 표제부 건물명", title_name, title_evidence)
        else:
            decide(NAME, "진위불명", "같은 대장의 건물명 근거 미확정")
    road = row[ROAD_KEY] or title_road
    if absent(row[ROAD_KEY]):
        if title_road:
            decide(ROAD_KEY, "보완", "같은 대장 표제부의 완전한 도로명 구성값", title_road, title_evidence)
        else:
            decide(ROAD_KEY, "진위불명", "완전한 도로명 키 구성 근거 미확정")
    if not absent(row[ROAD_KEY]) and road_key(row)[0] != row[ROAD_KEY]:
        road = ""
    for field in ROAD_FIELDS:
        if absent(row[field]):
            decisions[field] = {"판정": "진위불명", "사유": "원본 구성값 공란 유지. 확인된 표제부 구성값은 보강 도로명 키에만 사용"}

    bid, admin, nav_address, nav_evidence, admin_evidence, count = resolve_navigation(db, row, parcel, road, codes)
    nav_evidence = {"기준월": SNAPSHOT, **nav_evidence}
    if missing_value(row[ROAD]):
        if not missing_value(title_address):
            decide(ROAD, "보완", "같은 대장 PK·종류·지번의 유일한 표제부 도로명주소", title_address, title_evidence)
        elif bid and nav_address:
            decide(ROAD, "보완", "확정한 서울 내비 건물의 공식 도로명주소", nav_address, nav_evidence)
        else:
            decide(ROAD, "진위불명", "같은 건물의 공식 도로명주소 미확정")
    if absent(row[BUILDING]):
        if bid:
            decide(BUILDING, "보완", "도로명 키와 사용 가능한 지번 근거에서 건물 후보 유일", bid, nav_evidence)
        else:
            decide(BUILDING, "진위불명", "도로명 키 또는 건물 후보의 유일성 미확정", evidence={"후보_수": count})
    if absent(row[ADMIN]):
        source_district = row[LOT[0]].strip()
        if admin and admin[:5] != source_district:
            decide(ADMIN, "진위불명", "기본개요와 행정동 후보의 시군구코드 불일치", evidence={
                **admin_evidence, "기준월": SNAPSHOT, "행정동_기준표": args.admin_codes.name,
                "기본개요_시군구코드": source_district, "후보_시군구코드": admin[:5],
                "후보_행정동코드": admin,
            })
        elif admin:
            decide(ADMIN, "보완", "공식 활성 코드와 주소의 행정동 확인", admin, {
                **admin_evidence, "기준월": SNAPSHOT, "행정동_기준표": args.admin_codes.name, "행정동코드": admin,
            })
        else:
            reason = "동일 기준월 행안부 활성 코드표 미제공" if not codes else "행정동 후보·주소 근거 미확정"
            decide(ADMIN, "진위불명", reason, evidence={"후보_수": count})
    for field in (*SPECIAL_ADDRESS, "외필지_수", "생성_일자", *LOT[1:], "대장_구분_코드", "대지_위치"):
        if absent(row[field]):
            decide(field, "보완불가", "확인된 원본에 값 미제공 또는 특수주소 해당 없음")
    result[LINK_STATE] = (
        "건물·행정동 확정" if result[BUILDING] and result[ADMIN] else
        "건물만 확정" if result[BUILDING] else
        "행정동만 확정" if result[ADMIN] else "건물·행정동 미확정"
    )
    result[AUDIT] = json.dumps(decisions, ensure_ascii=False, separators=(",", ":"))
    return result, decisions


def export(args):
    references = [args.input, args.raw, args.legal, args.title, args.annex,
                  args.nav_dir / "match_build_seoul.txt", args.nav_dir / "match_jibun_seoul.txt"]
    if args.admin_codes is not None:
        references.append(args.admin_codes)
    for path in references:
        if not path.is_file():
            raise FileNotFoundError(path)
        if path.resolve() == args.output.resolve() or (args.output.exists() and args.output.samefile(path)):
            raise ValueError("보강 출력은 입력 및 참조 파일과 별도 파일이어야 합니다.")
    geography = Geography(args.legal)
    codes = active_codes(args.admin_codes)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    total = 0
    counts = Counter()
    try:
        with TemporaryDirectory(prefix=".서울_기본개요_보강_", dir=args.output.parent) as working:
            with closing(sqlite3.connect(Path(working) / "references.db")) as db:
                build_index(db, args, geography)
                expected = db.execute("SELECT count(*) FROM registry").fetchone()[0]
                with NamedTemporaryFile(
                    mode="w", encoding="utf-8-sig", newline="", buffering=1024 * 1024,
                    dir=args.output.parent, prefix=".서울_보강_", suffix=".tmp", delete=False,
                ) as stream:
                    temporary = Path(stream.name)
                    writer = csv.DictWriter(stream, fieldnames=OUTPUT_COLUMNS)
                    writer.writeheader()
                    for total, (row, raw) in enumerate(verified_inputs(args), 1):
                        result, decisions = enrich(db, row, raw, geography, codes, args)
                        writer.writerow(result)
                        counts.update((field, detail["판정"]) for field, detail in decisions.items())
                        counts["연결", result[LINK_STATE]] += 1
                        for field in (BUILDING, ADMIN):
                            detail = decisions.get(field, {})
                            if detail.get("판정") == "보완":
                                counts[field, detail["연결_방법"]] += 1
                        if total % 100_000 == 0:
                            print(f"서울 기본개요 {total:,}행 보강 중", flush=True)
                if total != expected:
                    raise ValueError("서울 기본개요 입력·출력 행 수가 일치하지 않습니다.")
        temporary.replace(args.output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(f"서울 기본개요 {total:,}행 저장 ({args.output.resolve()})")
    for (field, decision), count in sorted(counts.items()):
        print(f"{field} / {decision} {count:,}행")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="서울 기본개요 정제 CSV")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="서울 기본개요 보강 출력 CSV")
    parser.add_argument("--raw", type=Path, default=DEFAULT_RAW, help="202610 건축HUB 기본개요 원본 ZIP")
    parser.add_argument("--title", type=Path, default=DEFAULT_TITLE, help="202610 건축HUB 표제부 원본 ZIP")
    parser.add_argument("--annex", type=Path, default=DEFAULT_ANNEX, help="202610 건축HUB 부속지번 원본 ZIP")
    parser.add_argument("--legal", type=Path, default=DEFAULT_LEGAL, help="2026-06-30 전국 법정동코드 CSV")
    parser.add_argument("--nav-dir", type=Path, default=DEFAULT_NAV, help="202610 서울 내비 건물·지번 TXT 위치")
    parser.add_argument(
        "--admin-codes", type=Path,
        help="202610 공식 활성 서울 행정동 목록 CSV (행정동코드,기준월). 생략 시 행정동 보류",
    )
    try:
        export(parser.parse_args())
    except (OSError, BadZipFile, KeyError, ValueError, csv.Error, sqlite3.Error) as error:
        parser.exit(1, f"서울 기본개요 보강 실패 ({error})\n")
    except KeyboardInterrupt:
        parser.exit(130, "서울 기본개요 보강을 중단했습니다.\n")


if __name__ == "__main__":
    main()
