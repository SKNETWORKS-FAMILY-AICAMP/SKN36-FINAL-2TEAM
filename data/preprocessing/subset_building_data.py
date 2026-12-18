"""건축HUB 기본개요와 표제부를 본가탈출 서비스용 CSV로 정제한다."""

import argparse
import csv
import gzip
import io
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from functools import cached_property, lru_cache
from hashlib import sha256
from itertools import islice
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile


STORAGE = Path(__file__).resolve().parents[1] / "storage"
BUILDING_INTERIM = STORAGE / "interim"
RAW_DIR = STORAGE / "raw"
PK = "관리_건축물대장_PK"
PARENT = "관리_상위_건축물대장_PK"
KIND = "대장_종류_코드"
LOT = ("시군구_코드", "법정동_코드", "대지_구분_코드", "번", "지")
METRO = {"11", "28", "41"}


def fields(value):
    return tuple(value.split())


REGISTER = fields("대장_구분_코드 대장_구분_코드_명 대장_종류_코드 대장_종류_코드_명")
LOCATION = fields("""
    대지_위치 도로명_대지_위치 건물_명 시군구_코드 법정동_코드 대지_구분_코드 번 지 특수지_명 블록 로트
""")
ROAD = fields("새주소_도로_코드 새주소_법정동_코드 새주소_지상지하_코드 새주소_본_번 새주소_부_번")


@dataclass(frozen=True)
class Dataset:
    name: str
    member_no: int
    columns: tuple
    kept: tuple


# 열 순서는 건축HUB의 2026년 10월 원본 ZIP 명세를 따른다.
DATASETS = {
    "basic": Dataset(
        "기본개요", 1,
        (PK, PARENT) + REGISTER + LOCATION + ("외필지_수",) + ROAD + fields("""
            지역_코드 지구_코드 구역_코드 지역_코드_명 지구_코드_명 구역_코드_명 생성_일자
        """),
        (PK, PARENT, KIND) + LOCATION,
    ),
    "title": Dataset(
        "표제부", 3,
        (PK,) + REGISTER + LOCATION + ("외필지_수",) + ROAD + fields("""
            동_명 주_부속_구분_코드 주_부속_구분_코드_명 대지_면적(㎡) 건축_면적(㎡) 건폐_율(%) 연면적(㎡)
            용적_률_산정_연면적(㎡) 용적_률(%) 구조_코드 구조_코드_명 기타_구조 주_용도_코드 주_용도_코드_명 기타_용도
            지붕_코드 지붕_코드_명 기타_지붕 세대_수(세대) 가구_수(가구) 높이(m) 지상_층_수 지하_층_수 승용_승강기_수
            비상용_승강기_수 부속_건축물_수 부속_건축물_면적(㎡) 총_동_연면적(㎡) 옥내_기계식_대수(대) 옥내_기계식_면적(㎡)
            옥외_기계식_대수(대) 옥외_기계식_면적(㎡) 옥내_자주식_대수(대) 옥내_자주식_면적(㎡) 옥외_자주식_대수(대)
            옥외_자주식_면적(㎡) 허가_일 착공_일 사용승인_일 허가번호_년 허가번호_기관_코드 허가번호_기관_코드_명
            허가번호_구분_코드 허가번호_구분_코드_명 호_수(호) 에너지효율_등급 에너지절감_율 에너지_EPI점수 친환경_건축물_등급
            친환경_건축물_인증점수 지능형_건축물_등급 지능형_건축물_인증점수 생성_일자 내진_설계_적용_여부 내진_능력
        """),
        (PK,) + fields("""
            동_명 주_부속_구분_코드 주_용도_코드 주_용도_코드_명 기타_용도 사용승인_일
            지상_층_수 지하_층_수 건축_면적(㎡) 연면적(㎡)
            옥내_기계식_대수(대) 옥외_기계식_대수(대) 옥내_자주식_대수(대) 옥외_자주식_대수(대)
        """),
    ),
}
BASIC_KIND_INDEX = DATASETS["basic"].columns.index(KIND)

ANNEX = Dataset(
    "부속지번", 5,
    (PK,) + REGISTER + LOCATION + ROAD + fields("""
        부속_대장_구분_코드 부속_대장_구분_코드_명 부속_시군구_코드 부속_법정동_코드 부속_대지_구분_코드
        부속_번 부속_지 부속_특수지_명 부속_블록 부속_로트 부속_기타_지번_명 생성_일자
    """),
    (),
)

HOUSING = re.compile(r"주택|주거|아파트|오피스텔|다가구|다세대|고시원|기숙사|빌라|원룸|주상복합|사택|관사|생활숙박|officetel", re.I)
NON_HOUSING = set(fields("""
    공장 창고시설 위험물저장및처리시설 자원순환관련시설 발전시설 동물및식물관련시설
    자동차관련시설 운수시설 방송통신시설 교육연구시설 종교시설 문화및집회시설 운동시설
    수련시설 판매시설 야영장시설 관광휴게시설 의료시설 위락시설 교정및군사시설
    묘지관련시설 장례시설
"""))
SPACES = re.compile(r"\s+")
NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?")
PROGRESS_INTERVAL = 2_000_000
REGION_BATCH_SIZE = 500

def zip_rows(path, dataset):
    member = f"mart_djy_{dataset.member_no:02d}.txt"
    with ZipFile(path) as archive, io.BufferedReader(archive.open(member), 1024 * 1024) as source:
        for number, line in enumerate(source, 1):
            raw = line.rstrip(b"\r\n")
            if number == 1:
                raw = raw.removeprefix(b"\xef\xbb\xbf")
            yield number, raw


def parse_row(raw, dataset, *, unit_keys_only=False):
    if not raw.strip():
        return None, "공백"
    try:
        values = raw.decode("utf-8").split("|")
    except UnicodeDecodeError:
        return None, "인코딩 오류"
    if values[0] == dataset.columns[0] and tuple(values) == dataset.columns:
        return None, "헤더 반복"
    if len(values) != len(dataset.columns):
        return None, "열 수 불일치"
    if unit_keys_only and values[BASIC_KIND_INDEX] == "4":
        return {PK: values[0], KIND: "4"}, ""
    return dict(zip(dataset.columns, values)), ""


class Geography:
    def __init__(self, source):
        self.districts = set()
        self.dongs = set()
        self.address_areas = {}
        with source.open(encoding="utf-8-sig", newline="") as infile:
            for row in csv.DictReader(infile):
                code = row["법정동코드"]
                province = row["시도명"].strip()
                if len(code) != 10 or not code.isascii() or not code.isdigit():
                    continue
                if row["시군구명"].strip() or row["읍면동명"].strip():
                    self.districts.add(code[:5])
                    self.dongs.add(code)
                if province:
                    self.address_areas[province] = code[:2]
        self.address_areas.update({
            "서울": "11", "서울시": "11", "인천": "28", "인천시": "28", "경기": "41",
            "강원도": "51", "전라북도": "52",
        })
        if not METRO <= {key[:2] for key in self.districts}:
            raise ValueError("전국 법정동 기준 파일에 수도권 시군구 코드가 없습니다.")

    def district(self, row, prefix=""):
        code = row.get(prefix + LOT[0], "").strip()
        return code[:2] if code in self.districts else ""

    def address(self, value):
        words = value.split(None, 1)
        return self.address_areas.get(words[0], "") if words else ""

    def legal_dong(self, row, prefix=""):
        district, dong = (row.get(prefix + key, "").strip() for key in LOT[:2])
        code = district + dong
        return code if len(district) == len(dong) == 5 and dong != "00000" and code in self.dongs else ""

    def parcel(self, row, prefix=""):
        code = self.legal_dong(row, prefix)
        land, main, sub = (row.get(prefix + key, "").strip() for key in LOT[2:])
        if (
            code and land in {"0", "1"} and re.fullmatch(r"[0-9]{1,4}", main)
            and int(main) and re.fullmatch(r"[0-9]{1,4}", sub)
        ):
            return f"{code}{land}{main.zfill(4)}{sub.zfill(4)}"
        # 블록·로트는 일반 지번으로 바꿀 수 없다. 원래 값은 필수 열에 보존한다.
        return ""

    def evidence(self, row):
        return {self.district(row), self.address(row.get("대지_위치", "")),
                self.address(row.get("도로명_대지_위치", ""))} - {""}


def valid_date(value):
    if not re.fullmatch(r"[0-9]{8}", value):
        return False
    try:
        date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        return False
    return True


def positive_number(value):
    return bool(NUMBER.fullmatch(value) and any(char in "123456789" for char in value))



BUILDING_KINDS = {"2", "3"}
RELATED_FIELDS = LOCATION + (KIND,)
OUTSIDE = "수도권 밖 확인"
DUPLICATE = "동일 원본 행의 추가본"
BASIC_PK_CONFLICT = "기본개요의 같은 대장 PK 값 충돌"
REVIEW = "보류"
REMOVE = "제거"


def building_usage(row):
    main = SPACES.sub("", row["주_용도_코드_명"])
    other = SPACES.sub("", row["기타_용도"])
    text = main + other + SPACES.sub("", row["건물_명"] + row["동_명"])
    if HOUSING.search(text):
        return "주거 후보"
    has_units = any(positive_number(row[field]) for field in ("세대_수(세대)", "가구_수(가구)", "호_수(호)"))
    if (
        re.fullmatch(r"[0-9]{5}", row["주_용도_코드"]) and main in NON_HOUSING
        and (not other or other in NON_HOUSING) and not has_units
        and row["주_부속_구분_코드"] == "0" and row["외필지_수"] == "0"
    ):
        return "비주거"
    return "검토"


def apply_batches(db, statement, entries):
    batch = []
    for entry in entries:
        batch.append(entry)
        if len(batch) == 10000:
            db.executemany(statement, batch)
            batch.clear()
    db.executemany(statement, batch)


def registry_entries(db, key, path, geography):
    unit_ids = []
    dataset = DATASETS[key]
    is_basic = key == "basic"
    for number, raw in zip_rows(path, dataset):
        row, _ = parse_row(raw, dataset, unit_keys_only=is_basic)
        if number % PROGRESS_INTERVAL == 0:
            print(f"{dataset.name} 식별자 점검 {number:,}행", flush=True)
        if not row or not row[PK].strip():
            continue
        if is_basic and row[KIND] == "4":
            # 호별 주소와 속성은 적재하지 않는다. ID는 다른 종류의 대장과 충돌하는지 확인한다.
            unit_ids.append((row[PK],))
            if len(unit_ids) == 10000:
                db.executemany("INSERT OR IGNORE INTO unit_ids VALUES (?)", unit_ids)
                unit_ids.clear()
            continue
        areas = geography.evidence(row)
        payload = "|".join(row[field] for field in RELATED_FIELDS) if is_basic else ""
        yield (
            key, row[PK], row.get(PARENT, ""), row[KIND], ",".join(sorted(areas)),
            geography.parcel(row), number, sha256(raw).digest(), payload,
        )
    db.executemany("INSERT OR IGNORE INTO unit_ids VALUES (?)", unit_ids)


def annex_entries(path, geography):
    for _, raw in zip_rows(path, ANNEX):
        row, _ = parse_row(raw, ANNEX)
        if row and row[PK].strip():
            parcel = geography.parcel(row, "부속_")
            area = geography.district(row, "부속_")
            if parcel or area:
                yield row[PK], area, parcel


def create_reference_index(db, sources, geography):
    db.executescript("""
        PRAGMA cache_size = -65536;
        CREATE TABLE registry (
            dataset TEXT, pk TEXT, parent TEXT, kind TEXT, areas TEXT, parcel TEXT,
            source_line INTEGER, digest BLOB, payload TEXT, conflict INTEGER,
            PRIMARY KEY (dataset, pk)
        ) WITHOUT ROWID;
        CREATE TABLE unit_ids (pk TEXT PRIMARY KEY) WITHOUT ROWID;
        CREATE TABLE annex (
            pk TEXT, area TEXT, parcel TEXT, PRIMARY KEY (pk, area, parcel)
        ) WITHOUT ROWID;
        CREATE TABLE metro_parents (pk TEXT PRIMARY KEY) WITHOUT ROWID;
    """)
    with db:
        for key in DATASETS:
            if key not in sources:
                continue
            apply_batches(db, """
                INSERT INTO registry VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(dataset, pk) DO UPDATE SET conflict = 1
                WHERE registry.digest <> excluded.digest AND registry.conflict = 0
            """, registry_entries(db, key, sources[key], geography))
        # 출력 단계에서 호 단위 행마다 SQLite를 다시 조회하지 않도록 충돌 PK를 모은다.
        basic_conflicts = {pk for pk, in db.execute("""
            SELECT r.pk FROM registry AS r
            WHERE r.dataset = 'basic' AND (
                r.conflict = 1 OR EXISTS (SELECT 1 FROM unit_ids AS u WHERE u.pk = r.pk)
            )
        """)}
        db.executemany("""
            UPDATE registry SET conflict = 1
            WHERE dataset = 'basic' AND pk = ? AND conflict = 0
        """, ((pk,) for pk in basic_conflicts))
        db.execute("DROP TABLE unit_ids")
        if "annex" in sources:
            apply_batches(db, "INSERT OR IGNORE INTO annex VALUES (?, ?, ?)",
                          annex_entries(sources["annex"], geography))
        # 수도권 하위 대장에 연결된 상위 대장은 지역 불일치 검토에 남긴다.
        db.execute("""
            INSERT OR IGNORE INTO metro_parents
            SELECT parent FROM registry AS r WHERE r.dataset = 'basic' AND r.parent <> ''
            AND (areas LIKE '%11%' OR areas LIKE '%28%' OR areas LIKE '%41%'
                 OR EXISTS (SELECT 1 FROM annex AS a WHERE a.pk = r.pk AND a.area IN ('11','28','41')))
        """)
        if "title" in sources:
            db.execute("CREATE INDEX registry_parcel ON registry(dataset, parcel)")
            db.execute("CREATE INDEX annex_parcel ON annex(parcel)")
    return basic_conflicts


@dataclass(frozen=True)
class Registered:
    parent: str
    kind: str
    areas: frozenset
    parcel: str
    number: int
    digest: bytes
    payload: str
    conflict: bool

    @cached_property
    def related_values(self):
        return dict(zip(RELATED_FIELDS, self.payload.split("|")))


class References:
    def __init__(self, db, geography, basic_conflicts):
        self.db = db
        self.geography = geography
        self.basic_conflicts = basic_conflicts

    @lru_cache(maxsize=16384)
    def get(self, key, pk):
        found = self.db.execute("""
            SELECT parent, kind, areas, parcel, source_line, digest, payload, conflict
            FROM registry WHERE dataset = ? AND pk = ?
        """, (key, pk)).fetchone()
        if not found:
            return None
        parent, kind, areas, parcel, number, digest, payload, conflict = found
        return Registered(parent, kind, frozenset(filter(None, areas.split(","))),
                          parcel, number, digest, payload, bool(conflict))

    def parent(self, pk, base):
        if not base.parent:
            return None, ""
        parent = self.get("basic", base.parent)
        if pk == base.parent or not parent or parent.conflict or parent.kind != "1" or parent.parent:
            return None, "상위 대장 미확인"
        if base.kind not in BUILDING_KINDS:
            return None, "상하위 대장 종류 불일치"
        return parent, ""

    def regional_links(self, pks):
        annex_areas = defaultdict(set)
        if not pks:
            return annex_areas, set()
        params = tuple(pks)
        placeholders = ", ".join("?" for _ in params)
        for pk, area in self.db.execute(f"""
            SELECT DISTINCT pk, area FROM annex WHERE pk IN ({placeholders}) AND area <> ''
        """, params):
            annex_areas[pk].add(area)
        metro_parents = {pk for pk, in self.db.execute(f"""
            SELECT pk FROM metro_parents WHERE pk IN ({placeholders})
        """, params)}
        return annex_areas, metro_parents

    def scope(self, row, base, annex_areas, links_to_metro):
        code = self.geography.district(row)
        areas = self.geography.evidence(row)
        issues = []
        if not code:
            issues.append("시군구 코드 미확인")
        if base:
            areas.update(base.areas)
            parent, reason = self.parent(row[PK], base)
            if parent:
                areas.update(parent.areas)
            if reason:
                issues.append(reason)
        if not code or code not in METRO:
            areas.update(annex_areas)
            if code and links_to_metro:
                issues.append("수도권 하위 대장 연결")
        if len(areas) > 1:
            issues.append("주소·시군구 또는 관련 대장의 지역 불일치")
            return issues, ""
        if code and areas == {code} and code not in METRO:
            return issues, "" if issues else "outside"
        return issues, next(iter(areas & METRO), "")

    def housing_status(self, row, base, issues):
        usage = building_usage(row)
        if usage != "비주거":
            return usage
        # 층별개요 없이 확인할 수 있는 단독 비주거 건물만 주거 후보에서 뺀다.
        if issues or base.parent or not base.parcel or self.geography.parcel(row) != base.parcel:
            return "검토"
        related = self.db.execute("""
            SELECT 1 FROM registry
              WHERE dataset = 'basic' AND parcel = ? AND pk <> ?
            UNION ALL
            SELECT 1 FROM registry
              WHERE dataset = 'title' AND parcel = ? AND pk <> ?
            UNION ALL
            SELECT 1 FROM annex WHERE pk = ? OR parcel = ?
            LIMIT 1
        """, (base.parcel, row[PK], base.parcel, row[PK], row[PK], base.parcel)).fetchone()
        return "검토" if related else "주거 조회 제외"



def field_issues(geography, key, row):
    issues = []
    if key == "basic":
        if not (row["대지_위치"] or row["도로명_대지_위치"]):
            issues.append("주소 미확인")
        if not geography.legal_dong(row):
            issues.append("법정동 코드 미확인")
        if not geography.parcel(row) and not any(row[f] for f in ("특수지_명", "블록", "로트")):
            issues.append("대표 필지 미확인")
    else:
        if not valid_date(row["사용승인_일"]):
            issues.append("사용승인일 미확인")
        if any(not re.fullmatch(r"[0-9]{1,5}", row[f]) for f in ("지상_층_수", "지하_층_수")):
            issues.append("건물층수 미확인")
        if any(not positive_number(row[f]) for f in ("건축_면적(㎡)", "연면적(㎡)")):
            issues.append("건물 면적 미확인")
        if not row["주_용도_코드"] or not row["주_용도_코드_명"]:
            issues.append("주용도 미확인")
    return issues


def classify(refs, key, row, raw, number, annex_areas, links_to_metro):
    pk = row[PK]
    if not pk.strip():
        return False, REVIEW, ["대장 PK 미확인"], {}, "", ""
    if key == "basic" and row[KIND] == "4":
        if pk in refs.basic_conflicts:
            return False, REVIEW, [BASIC_PK_CONFLICT], {}, "", ""
        return False, REMOVE, ["호 단위 전유 대장"], {}, "", ""
    base = refs.get("basic", pk)
    if base and base.conflict:
        return False, REVIEW, [BASIC_PK_CONFLICT], {}, "", ""

    issues, region = refs.scope(row, base, annex_areas, links_to_metro)
    if region == "outside":
        return False, REMOVE, [OUTSIDE], {}, "", ""
    if not region:
        return False, REVIEW, issues + ["지역 미확인"], {}, "", ""

    record = base if key == "basic" else refs.get(key, pk)
    if not record or record.conflict or record.digest != sha256(raw).digest():
        return False, REVIEW, issues + ["대장 PK 중복 값 충돌 또는 원본 변경"], {}, "", region
    if number != record.number:
        return False, REMOVE, [DUPLICATE], {}, "", region

    differences = {}
    status = ""
    if key == "title":
        if not base:
            return False, REVIEW, issues + ["기본개요 PK 미연결"], {}, "", region
        if base.kind not in BUILDING_KINDS or row[KIND] != base.kind:
            return False, REVIEW, issues + ["표제부와 기본개요 대장 종류 불일치"], {}, "", region
        related_values = base.related_values
        base_issues, base_region = refs.scope({PK: pk, **related_values}, base, annex_areas, links_to_metro)
        if base_region != region:
            return False, REVIEW, issues + base_issues + ["기본개요 지역 확인 필요"], {}, "", region
        issues.extend(base_issues)
        differences = {
            field: {"표제부": row[field], "기본개요": related_values[field]}
            for field in LOCATION if row[field] != related_values[field]
        }
        if differences:
            issues.append("표제부와 기본개요 주소·필지·건물명 차이")
    elif row[KIND] not in {"1", "2", "3"}:
        return False, REVIEW, issues + ["대장 종류 미확인"], {}, "", region

    issues.extend(field_issues(refs.geography, key, row))
    if key == "title":
        status = refs.housing_status(row, base, issues)
        if status == "검토":
            issues.append("건물 주거 용도 또는 관련 동 확인 필요")
    reasons = list(dict.fromkeys(issues))
    action = REVIEW if reasons else ""
    if status == "주거 조회 제외":
        action = "주거 조회 제외"
        reasons.append("순수 비주거 건물")
    return True, action, reasons, differences, status, region


def output_paths(output, key, month):
    name = f"수도권_건축물대장_{DATASETS[key].name}_{month}"
    return tuple(output / f"{name}_{suffix}" for suffix in ("정제.csv", "판정.csv.gz", "검증.json"))


def parcel_columns(geography, row):
    return geography.legal_dong(row), geography.parcel(row)


def rows_with_regional_links(refs, key, source):
    dataset = DATASETS[key]
    is_basic = key == "basic"
    source_rows = zip_rows(source, dataset)
    while batch := list(islice(source_rows, REGION_BATCH_SIZE)):
        parsed = []
        pks = set()
        for number, raw in batch:
            row, reason = parse_row(raw, dataset, unit_keys_only=is_basic)
            parsed.append((number, raw, row, reason))
            if not row or not row[PK].strip():
                continue
            # 표제부는 연결된 기본개요의 지역 판정에도 같은 정보를 사용한다.
            if not is_basic or (row[KIND] != "4" and refs.geography.district(row) not in METRO):
                pks.add(row[PK])
        annex_areas, metro_parents = refs.regional_links(pks)
        for number, raw, row, reason in parsed:
            pk = row[PK] if row else ""
            yield number, raw, row, reason, annex_areas.get(pk, ()), pk in metro_parents


def process_dataset(refs, key, source, paths, month):
    dataset = DATASETS[key]
    output, audit, report = paths
    counters = Counter()
    reason_counts = Counter()
    status_counts = Counter()
    regions = Counter()
    state_column = "주거_조회_상태" if key == "title" else ""
    join_columns = ("결합_법정동코드", "결합_지번키") if key == "basic" else ()
    output_columns = (
        *dataset.kept, *join_columns, "원본_행", *((state_column,) if state_column else ()),
    )
    with (
        output.open("w", encoding="utf-8-sig", newline="", buffering=1024 * 1024) as outfile,
        gzip.open(audit, "wt", encoding="utf-8-sig", newline="", compresslevel=1) as auditfile,
    ):
        writer = csv.writer(outfile)
        log = csv.writer(auditfile)
        writer.writerow(output_columns)
        log.writerow(("원본_행", PK, "판정", "사유", "원문_또는_대조값"))
        for number, raw, row, reason, annex_areas, links_to_metro in rows_with_regional_links(refs, key, source):
            counters["원본 행"] += 1
            if row is None:
                action = "제거" if reason in {"공백", "헤더 반복"} else "보류"
                remainder = "" if action == "제거" else raw.decode("utf-8", errors="backslashreplace")
                keep, reasons, differences, status, region, pk = False, [reason], remainder, "", "", ""
            else:
                pk = row[PK]
                keep, action, reasons, differences, status, region = classify(
                    refs, key, row, raw, number, annex_areas, links_to_metro,
                )
            if row is not None:
                counters["형식 확인 행"] += 1
            if keep:
                join_values = parcel_columns(refs.geography, row) if join_columns else ()
                writer.writerow((
                    *(row[field] for field in dataset.kept),
                    *join_values, number, *((status,) if state_column else ()),
                ))
                counters["정제 행"] += 1
                regions[region] += 1
                if status:
                    status_counts[status] += 1
            elif action == "제거":
                counters["제거 행"] += 1
            else:
                counters["검토 전용 행"] += 1
            if action:
                if keep and action == "보류":
                    counters["정제본에 포함된 검토 행"] += 1
                reason_counts.update(reasons)
                if isinstance(differences, dict):
                    details = json.dumps(differences, ensure_ascii=False) if differences else ""
                else:
                    details = differences
                log.writerow((number, pk, action, " / ".join(reasons), details))
            if number % PROGRESS_INTERVAL == 0:
                print(f"{dataset.name} 정제 {number:,}행 확인", flush=True)
    if not counters["형식 확인 행"]:
        raise ValueError(f"{dataset.name}: 원본 형식과 일치하는 행이 없습니다.")
    if counters["원본 행"] != sum(counters[field] for field in ("정제 행", "제거 행", "검토 전용 행")):
        raise ValueError(f"{dataset.name}: 원본 행과 결과 집계가 일치하지 않습니다.")
    metadata = {
        "기준월": month,
        "원본": source.name,
        "ZIP 내부 파일": f"mart_djy_{dataset.member_no:02d}.txt",
        "원본 열 수": len(dataset.columns),
        "적재 원본 열(필수·조건부)": dataset.kept,
        "정제 출력 열": output_columns,
        "정제에서 제거한 열": [field for field in dataset.columns if field not in dataset.kept],
        "위반건축물 여부": "미확인",
        "행 집계": dict(counters),
        "지역별 정제 행": dict(regions),
        "주거 조회 상태": dict(status_counts),
        "판정 사유별 행": dict(reason_counts),
    }
    report.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")



def find_archives(raw_dir, selected, month):
    needed = selected | {"basic"}
    archives = {}
    for key, dataset in {**DATASETS, "annex": ANNEX}.items():
        if key not in needed and key != "annex":
            continue
        pattern = f"*건축물대장_{dataset.name}+*{month[:4]}년*{int(month[4:])}월*.zip"
        expected_month = re.compile(rf"{month[:4]}년[+ _-]*0?{int(month[4:])}월")
        matches = sorted(path for path in raw_dir.glob(pattern) if expected_month.search(path.name))
        if key == "annex" and not matches:
            continue
        if len(matches) != 1:
            raise ValueError(f"{month} {dataset.name} 원본 ZIP이 하나 필요합니다.")
        archives[key] = matches[0]
    return archives


def run(selected, month, output, raw_dir, legal_codes):
    targets = {key: output_paths(output, key, month) for key in DATASETS if key in selected}
    existing = [path.name for paths in targets.values() for path in paths if path.exists()]
    if existing:
        raise FileExistsError("이미 결과 파일이 있습니다. 기존 파일을 다른 폴더로 옮기거나 --output-dir로 새 폴더를 지정하세요. " + ", ".join(existing))
    archives = find_archives(raw_dir, selected, month)
    geographic = Geography(legal_codes)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".건축물대장-", dir=output) as temporary:
        staging = Path(temporary)
        with closing(sqlite3.connect(staging / "references.sqlite3")) as db:
            basic_conflicts = create_reference_index(db, archives, geographic)
            refs = References(db, geographic, basic_conflicts)
            staged = {}
            for key in targets:
                staged[key] = output_paths(staging, key, month)
                process_dataset(refs, key, archives[key], staged[key], month)
        # 대용량 파일을 복제하지 않고 같은 볼륨에서 게시한다. 기존 결과가 생겼으면 덮어쓰지 않는다.
        published = []
        try:
            for key, paths in targets.items():
                for source, target in zip(staged[key], paths):
                    if os.name == "nt":
                        source.rename(target)
                    else:
                        target.hardlink_to(source)
                    published.append(target)
        except BaseException:
            for target in published:
                target.unlink()
            raise

    for paths in targets.values():
        print(paths[0])


def main(default_dataset="basic"):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", nargs="?", default=default_dataset, choices=(*DATASETS, "all"))
    parser.add_argument("--month", default="202610", help="원본 기준월 YYYYMM")
    parser.add_argument("--raw-dir", type=Path, default=RAW_DIR)
    parser.add_argument("--legal-codes", type=Path, default=RAW_DIR / "국토교통부_전국 법정동_20260630.csv")
    parser.add_argument("--output-dir", type=Path, default=BUILDING_INTERIM)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9]{4}(0[1-9]|1[0-2])", args.month):
        parser.error("--month에는 유효한 YYYYMM을 지정하세요.")
    selected = set(DATASETS) if args.dataset == "all" else {args.dataset}
    run(selected, args.month, args.output_dir, args.raw_dir, args.legal_codes)


if __name__ == "__main__":
    main()
