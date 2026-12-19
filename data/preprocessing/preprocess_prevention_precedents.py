"""판례 목록·본문 전처리 (WBS-045 피해예방 사례, Issue #80).

입력: 수집기 판례 경로(raw/legal/prevention_cases/precedents) 또는 기존 스냅샷 ZIP/폴더
출력 (prevention_cases 실행 폴더 안):
- precedent_records_cleaned.jsonl       판례 1건 = 1레코드
- precedent_text_sections_cleaned.jsonl 판례내용을 【】 표지 기준으로 기계적으로 나눈 구간

원칙
- 판례 ID는 판례일련번호(원천 고유값). 목록의 id(행 번호)는 ID로 쓰지 않는다.
- HTML 원문과 정제 텍스트를 별도 필드로 보존한다.
- 법원명은 공식 매핑표가 없으므로 표준화하지 않고 원문 그대로 둔다 (변형은 검증 보고서에 집계).
- 참조조문은 원문과 줄 목록만 보존한다 (법령 연결은 handling 범위).
- 판례상세링크에서 OC 인증 파라미터를 제거한 상대 경로만 남긴다.
- 위험 유형 선별·법령 판본 연결은 하지 않는다 (handling 범위).
"""

import re
from collections import Counter
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from data.common.redaction import SECRET_PARAMS
from data.preprocessing.prevention_living_common import (
    blank_to_none,
    check_result,
    contains_html,
    has_secret_param,
    html_to_text,
    inherit_restrictions,
    make_id,
    nfc,
    protect_record,
    reconcile,
    residual_pii_check,
    restriction_check,
    source_id_check,
    tracking,
    unique_check,
)

DATASET_ID = "law_precedent_housing_lease"
VERSION = "1.1.0"

LIST_PATTERN = r"(?:^|/)(?:lists/page_(\d+)|목록/list_[^/]*_p(\d+))\.json$"
DETAIL_PATTERN = r"(?:^|/)(?:details|본문)/(\d+)\.json$"

SECTION_MARKER = re.compile(r"【([^】]{1,40})】")

# 목록·본문에 모두 있는 필드 (본문 값을 기본값으로 쓰고 목록 값은 별도 보존)
COMPARED_FIELDS = {
    "사건명": "case_name",
    "사건번호": "case_number",
    "법원명": "court_name",
    "선고일자": "decision_date",
    "사건종류명": "case_type_name",
    "판결유형": "judgment_type",
    "선고": "pronouncement",
}

DESCRIPTIONS = {
    "precedent_serial_number": "판례일련번호 (법제처 원천 고유값, 레코드 식별 기준)",
    "case_number_raw": "사건번호 원문 (복수 사건번호는 원문 그대로)",
    "case_number_parts": "사건번호를 쉼표로만 기계적으로 나눈 목록",
    "decision_date": "선고일자 (YYYY-MM-DD)",
    "court_name_raw": "법원명 원문 (본문 기준, 표준화하지 않음)",
    "court_name_standardization_status": "공식 매핑표 미확보로 표준화하지 않음",
    "holding_html": "판시사항 HTML 원문",
    "holding_text": "판시사항 정제 텍스트",
    "summary_html": "판결요지 HTML 원문",
    "summary_text": "판결요지 정제 텍스트",
    "reference_articles_raw": "참조조문 원문 (법령 연결 안 함)",
    "reference_articles_lines": "참조조문 줄 목록 (<br>·줄바꿈 기준 기계적 분리)",
    "reference_precedents_raw": "참조판례 원문",
    "full_text_html": "판례내용 HTML 원문",
    "full_text": "판례내용 정제 텍스트 (구간 오프셋 기준 문자열)",
    "detail_link_path": "판례상세링크에서 OC 파라미터를 제거한 상대 경로",
    "list_values": "목록 응답의 같은 필드 원문 (본문과 비교용)",
    "list_detail_mismatch_fields": "목록과 본문 값이 다른 필드명",
    "section_label_raw": "【】 안의 원문 표지",
    "section_label": "표지에서 공백을 제거한 값 (의미 분류 아님)",
    "char_start": "full_text 기준 구간 본문 시작 위치 (0부터, 파이썬 문자 단위)",
    "char_end": "full_text 기준 구간 본문 끝 위치 (미포함)",
    "marker_start": "full_text 기준 【 표지 시작 위치",
}


# =========================
# 1. 값 변환
# =========================


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def normalize_date(value):
    """'20240530', '2024.05.30', '2024-05-30' → '2024-05-30'. 형식이 다르면 None."""
    if not isinstance(value, str):
        return None

    digits = re.sub(r"[.\-\s]", "", value.strip())

    if not re.fullmatch(r"\d{8}", digits):
        return None

    year, month, day = int(digits[:4]), int(digits[4:6]), int(digits[6:])

    try:
        from datetime import date
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def remove_secret_params(link):
    """링크에서 OC/serviceKey 파라미터를 제거한다 (중첩·인코딩 형태 포함).

    반환: (정리된 상대/절대 경로, 제거 여부). 전체 URL은 로그로 출력하지 않는다.
    """
    if not link:
        return None, False

    names = {n.lower() for n in SECRET_PARAMS}
    parts = urlsplit(link)
    query = []
    removed = False

    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key.lower() in names:
            removed = True
            continue
        # 값 안에 다시 URL이 들어 있는 경우 (예: returnUrl=...%3FOC%3D...)
        if has_secret_param(unquote(value)):
            value, nested = remove_secret_params(unquote(value))
            removed = removed or nested
        query.append((key, value))

    cleaned = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))

    if has_secret_param(cleaned) or has_secret_param(unquote(cleaned)):
        raise ValueError("판례상세링크 인증 파라미터 제거 실패")

    return cleaned, removed


def reference_lines(raw):
    """참조조문/참조판례 원문을 줄 목록으로 (법령 해석·연결 없음)."""
    if not raw:
        return []
    parts = re.split(r"(?i)<br\s*/?>|\r?\n", raw)
    return [t for t in (html_to_text(p) for p in parts) if t]


def split_sections(full_text):
    """【】 표지 기준 기계적 분할. 표지 앞 본문은 '$preamble' 구간."""
    if not full_text:
        return []

    markers = list(SECTION_MARKER.finditer(full_text))
    sections = []

    def add(label_raw, marker_start, start, end):
        segment = full_text[start:end]
        stripped = segment.strip()
        if not stripped and label_raw == "$preamble":
            return
        lead = len(segment) - len(segment.lstrip())
        sections.append({
            "section_label_raw": label_raw,
            "section_label": re.sub(r"\s+", "", label_raw),
            "marker_start": marker_start,
            "char_start": start + lead,
            "char_end": start + lead + len(stripped),
            "text": stripped,
        })

    first = markers[0].start() if markers else len(full_text)
    add("$preamble", None, 0, first)

    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(full_text)
        add(marker.group(1), marker.start(), marker.end(), end)

    return sections


# =========================
# 2. 전처리
# =========================


def load_lists(bundle):
    """목록 페이지 → (항목 목록, 페이지 정보). 항목은 (파일, 페이지, 페이지 내 순번, item)."""
    entries, pages = [], []

    for file, matched in bundle.match(LIST_PATTERN):
        page_no = int(matched.group(1) or matched.group(2))
        payload = file.json().get("PrecSearch") or {}
        items = as_list(payload.get("prec"))
        pages.append({
            "file": file.name,
            "page": page_no,
            "total_count_raw": payload.get("totalCnt"),
            "item_count": len(items),
        })
        for position, item in enumerate(items, 1):
            entries.append((file, page_no, position, item))

    entries.sort(key=lambda e: (e[1], e[2]))
    return entries, sorted(pages, key=lambda p: p["page"])


def build(bundle):
    """판례 정제 레코드·구간·거부 목록·검증 결과를 만든다."""
    collection_type = bundle.info["source_collection_type"]
    entries, pages = load_lists(bundle)
    details = {m.group(1): f for f, m in bundle.match(DETAIL_PATTERN)}

    records, sections, rejected = [], [], []
    seen = {}
    counts = Counter()
    court_variants = Counter()
    mismatch_counter = Counter()
    link_removed = 0
    conflicting_duplicates = []

    for list_file, page_no, position, item in entries:
        counts["input"] += 1
        serial = str(item.get("판례일련번호") or "").strip()
        list_locator = f"{list_file.name}#prec[{position}]"

        if not serial.isdigit():
            counts["rejected"] += 1
            rejected.append(reject(list_file, list_locator, None, "MISSING_PRECEDENT_SERIAL"))
            continue

        if serial in seen:
            counts["duplicate"] += 1
            if seen[serial] != item:
                conflicting_duplicates.append(serial)
            continue
        seen[serial] = item

        detail_file = details.get(serial)
        if detail_file is None:
            counts["rejected"] += 1
            rejected.append(reject(list_file, list_locator, serial, "MISSING_DETAIL"))
            continue

        try:
            detail = detail_file.json().get("PrecService")
        except ValueError:
            detail = None

        if not isinstance(detail, dict):
            counts["rejected"] += 1
            rejected.append(reject(detail_file, detail_file.name, serial, "MALFORMED_DETAIL"))
            continue

        if str(detail.get("판례정보일련번호") or "").strip() != serial:
            counts["rejected"] += 1
            rejected.append(reject(detail_file, detail_file.name, serial, "DETAIL_ID_MISMATCH"))
            continue

        record, record_sections, removed = build_record(
            serial, item, detail, list_file, page_no, position, detail_file, collection_type
        )
        link_removed += removed
        court_variants[record["court_name_raw"]] += 1
        mismatch_counter.update(record["list_detail_mismatch_fields"])
        records.append(record)
        sections.extend(record_sections)
        counts["accepted"] += 1

    orphan_details = sorted(set(details) - set(seen))

    results = validate(records, sections, pages, counts, orphan_details)
    results.update(completeness(bundle, entries, details, seen, records, rejected, pages, conflicting_duplicates))
    stats = {
        "list_pages": pages,
        "detail_file_count": len(details),
        "orphan_detail_count": len(orphan_details),
        "court_name_variants": dict(court_variants.most_common()),
        "conflicting_duplicate_ids": len(conflicting_duplicates),
        "list_detail_mismatch_counts": dict(mismatch_counter),
        "detail_links_with_secret_param_removed": link_removed,
        "empty_field_counts": dict(Counter(
            f for r in records for f in r["empty_source_fields"]
        )),
        "pii_candidate_records": sum(1 for r in records if r["pii_candidate_count"]),
        "pii_detected_records": sum(1 for r in records if r["pii_detected_counts"]),
        "pii_masked_total": sum(sum(r["pii_masked_counts"].values()) for r in records),
        "pii_residual_total": sum(r["pii_residual_count"] for r in records),
    }
    used = [f for f, _ in bundle.match(LIST_PATTERN)] + [details[s] for s in seen if s in details]

    return {
        "precedent_records_cleaned.jsonl": records,
        "precedent_text_sections_cleaned.jsonl": sections,
    }, rejected, results, stats, used


def reject(file, locator, serial, reason):
    return {
        "source_dataset_id": DATASET_ID,
        "source_file_name": file.name,
        "source_version": file.sha256,
        "source_locator": locator,
        "source_record_id": serial,
        "reason_code": reason,
        "preprocessing_version": VERSION,
    }


def build_record(serial, item, detail, list_file, page_no, position, detail_file, collection_type):
    warnings = []

    html_fields = {
        "holding": detail.get("판시사항"),
        "summary": detail.get("판결요지"),
        "full_text": detail.get("판례내용"),
    }
    texts = {key: html_to_text(value) for key, value in html_fields.items()}

    empty = [
        name for name in ("판시사항", "판결요지", "참조조문", "참조판례", "판례내용")
        if blank_to_none(detail.get(name)) is None
    ]
    if "판례내용" in empty:
        warnings.append("EMPTY_FULL_TEXT")

    decision_raw = detail.get("선고일자")
    decision_date = normalize_date(decision_raw)
    if decision_date is None:
        warnings.append("INVALID_DECISION_DATE")

    list_values = {key: item.get(key) for key in COMPARED_FIELDS}
    mismatches = []
    for key in COMPARED_FIELDS:
        left, right = item.get(key), detail.get(key)
        if key == "선고일자":
            left, right = normalize_date(left), normalize_date(right)
        if (left or "") != (right or ""):
            mismatches.append(COMPARED_FIELDS[key])
    if mismatches:
        warnings.append("LIST_DETAIL_VALUE_DIFFERS")

    link, removed = remove_secret_params(item.get("판례상세링크"))

    case_number_raw = detail.get("사건번호")

    record = {
        **tracking(
            DATASET_ID, VERSION,
            record_key=(serial,),
            source_record_id=serial,
            source_file=detail_file,
            locator=detail_file.name,
            warnings=warnings,
        ),
        "source_collection_type": collection_type,
        "list_source_file_name": list_file.name,
        "list_source_version": list_file.sha256,
        "list_page_number": page_no,
        "list_position": position,
        "list_item_id_raw": item.get("id"),
        "precedent_serial_number": serial,
        "case_name": nfc(detail.get("사건명")),
        "case_number_raw": case_number_raw,
        "case_number_parts": [p.strip() for p in (case_number_raw or "").split(",") if p.strip()],
        "decision_date": decision_date,
        "decision_date_raw": decision_raw,
        "court_name_raw": detail.get("법원명"),
        "court_name_standardized": None,
        "court_name_standardization_status": "NOT_STANDARDIZED_NO_OFFICIAL_MAPPING",
        "court_type_code": detail.get("법원종류코드"),
        "case_type_name": detail.get("사건종류명"),
        "case_type_code": detail.get("사건종류코드"),
        "judgment_type": detail.get("판결유형"),
        "pronouncement": blank_to_none(detail.get("선고")),
        "data_source_name": item.get("데이터출처명"),
        "holding_html": blank_to_none(html_fields["holding"]),
        "holding_text": texts["holding"],
        "summary_html": blank_to_none(html_fields["summary"]),
        "summary_text": texts["summary"],
        "reference_articles_raw": blank_to_none(detail.get("참조조문")),
        "reference_articles_lines": reference_lines(detail.get("참조조문")),
        "reference_precedents_raw": blank_to_none(detail.get("참조판례")),
        "reference_precedents_lines": reference_lines(detail.get("참조판례")),
        "full_text_html": blank_to_none(html_fields["full_text"]),
        "full_text": texts["full_text"],
        "full_text_contains_html": contains_html(html_fields["full_text"]),
        "detail_link_path": link,
        "detail_link_secret_param_removed": removed,
        "list_values": list_values,
        "list_detail_mismatch_fields": mismatches,
        "empty_source_fields": empty,
    }

    # 원천 보존 필드·정제 텍스트·하위 dict(list_values)까지 확정 개인정보 패턴 마스킹
    record, pii_warnings = protect_record(record, ("holding_text", "summary_text", "full_text"))
    if pii_warnings:
        record["quality_warnings"] = sorted(set(record["quality_warnings"]) | set(pii_warnings))
        record["quality_status"] = "WARNING" if record["quality_status"] == "PASS" else record["quality_status"]
    if record["pii_residual_count"]:
        record["quality_status"] = "FAIL"

    record_sections = []
    for order, section in enumerate(split_sections(record["full_text"]), 1):
        record_sections.append(inherit_restrictions({
            **tracking(
                DATASET_ID, VERSION,
                record_key=(serial, "section", order),
                source_record_id=serial,
                source_file=detail_file,
                locator=f"{detail_file.name}#판례내용/section:{order}",
            ),
            "source_collection_type": collection_type,
            "precedent_record_id": record["record_id"],
            "precedent_serial_number": serial,
            "section_order": order,
            **section,
            "character_count": len(section["text"]),
            "split_method": "SECTION_MARKER_BRACKET",
        }, record))

    return record, record_sections, int(removed)


def validate(records, sections, pages, counts, orphan_details):
    results = {
        "precedent_count_reconciliation": reconcile("precedents", **{
            "input": counts["input"],
            "accepted": counts["accepted"],
            "duplicate": counts["duplicate"],
            "rejected": counts["rejected"],
            "out_of_scope": 0,
        }),
        "precedent_unique_id": unique_check(records, ("precedent_serial_number",)),
        "section_unique_id": unique_check(sections, ("record_id",)),
        "section_restriction_inherited": restriction_check(sections, records),
    }

    # 목록 totalCnt와 실제 항목 수 비교 (값을 고정하지 않고 원천이 보고한 값과 대조)
    totals = {str(p["total_count_raw"]) for p in pages if p["total_count_raw"] is not None}
    listed = sum(p["item_count"] for p in pages)
    total_errors = []
    if len(totals) != 1:
        total_errors.append("totalCnt 값이 페이지마다 다르거나 없음")
    elif int(next(iter(totals))) != listed:
        total_errors.append(f"totalCnt={next(iter(totals))} listed={listed}")
    results["list_total_count"] = check_result({"total_count_mismatch": total_errors}, listed)

    offsets = []
    by_id = {r["record_id"]: r for r in records}
    for s in sections:
        text = by_id[s["precedent_record_id"]]["full_text"] or ""
        if text[s["char_start"]:s["char_end"]] != s["text"]:
            offsets.append(s["source_locator"])
    results["section_offsets"] = check_result({"offset_mismatch": offsets}, len(sections))

    results["dates_iso"] = check_result(
        {"invalid_decision_date": [r["precedent_serial_number"] for r in records if not r["decision_date"]]},
        len(records),
    )
    results["detail_links_secret_free"] = check_result(
        {"secret_param_remaining": [
            r["precedent_serial_number"] for r in records
            if has_secret_param(r["detail_link_path"] or "")
        ]},
        len(records),
    )
    results["orphan_detail_files"] = {
        "status": "PASS",
        "records": len(orphan_details),
        "errors": {},
        "note": "목록에 없는 본문 파일 수 (입력 건수에 포함하지 않음)",
    }
    return results


def completeness(bundle, entries, details, seen, records, rejected, pages, conflicting_duplicates):
    """필수 원천 완전성 검증 (건수 정산과 별도).

    - 목록·본문 파일이 실제로 입력되었는지 (입력 누락과 공식 0건을 구분)
    - 목록의 모든 판례일련번호에 본문이 있고 ID가 일치하는지 (거부 1건이라도 FAIL)
    - 내용이 다른 중복 ID가 없는지
    - 수집 manifest의 source_id·target_ids와 일치하는지
    """
    totals = {str(p["total_count_raw"]) for p in pages if p["total_count_raw"] is not None}
    reported = int(next(iter(totals))) if len(totals) == 1 else None

    if not pages:
        input_status = "INPUT_MISSING"
    elif reported == 0:
        input_status = "OFFICIAL_ZERO"
    else:
        input_status = "PRESENT"

    results = {
        "precedent_required_input": {
            **check_result({
                "list_files_missing": [] if pages else ["NO_LIST_FILE"],
                "detail_files_missing": [] if details or reported == 0 else ["NO_DETAIL_FILE"],
                # 판례는 필수 원천: 공식 0건이라도 정상 데이터셋으로 승격하지 않는다
                "official_zero_for_required_source": ["totalCnt=0"] if input_status == "OFFICIAL_ZERO" else [],
            }, len(entries)),
            "input_status": input_status,
        },
        "precedent_detail_completeness": check_result({
            "list_ids_without_valid_detail": sorted({r["source_record_id"] or r["source_locator"] for r in rejected})[:20],
            "rejected_count": len(rejected),
            "accepted_not_equal_unique_list_ids": [] if len(records) == len(seen) else [f"{len(records)}!={len(seen)}"],
        }, len(seen)),
        "precedent_conflicting_duplicates": check_result(
            {"conflicting_duplicate_ids": sorted(set(conflicting_duplicates))[:20]}, len(entries)
        ),
        "precedent_source_id": source_id_check(bundle, DATASET_ID),
        "precedent_residual_pii": residual_pii_check(records),
    }

    targets = bundle.info.get("collector_target_ids")
    if bundle.info.get("source_collection_type") == "COLLECTOR_RUN":
        results["precedent_target_ids"] = check_result({
            "target_ids_differ_from_list": [] if targets is not None and sorted(map(str, targets)) == sorted(seen)
            else [f"targets={len(targets or [])} list={len(seen)}"],
        }, len(seen))
    return results


def record_id_for(serial):
    """외부 모듈(생활법령 연결 판례 대조 등)에서 같은 규칙으로 판례 record_id를 만들 때 사용."""
    return make_id(DATASET_ID, serial)
