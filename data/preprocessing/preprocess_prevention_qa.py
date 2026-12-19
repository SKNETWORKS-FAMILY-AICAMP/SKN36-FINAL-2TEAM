"""생활법령 백문백답 전처리 (WBS-045, Issue #80).

입력: 수집기 백문백답 경로(raw/legal/prevention_cases/qa, {대분류}/sub_{중분류}.json)
      또는 기존 스냅샷 ZIP/폴더 (백문백답_{중분류}_{설명}.json)
출력: lifelaw_qa_cleaned.jsonl (질문 1건 = 1레코드, 질문·답변 필드 분리)

원칙
- 중분류 459는 응답 항목에 없는 "요청 파라미터" 값이다. 어디서 확인했는지 함께 기록한다
  (수집 manifest의 요청 파라미터 또는 기존 스냅샷 파일명).
- 답변일(onhunansServiceDt)은 원천에 시간대가 없으므로 시간대를 붙이지 않는다.
- 질문·답변은 각각 HTML 원문과 정제 텍스트를 보존한다.
"""

import re
from collections import Counter
from pathlib import Path

import yaml

from data.preprocessing.prevention_living_common import (
    blank_to_none,
    check_result,
    html_to_text,
    nfc,
    protect_records,
    residual_pii_check,
    source_id_check,
    reconcile,
    tracking,
    unique_check,
)

DATASET_ID = "lifelaw_qa"
VERSION = "1.1.0"

COLLECTOR_PATTERN = r"(?:^|/)(\d+)/sub_(\d+)\.json$"
LEGACY_PATTERN = r"(?:^|/)백문백답_(\d+)_[^/]*\.json$"

SOURCES_YAML = Path(__file__).resolve().parents[1] / "configs" / "sources.yaml"


def expected_request(path=SOURCES_YAML):
    """요청 분류 (대분류, 중분류): sources.yaml lifelaw_qa params (읽기만 함)."""
    config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for source in config.get("sources", []):
        if source.get("source_id") == DATASET_ID:
            params = source["params"]
            return str(params["onhunqnaAstSeq"]), str(params["onhunqueAstSeq"])
    raise ValueError("sources.yaml에 lifelaw_qa params 없음")


DATETIME = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(\.\d{1,6})?$")

KNOWN_FIELDS = {
    "onhunqueSeq", "onhunqnaAstSeq", "onhunqnaAstNm", "onhunqueCatNm", "onhunqueSubjNm",
    "onhunqueCts", "onhunansCts", "onhunansServiceDt",
}

DESCRIPTIONS = {
    "question_seq": "질문 일련번호 (onhunqueSeq, 원천 고유값)",
    "category_ast_seq": "응답 항목의 대분류 번호 (onhunqnaAstSeq)",
    "request_sub_category_seq": "요청 파라미터 중분류 번호 (onhunqueAstSeq). 응답 항목에는 없음",
    "request_sub_category_seq_source": "중분류 번호 확인 근거 (COLLECTOR_MANIFEST_REQUEST 또는 LEGACY_FILE_NAME)",
    "question_html": "질문 원문 (onhunqueCts)",
    "question_text": "질문 정제 텍스트",
    "answer_html": "답변 HTML 원문 (onhunansCts)",
    "answer_text": "답변 정제 텍스트",
    "answer_service_datetime": "답변일시 (원천 값 ISO 형식 변환, 시간대 없음)",
    "answer_service_timezone_status": "원천에 시간대가 없어 부여하지 않음",
}


def items_of(payload):
    body = ((payload or {}).get("response") or {}).get("body") or {}
    items = (body.get("items") or {}).get("item")
    items = [] if items is None else items if isinstance(items, list) else [items]
    return items, body


def local_datetime(value):
    """'2024-05-01 10:00:00.0' → '2024-05-01T10:00:00.000' (시간대 미부여). 형식이 다르면 None."""
    if not isinstance(value, str):
        return None
    matched = DATETIME.match(value.strip())
    if not matched:
        return None
    fraction = (matched.group(3) or ".0")[1:].ljust(3, "0")[:3]
    return f"{matched.group(1)}T{matched.group(2)}.{fraction}"


def find_files(bundle):
    """(파일, 대분류 요청값, 중분류 요청값, 근거) 목록."""
    found = []
    request = ((bundle.info.get("collector_request") or {}).get("params") or {})

    for file, matched in bundle.match(COLLECTOR_PATTERN):
        ast, sub = matched.group(1), matched.group(2)
        if request and str(request.get("onhunqueAstSeq")) != sub:
            raise ValueError("수집 manifest 요청 파라미터와 파일명의 중분류가 다름")
        source = "COLLECTOR_MANIFEST_REQUEST" if request else "COLLECTOR_FILE_PATH"
        found.append((file, ast, sub, source))

    for file, matched in bundle.match(LEGACY_PATTERN):
        found.append((file, None, matched.group(1), "LEGACY_FILE_NAME"))

    return found


def request_checks(bundle, files, records, totals, expected):
    """요청 분류 84/459 일치와 입력 상태 (파일 누락 / 공식 0건 / 정상)."""
    ast, sub = expected
    request = ((bundle.info.get("collector_request") or {}).get("params") or {})
    errors = []

    if bundle.info.get("source_collection_type") == "COLLECTOR_RUN":
        if (str(request.get("onhunqnaAstSeq")), str(request.get("onhunqueAstSeq"))) != (ast, sub):
            errors.append("collector_request_params")
    for file, request_ast, request_sub, _ in files:
        if request_sub != sub or (request_ast is not None and request_ast != ast):
            errors.append(f"file_request:{file.name}")
    if any(r["category_ast_seq"] != ast for r in records):
        errors.append("item_category_ast_seq")

    if not files:
        input_status = "INPUT_MISSING"
    elif not any(actual for _, _, actual in totals):
        input_status = "OFFICIAL_ZERO"
    else:
        input_status = "PRESENT"

    return {
        "qa_request_category": check_result({"request_category_mismatch": errors}, len(files)),
        "qa_required_input": {
            # 백문백답 84/459는 필수 원천: 공식 0건도 정상 데이터셋으로 승격하지 않는다
            **check_result({"required_input": [] if input_status == "PRESENT" else [input_status]}, len(records)),
            "input_status": input_status,
        },
    }


def build(bundle, expected=None):
    collection_type = bundle.info["source_collection_type"]
    records, rejected = [], []
    counts = Counter()
    totals = []
    seen = set()

    files = find_files(bundle)

    for file, request_ast, request_sub, request_source in files:
        items, body = items_of(file.json())
        totals.append((file.name, body.get("totalCount"), len(items)))

        for row, item in enumerate(items, 1):
            counts["input"] += 1
            locator = f"{file.name}#item[{row}]"
            seq = str(item.get("onhunqueSeq") or "").strip()

            if not seq:
                counts["rejected"] += 1
                rejected.append({
                    "source_dataset_id": DATASET_ID,
                    "source_file_name": file.name,
                    "source_version": file.sha256,
                    "source_locator": locator,
                    "source_record_id": None,
                    "reason_code": "MISSING_QUESTION_SEQ",
                    "preprocessing_version": VERSION,
                })
                continue
            if seq in seen:
                counts["duplicate"] += 1
                continue
            seen.add(seq)

            warnings = []
            if request_ast is not None and str(item.get("onhunqnaAstSeq")) != request_ast:
                warnings.append("CATEGORY_DIFFERS_FROM_REQUEST")

            question_html = blank_to_none(item.get("onhunqueCts"))
            answer_html = blank_to_none(item.get("onhunansCts"))
            question_text = html_to_text(question_html)
            answer_text = html_to_text(answer_html)
            if not question_text:
                warnings.append("EMPTY_QUESTION")
            if not answer_text:
                warnings.append("EMPTY_ANSWER")

            dt_raw = item.get("onhunansServiceDt")
            dt = local_datetime(dt_raw)
            if dt_raw and dt is None:
                warnings.append("INVALID_ANSWER_DATETIME")

            counts["accepted"] += 1
            records.append({
                **tracking(
                    DATASET_ID, VERSION,
                    record_key=("qa", seq),
                    source_record_id=seq,
                    source_file=file,
                    locator=locator,
                    row_number=row,
                    warnings=warnings,
                ),
                "source_collection_type": collection_type,
                "question_seq": seq,
                "category_ast_seq": blank_to_none(str(item.get("onhunqnaAstSeq") or "")),
                "category_ast_name": nfc(blank_to_none(item.get("onhunqnaAstNm"))),
                "request_category_ast_seq": request_ast,
                "request_sub_category_seq": request_sub,
                "request_sub_category_seq_source": request_source,
                "category_name": nfc(blank_to_none(item.get("onhunqueCatNm"))),
                "subject": nfc(blank_to_none(item.get("onhunqueSubjNm"))),
                "question_html": question_html,
                "question_text": question_text,
                "answer_html": answer_html,
                "answer_text": answer_text,
                "answer_service_datetime_raw": dt_raw,
                "answer_service_datetime": dt,
                "answer_service_timezone_status": "NOT_PROVIDED_NO_TIMEZONE_ASSIGNED",
                "other_source_fields": {
                    k: v for k, v in item.items()
                    if k not in KNOWN_FIELDS and blank_to_none(v) is not None
                },
                "empty_other_source_fields": sorted(
                    k for k, v in item.items() if k not in KNOWN_FIELDS and blank_to_none(v) is None
                ),
            })

    # 질문·답변·제목·기타 보존 필드(하위 dict 포함) 확정 개인정보 마스킹
    records = protect_records(records, ("question_text", "answer_text"))

    total_errors = [
        f"{name}: totalCount={total} items={actual}"
        for name, total, actual in totals
        if total is None or int(total) != actual
    ]

    results = {
        "qa_count_reconciliation": reconcile("qa", input=counts["input"], accepted=counts["accepted"],
                                             duplicate=counts["duplicate"], rejected=counts["rejected"],
                                             out_of_scope=0),
        "qa_unique_id": unique_check(records, ("question_seq",)),
        "qa_source_total_count": check_result({"total_count_mismatch": total_errors}, len(records)),
        "qa_input_file_found": check_result({"no_qa_file": [] if files else ["NONE"]}, len(files)),
        "qa_source_id": source_id_check(bundle, DATASET_ID),
        "qa_residual_pii": residual_pii_check(records),
    }
    results.update(request_checks(bundle, files, records, totals, expected or expected_request()))
    stats = {
        "files": [{"name": n, "total_count": t, "items": a} for n, t, a in totals],
        "request_sub_category_sources": sorted({f[3] for f in files}),
        "counts": dict(counts),
        "pii_candidate_records": sum(1 for r in records if r["pii_candidate_count"]),
        "pii_detected_records": sum(1 for r in records if r["pii_detected_counts"]),
        "pii_masked_total": sum(sum(r["pii_masked_counts"].values()) for r in records),
        "pii_residual_total": sum(r["pii_residual_count"] for r in records),
    }

    return {"lifelaw_qa_cleaned.jsonl": records}, rejected, results, stats, [f[0] for f in files]
