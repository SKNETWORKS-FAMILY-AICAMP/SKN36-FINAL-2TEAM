"""공공임대 모집공고(C09) 최신 정상 수집분을 칸 이름·형식만 정리한 전처리 파일로 만든다.

실행(레포 루트에서): python -m data.preprocessing.preprocess_public_rental_notices
보통은 data.handling.policy.run_public_rental_handling이 함께 실행한다.

- 원본은 고치지 않는다. 바꿀 수 없는 값은 지어내지 않고 NULL과 상태 코드(_status)로 남긴다.
- 한 행은 공고 1건의 공급 1줄이다. 단지 번호(houseSn)가 있으면 단지 1곳, 0이면 단지 없이 시군구별로 묶인
  공급(매입임대·전세임대)이다. 공고와 공급을 나누는 일은 핸들링이 한다.
- 서울 밖임이 확인된 행은 OUT_OF_SCOPE로 표시만 하고 지우지 않는다.
"""

import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import load_latest_success, now_kst, sha256_file, verify_files, write_json_atomic

DATASET = "public_rental_notices"
VERSION = "1.0.0"
DATA = Path(__file__).resolve().parents[1]
RAW_DIR = Path("storage/raw/policy") / DATASET  # 아래 경로는 모두 data 폴더 기준
CLEANED = Path("storage/interim/policy") / f"{DATASET}_cleaned.parquet"
REJECTED = Path("storage/rejected") / DATASET / "preprocessing" / "rejected_records.jsonl"
REPORT = Path("validation") / DATASET / "preprocessing" / "preprocessing_report.json"

# 원본 칸 -> (전처리 칸, 형식). 여기에 없는 칸은 버리지 않고 extra_fields_json에 둔다.
COLUMN_MAP = {
    "pblancId": ("notice_id", "text"),
    "houseSn": ("house_serial_no", "id"),
    "beforePblancId": ("previous_notice_id", "text"),
    "pblancNm": ("notice_title", "text"),
    "sttusNm": ("notice_status", "text"),
    "suplyInsttNm": ("provider_name", "text"),
    "suplyTyNm": ("supply_type_name", "text"),
    "houseTyNm": ("house_type_name", "text"),
    "rcritPblancDe": ("published_at", "date"),
    "beginDe": ("application_start_date", "date"),
    "endDe": ("application_end_date", "date"),
    "przwnerPresnatnDe": ("winner_announcement_date", "date"),
    "hsmpNm": ("complex_name", "text"),
    "brtcNm": ("sido_name", "text"),
    "signguNm": ("sigungu_name", "text"),
    "fullAdres": ("address", "text"),
    "rnCodeNm": ("road_name", "text"),
    "refrnLegaldongNm": ("reference_legal_dong_name", "text"),
    "pnu": ("pnu", "pnu"),
    "sumSuplyCo": ("supply_unit_count", "int"),
    "suplyHoCo": ("jeonse_lease_supply_unit_count", "count"),  # 전세임대는 "2250호"처럼 글자로 온다
    "totHshldCo": ("total_household_count", "int"),
    "heatMthdNm": ("heating_method_name", "text"),
    "rentGtn": ("min_deposit", "int"),
    "enty": ("min_down_payment", "int"),
    "prtpay": ("min_interim_payment", "int"),
    "surlus": ("min_balance_payment", "int"),
    "mtRntchrg": ("min_monthly_rent", "int"),
    "refrnc": ("inquiry", "text"),
    "url": ("notice_url", "text"),
    "pcUrl": ("myhome_pc_url", "text"),
    "mobileUrl": ("myhome_mobile_url", "text"),
}
# 응답 구조가 바뀌었는지 보는 칸. 수집분 전체에 한 번도 없으면 멈춘다.
REQUIRED = ("pblancId", "pblancNm", "brtcNm", "beginDe", "endDe")

SEOUL = {"서울특별시", "서울"}
STATUSES = ("VALID", "NOT_PROVIDED", "INVALID_VALUE")

# 문의처 등에 개인 휴대전화·이메일이 섞여 있으면 가린다. 기관 대표번호(1600-, 02-)는 남긴다.
PERSONAL = re.compile(r"01[016789][-.\s]?\d{3,4}[-.\s]?\d{4}|[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
MASK = "REMOVED"

TYPES = {"text": pa.string(), "id": pa.string(), "pnu": pa.string(), "date": pa.date32(), "int": pa.int64(),
         "count": pa.int64()}
COUNT = re.compile(r"([\d,]+)\s*(?:호|세대)?(.*)", re.S)
SCHEMA = pa.schema([
    *[field for target, kind in COLUMN_MAP.values()
      for field in ((target, TYPES[kind]), (f"{target}_status", pa.string()))],
    ("jeonse_lease_supply_note", pa.string()),
    ("extra_fields_json", pa.string()),
    pa.field("supply_level", pa.string(), nullable=False),
    pa.field("processing_status", pa.string(), nullable=False),
    pa.field("region_status", pa.string(), nullable=False),
    pa.field("quality_status", pa.string(), nullable=False),
    ("quality_flags", pa.list_(pa.string())),
    pa.field("collected_at", pa.string(), nullable=False),
    pa.field("source_dataset_id", pa.string(), nullable=False),
    pa.field("source_file_name", pa.string(), nullable=False),
    pa.field("source_record_id", pa.string(), nullable=False),
    pa.field("source_row_number", pa.int64(), nullable=False),
    pa.field("source_locator", pa.string(), nullable=False),
    pa.field("source_version", pa.string(), nullable=False),
    pa.field("preprocessing_version", pa.string(), nullable=False),
    pa.field("record_id", pa.string(), nullable=False),
])


def require(ok, message):
    if not ok:
        raise ValueError(message)


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def digest(value):
    return hashlib.sha256(dumps(value).encode("utf-8")).hexdigest()


def nfc(value):
    if value is None:
        return None
    text = unicodedata.normalize("NFC", str(value)).strip()
    return text or None


def convert(value, kind):
    """(정제값, 상태). 바꿀 수 없는 값은 NULL로 둔다."""
    text = nfc(value)
    if text is None:
        return None, "NOT_PROVIDED"
    if kind == "text":
        return text, "VALID"
    if kind == "id":
        return text.removesuffix(".0"), "VALID"
    if kind == "pnu":
        return (text, "VALID") if text.isascii() and text.isdigit() and len(text) == 19 else (None, "INVALID_VALUE")
    if kind == "date":
        for pattern in ("%Y%m%d", "%Y-%m-%d", "%Y.%m.%d"):
            try:
                return datetime.strptime(text, pattern).date(), "VALID"
            except ValueError:
                pass
        return None, "INVALID_VALUE"
    if kind == "count":  # 앞의 숫자만 호수로 읽고, 뒤에 붙은 설명은 build_record가 따로 남긴다
        match = COUNT.fullmatch(text)
        return (int(match[1].replace(",", "")), "VALID") if match else (None, "INVALID_VALUE")
    number = text.replace(",", "").removesuffix(".0")
    if number.isascii() and number.isdigit():
        return int(number), "VALID"
    return None, "INVALID_VALUE"


def scope(sido):
    """시도 이름이 서울이 아니면 범위 밖(새 이름이 생겨도 서울만 고르면 된다). 시도가 비어 있으면 단정하지 않는다."""
    if sido in SEOUL:
        return "ACCEPTED", "IN_SCOPE"
    if sido:
        return "OUT_OF_SCOPE", "OUT_OF_SCOPE"
    return "ACCEPTED", "UNVERIFIED"


def latest_snapshot(root):
    """latest_success가 가리키는 수집 파일. 파일이 바뀌었으면 멈춘다."""
    base = root / RAW_DIR
    manifest = load_latest_success(base)
    require(manifest is not None, f"정상 수집 기록이 없습니다: data/{RAW_DIR.as_posix()}/latest_success.json. "
                                  "먼저 python -m data.collection.collect_public_rental_notices 를 실행해 주세요.")
    require(not verify_files(base, manifest["files"]), "수집 파일이 manifest와 다릅니다.")
    path = base / manifest["files"][0]["path"]
    data = json.loads(path.read_text(encoding="utf-8"))
    require(data["dataset_id"] == DATASET and len(data["items"]) == data["total_count"] and data["items"],
            f"수집 파일의 건수나 이름이 맞지 않습니다: {path.name}")
    fields = {name for item in data["items"] for name in item}
    missing = [name for name in REQUIRED if name not in fields]
    require(not missing, f"응답 구조가 바뀌었습니다. 필수 칸 없음: {missing}")
    return path.relative_to(root), data, fields


def mask(value, counter, target):
    hidden = len(PERSONAL.findall(value))
    counter[target] += hidden
    return PERSONAL.sub(MASK, value) if hidden else value


def build_record(item, index, key, snapshot, masked):
    record, flags = {}, []
    for source, (target, kind) in COLUMN_MAP.items():
        value, status = convert(item.get(source), kind)
        if kind == "text" and value is not None:
            value = mask(value, masked, target)
        if status == "INVALID_VALUE":
            flags.append(f"INVALID_VALUE:{target}")
        record[target], record[f"{target}_status"] = value, status

    start, end = record["application_start_date"], record["application_end_date"]
    if start and end and end < start:
        flags.append("CONFLICT:application_period")
    status, region = scope(record["sido_name"])
    if region == "UNVERIFIED":
        flags.append("UNVERIFIED:sido_name")
    note = COUNT.fullmatch(nfc(item.get("suplyHoCo")) or "")
    record["jeonse_lease_supply_note"] = nfc(note[2]) if note else None
    extra = {name: value for name, value in item.items() if name not in COLUMN_MAP}
    record.update({
        "extra_fields_json": dumps(extra) if extra else None,
        "supply_level": "AREA" if record["house_serial_no"] in (None, "0") else "COMPLEX",
        "processing_status": status, "region_status": region,
        "quality_status": "WARNING" if flags else "PASS", "quality_flags": flags,
        "collected_at": snapshot["collected_at"],
        "source_dataset_id": DATASET, "source_file_name": snapshot["file_name"],
        "source_record_id": key, "source_row_number": index + 1, "source_locator": f"$.items[{index}]",
        "source_version": snapshot["sha256"], "preprocessing_version": VERSION,
        "record_id": digest([DATASET, key, snapshot["sha256"]]),
    })
    return record


def source_key(notice, item):
    """단지 행은 공고+단지 번호로 구분한다. 단지 번호가 0인 시군구별 공급은 같은 시군구가 여러 줄일 수 있어
    (2026-12-21 첫 수집: 시군구가 빈 줄이 공급 수만 다르게 여러 개) 행 내용의 해시를 붙여 구분한다."""
    house = convert(item.get("houseSn"), "id")[0]
    if house not in (None, "0"):
        return f"{notice}|{house}"
    area = "|".join(nfc(item.get(name)) or "" for name in ("brtcNm", "signguNm"))
    return f"{notice}|0|{area}|{digest(item)[:12]}"


def classify(items):
    """모든 행에 판정을 하나씩 준다. 같은 행이 똑같이 두 번 오면 하나만 남기고, 같은 단지인데 내용이 다르면 모두 격리한다."""
    groups, rejected = defaultdict(list), []
    for index, item in enumerate(items):
        notice = nfc(item.get("pblancId"))
        if notice is None:
            rejected.append({"source_locator": f"$.items[{index}]", "processing_status": "REJECTED",
                             "reason": "NOT_PROVIDED:pblancId"})
            continue
        groups[source_key(notice, item)].append((index, item))

    kept = []
    for key, rows in groups.items():
        if len({dumps(item) for _, item in rows}) > 1:
            rejected += [{"source_locator": f"$.items[{index}]", "processing_status": "REJECTED",
                          "source_record_id": key, "reason": "CONFLICT:source_key"} for index, _ in rows]
            continue
        kept.append((rows[0][0], rows[0][1], key))
        rejected += [{"source_locator": f"$.items[{index}]", "processing_status": "DUPLICATE",
                      "source_record_id": key, "reason": "IDENTICAL", "kept_locator": f"$.items[{rows[0][0]}]"}
                     for index, _ in rows[1:]]
    return sorted(kept), rejected


def run(root=DATA):
    """전처리 파일을 쓰고 보고서를 돌려준다. 실행할 때마다 바뀌는 값은 parquet에 넣지 않는다."""
    root = Path(root).resolve()
    raw, data, fields = latest_snapshot(root)
    snapshot = {"file_name": raw.as_posix(), "sha256": sha256_file(root / raw), "collected_at": data["collected_at"]}
    kept, rejected = classify(data["items"])
    masked = Counter()
    records = [build_record(item, index, key, snapshot, masked) for index, item, key in kept]
    require(records, "정상 공고가 한 건도 없습니다.")
    require(len({r["record_id"] for r in records}) == len(records), "record_id가 중복됩니다.")

    statuses = Counter(r["processing_status"] for r in records + rejected)
    require(sum(statuses.values()) == len(data["items"]), "입력 건수와 처리 건수의 합이 다릅니다.")
    table = pa.Table.from_pylist(records, schema=SCHEMA)
    table.validate(full=True)
    output = root / CLEANED
    output.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, output, compression="zstd")
    require(pq.ParquetFile(output).read().equals(table), "전처리 파일 저장 확인 실패")

    rejected_path = root / REJECTED
    rejected_path.parent.mkdir(parents=True, exist_ok=True)
    rejected_path.write_text("".join(dumps(row) + "\n" for row in rejected), encoding="utf-8")

    report = {
        "dataset_id": DATASET, "preprocessing_version": VERSION, "processed_at": now_kst(),
        "input": {"path": raw.as_posix(), "sha256": snapshot["sha256"], "collected_at": data["collected_at"],
                  "records": len(data["items"]), "request_params": data.get("request_params"),
                  "unmapped_fields": sorted(fields - set(COLUMN_MAP)),
                  "absent_fields": sorted(set(COLUMN_MAP) - fields)},
        "counts": {"input": len(data["items"]), **dict(sorted(statuses.items()))},
        "output": {"path": CLEANED.as_posix(), "rows": len(records)},
        "sido_counts": dict(sorted(Counter(r["sido_name"] or "(없음)" for r in records).items())),
        "null_rate_pct": {target: round(100 * sum(r[target] is None for r in records) / len(records), 2)
                          for target, _ in COLUMN_MAP.values()},
        "quality_flags": dict(sorted(Counter(f for r in records for f in r["quality_flags"]).items())),
        "personal_info_masked": dict(sorted((+masked).items())),
    }
    write_json_atomic(root / REPORT, report)
    return report


def main():
    report = run()
    print(f"공공임대 전처리: {report['counts']} → {report['output']['rows']}행")
    if report["input"]["unmapped_fields"]:
        print(f"처음 보는 칸(extra_fields_json에 보관): {report['input']['unmapped_fields']}")


if __name__ == "__main__":
    main()
