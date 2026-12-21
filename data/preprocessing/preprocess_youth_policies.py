"""청년정책 원본(JSON)을 정책당 한 줄인 JSONL로 정제한다. 정책 내용은 바꾸지 않는다.

실행: python -m data.preprocessing.preprocess_youth_policies
"""

import argparse
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from data.common.manifest import now_kst, write_json_atomic
from data.common.promotion import DATA, require
from data.common.redaction import assert_no_secret
from data.common.validation import check_counts
from data.preprocessing.prevention_living_common import make_id, mask_confirmed_pii, nfc, sha256_bytes

DATASET = "youth_policy"
VERSION = "1.0.0"
SOURCE_NAME = "mvp_policies_37_v0.5.2_corrected.json"
RAW = Path("storage/raw/policy") / SOURCE_NAME
CLEANED = Path("storage/interim/policy/youth_policies_cleaned.jsonl")
REFERENCE = Path("storage/interim/policy/youth_policies_reference.json")
REJECTED = Path("storage/rejected/youth_policy/preprocessing/rejected_records.jsonl")
REPORT = Path("validation/youth_policy/preprocessing/preprocessing_report.json")

RENAME = {"fhi_policy_id": "policy_id", "agency": "provider_name"}
REQUIRED = ("fhi_policy_id", "policy_name", "agency", "region_scope", "source_url", "raw_eligibility_text",
            "raw_benefit_text", "needs_human_check", "application_period", "rule_struct")
IN_SCOPE = {"전국", "서울특별시"}
OUT_OF_SCOPE = {"경기도", "인천광역시"}
NO_PERIOD_TYPES = {"rolling", "linked"}  # 신청 기간이 원래 없는 유형

# AI가 사람 이름으로 잘못 적은 서명이라 결과에 넣지 않는다.
DROP_KEYS = {"original_human_verified_by", "original_human_verified_at"}
# 자격조건의 ref/max_ref가 가리키는 기준표 (DH-043 담당자가 쓴다)
REFERENCE_KEYS = (
    "version", "generated_at", "reference_tables_2026", "reference_tables_2027", "reference_key_map",
    "schema_notes_v040", "schema_notes_v041", "schema_notes_v050", "schema_notes_v051",
)
LOCAL_PATH = re.compile(r"[A-Za-z]:[\\/]+Users|/(?:home|Users)/", re.I)
PROJECT_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/].*?[\\/](data[\\/].+)", re.I)


def dumps(value):
    return json.dumps(value, ensure_ascii=False)


def write_jsonl(path, rows):
    """임시 파일에 다 쓴 뒤에만 기존 파일과 바꾼다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.tmp")
    try:
        temp.write_text("".join(dumps(row) + "\n" for row in rows), encoding="utf-8", newline="\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def reviewer_names(value):
    if isinstance(value, dict):
        name = value.get("verified_by")
        return ({name} if isinstance(name, str) else set()).union(*map(reviewer_names, value.values()))
    if isinstance(value, list):
        return set().union(*map(reviewer_names, value))
    return set()


def sanitize(value, names, changes):
    """내 PC 경로, 확인자 이름, 개인 연락처를 뺀다."""
    if isinstance(value, dict):
        changes["잘못된 서명 칸 제외"] += len(DROP_KEYS & value.keys())
        return {k: sanitize(v, names, changes) for k, v in value.items() if k not in DROP_KEYS}
    if isinstance(value, list):
        return [sanitize(item, names, changes) for item in value]
    if not isinstance(value, str):
        return value
    if LOCAL_PATH.search(value):
        match = PROJECT_PATH.fullmatch(value)
        value = match[1].replace("\\", "/") if match else re.split(r"[\\/]", value)[-1]
        changes["내 PC 경로 제거"] += 1
    for name in names:
        value, count = re.subn(re.escape(name) + "님?", "검토자", value)
        changes["확인자 이름 가림"] += count
    value, masked = mask_confirmed_pii(value)
    changes["개인 연락처 가림"] += sum(masked.values())
    return nfc(value).strip()


def check_safe(value, names):
    text = dumps(value)
    require(not LOCAL_PATH.search(text.replace("\\\\", "\\")), "결과에 내 PC 경로가 남아 있습니다.")
    require(not any(name in text for name in names), "결과에 확인자 이름이 남아 있습니다.")
    assert_no_secret(text)


def split_datetime(period, edge):
    """'2026-05-06T10:00'을 (날짜, 시각, 상태)로 나눈다. 시각이 없으면 NULL이다."""
    value = period.get(edge)
    if not value:
        return None, None, "NOT_APPLICABLE" if period["type"] in NO_PERIOD_TYPES else "NOT_PROVIDED"
    day, _, clock = value.partition("T")
    try:
        require(not clock or re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", clock), "Invalid time")
        return date.fromisoformat(day).isoformat(), clock or None, "VALID"
    except ValueError:
        return None, None, "INVALID_VALUE"


def build_record(policy, index, source):
    region = policy["region_scope"]
    require(region in IN_SCOPE | OUT_OF_SCOPE, f"처음 보는 지역입니다: {region}")
    period = {}
    for edge in ("start", "end"):
        day, clock, status = split_datetime(policy["application_period"], edge)
        period |= {f"application_{edge}_date": day, f"application_{edge}_time": clock,
                   f"application_{edge}_date_status": status}
    unverified = policy["needs_human_check"]
    return {
        **{RENAME.get(k, k): v for k, v in policy.items()}, **period,
        "processing_status": "ACCEPTED" if region in IN_SCOPE else "OUT_OF_SCOPE",
        "human_check_status": "UNVERIFIED" if unverified else "NOT_FLAGGED",
        "quality_status": "WARNING" if unverified else "PASS",
        **source,
        "source_record_id": policy["fhi_policy_id"],
        "source_row_number": None,  # JSON이라 행 번호가 없다. 위치는 source_locator에 있다.
        "source_locator": f"$.policies[{index}]",
        "preprocessing_version": VERSION,
        "record_id": make_id(DATASET, policy["fhi_policy_id"], source["source_data_version"]),
    }


def run(root=DATA, raw=RAW):
    root = Path(root)
    content = (root / raw).read_bytes()
    data = json.loads(content.decode("utf-8-sig"))
    metadata, policies = data["metadata"], data["policies"]
    require(policies and len(policies) == metadata["total_policies"], "정책 건수가 원본 metadata와 다릅니다.")

    names, changes = reviewer_names(data), Counter()
    source = {"source_dataset_id": DATASET, "source_file_name": Path(raw).name,
              "source_version": sha256_bytes(content), "source_data_version": metadata["version"]}
    records, rejected, seen = [], [], {}
    for index, policy in enumerate(policies):
        missing = [name for name in REQUIRED if policy.get(name) in (None, "")]
        policy = sanitize(policy, names, changes)
        locator = {"source_file_name": Path(raw).name, "source_locator": f"$.policies[{index}]"}
        key = policy.get("fhi_policy_id")
        if missing:
            rejected.append({**locator, "processing_status": "REJECTED", "reason": f"NOT_PROVIDED:{','.join(missing)}"})
        elif key in seen:
            require(seen[key] == policy, f"정책 ID가 같은데 내용이 다릅니다: {key}")
            rejected.append({**locator, "processing_status": "DUPLICATE", "reason": f"IDENTICAL:{key}"})
        else:
            seen[key] = policy
            records.append(build_record(policy, index, source))

    reference = {"source": source,
                 **sanitize({k: metadata[k] for k in REFERENCE_KEYS if k in metadata}, names, Counter())}
    for value in (records, rejected, reference):
        check_safe(value, names)

    statuses = Counter(row["processing_status"] for row in records + rejected)
    counts = {name: statuses[name] for name in ("ACCEPTED", "DUPLICATE", "OUT_OF_SCOPE", "REJECTED")}
    require(check_counts(len(policies), **counts), "입력 건수와 처리 건수의 합이 다릅니다.")

    report = {
        "dataset_id": DATASET, "preprocessing_version": VERSION, "processed_at": now_kst(),
        "status": "WARNING" if rejected else "PASS",
        "input": {"path": Path(raw).as_posix(), "sha256": source["source_version"], "records": len(policies)},
        "counts": counts,
        "region_counts": dict(Counter(row["region_scope"] for row in records)),
        "human_check_counts_in_scope": dict(Counter(
            row["human_check_status"] for row in records if row["processing_status"] == "ACCEPTED")),
        "sanitized": dict(changes),
        "outputs": [CLEANED.as_posix(), REFERENCE.as_posix(), REJECTED.as_posix()],
    }
    write_jsonl(root / CLEANED, records)
    write_json_atomic(root / REFERENCE, reference)
    write_jsonl(root / REJECTED, rejected)
    write_json_atomic(root / REPORT, report)
    return report


def main():
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    report = run()
    print(f"청년정책 전처리 {report['status']}: 입력 {report['input']['records']} = {report['counts']}")


if __name__ == "__main__":
    main()
