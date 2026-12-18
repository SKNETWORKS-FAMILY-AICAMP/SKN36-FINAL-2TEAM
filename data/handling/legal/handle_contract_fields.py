import re
import sys
from collections import Counter

from data.handling.legal.common import (
    STAGING_DIR, VERSION, read_jsonl,
    write_jsonl, make_id, validate_ids,
)
from data.handling.legal.handle_contract_clauses import CONTRACT_STAGING

FIELD_GROUPS = {
    "property": [
        "소재지", "지목", "면적", "구조‧용도",
        "임차할부분", "계약의종류", "미납국세･지방세",
        "선순위확정일자현황", "확정일자부여란",
    ],
    "payment": [
        "보증금", "계약금", "중도금", "잔금",
        "차임(월세)", "입금계좌", "관리비",
        "일반관리비", "전기료", "수도료", "가스사용료",
        "난방비", "인터넷사용료", "TV사용료", "기타관리비",
    ],
    "repair": [
        "수리필요시설", "수리완료시기", "미수리한경우",
    ],
    "party": [
        "주소", "주민등록번호", "전화", "성명",
        "대리인", "사무소소재지", "사무소명칭",
        "등록번호", "서명및날인",
    ],
    "period": ["임대차기간"],
}


def compact(text):
    return re.sub(r"\s+", "", text)


def base(master, sources, kind, key):
    ids = sorted({r["record_id"] for r in sources})

    return {
        "handled_record_id": make_id(
            kind, master["document_version"], key
        ),
        "document_id": master["document_id"],
        "document_version": master["document_version"],
        "edition_label_date": master.get("edition_label_date"),
        "published_at": master.get("published_at"),
        "source_dataset_id": master["source_dataset_id"],
        "source_version": master["source_version"],
        "source_url": master["source_url"],
        "metadata_input_record_id": master["record_id"],
        "input_record_ids": ids,
        "lineage_id": make_id(master["record_id"], *ids),
        "handling_version": VERSION,
        "handling_quality_status": "WARNING",
        "service_eligible": False,
    }


def evidence(row):
    return {
        "input_record_id": row["record_id"],
        "legal_record_id": row["handled_record_id"],
        "source_locator": row["source_locator"],
        "page_number": row["page_number"],
        "bbox": row.get("bbox"),
        "raw_text": row.get("raw_text"),
        "cells": row.get("cells"),
    }


def extract_special(master, blocks):
    groups = []
    active = False
    closed = False

    for row in blocks:
        text = row["raw_text"].strip()

        if text == "[특약사항]":
            active = True
            continue

        if not active:
            continue

        if text.startswith("본 계약을 증명하기 위하여"):
            closed = True
            break

        # 다음 페이지로 이어지는 특약은 유지하고 쪽 번호만 제외
        if re.fullmatch(r"-\s*\d+\s*/\s*\d+\s*-", text):
            continue

        if text.startswith("Ÿ"):
            groups.append(("PRESET_TERM", [row]))
        elif text.startswith("※"):
            kind = (
                "CUSTOM_TERM_PLACEHOLDER"
                if text.startswith("※ 기타")
                else "ANNOTATION"
            )
            groups.append((kind, [row]))
        elif groups:
            groups[-1][1].append(row)

    if not closed or not groups:
        raise ValueError("Special terms boundary not verified")

    return [
        {
            **base(master, rows, "special_term", order),
            "term_order": order,
            "term_type": kind,
            "original_text": "".join(r["raw_text"] for r in rows),
            "source_fragments": [evidence(r) for r in rows],
            "layout_review_status": "UNVERIFIED",
        }
        for order, (kind, rows) in enumerate(groups, 1)
    ]


def extract_fields(master, blocks, tables, pages):
    scoped = {key: [] for key in FIELD_GROUPS}

    # 계약내용 이전 블록은 주택 기본정보에 해당
    for row in blocks:
        text = row["raw_text"]

        if "[계약내용]" in text:
            break

        scoped["property"].append((row, text))

    for row in blocks:
        if re.match(r"^\s*제2조\s*\(", row["raw_text"]):
            scoped["period"].append((row, row["raw_text"]))

    # 판본마다 표 번호가 다르므로 내용으로 식별
    for row in tables:
        text = "\n".join(
            cell
            for line in row["cells"]
            for cell in line
            if isinstance(cell, str)
        )
        value = compact(text)

        if all(k in value for k in ("보증금", "계약금", "잔금")):
            group = "payment"
        elif "수리필요시설" in value:
            group = "repair"
        elif "주민등록번호" in value and "사무소명칭" in value:
            group = "party"
        elif "소재지" in value and "계약의종류" in value:
            group = "property"
        else:
            continue

        scoped[group].append((row, text))

    results = []

    # 실제 확인된 문구만 의미 기반 항목 후보로 등록
    for group, labels in FIELD_GROUPS.items():
        for label in labels:
            matches = {
                row["record_id"]: row
                for row, text in scoped[group]
                if compact(label) in compact(text)
            }

            if not matches:
                continue

            sources = list(matches.values())

            results.append({
                **base(
                    master, sources, "contract_field",
                    f"{group}:{label}"
                ),
                "field_kind": "SEMANTIC_FIELD_CANDIDATE",
                "field_group": group,
                "field_name": label,
                "source_fragments": [evidence(r) for r in sources],
                "field_review_status": "UNVERIFIED",
            })

    # 체크박스와 빈칸 좌표는 의미를 임의로 부여하지 않음
    for page in pages:
        for i, candidate in enumerate(page.get("form_candidates") or []):
            results.append({
                **base(
                    master, [page], "form_candidate",
                    f"{page['page_number']}:{i}"
                ),
                "field_kind": "LAYOUT_FIELD_CANDIDATE",
                "page_number": page["page_number"],
                "candidate_index": i,
                "legal_record_id": page["handled_record_id"],
                "source_locator": page["source_locator"],
                "candidate": candidate,
                "field_review_status": "UNVERIFIED",
            })

    return results


def main(legal_run_id, run_id):
    records = read_jsonl(
        STAGING_DIR / "runs" / legal_run_id
        / "document_records.jsonl"
    )

    templates = [
        r for r in records
        if r["authority_type"] == "CONTRACT_TEMPLATE"
    ]

    fields, terms = [], []

    for master in templates:
        if master["record_type"] != "metadata":
            continue

        rows = [
            r for r in templates
            if r["document_root_id"] == master["handled_record_id"]
        ]

        blocks = sorted(
            (r for r in rows if r["record_type"] == "blocks"),
            key=lambda r: (r["page_number"], r["block_order"]),
        )
        tables = [r for r in rows if r["record_type"] == "tables"]
        pages = [r for r in rows if r["record_type"] == "pages"]

        terms.extend(extract_special(master, blocks))
        fields.extend(extract_fields(master, blocks, tables, pages))

    output = CONTRACT_STAGING / "runs" / run_id

    if not (output / "contract_clause_master.jsonl").is_file():
        raise FileNotFoundError("Contract clause master missing")

    for name, rows in (
        ("contract_field_master", fields),
        ("contract_special_terms", terms),
    ):
        validate_ids(rows, "handled_record_id")
        rows.sort(key=lambda r: r["handled_record_id"])

        path = output / f"{name}.jsonl"
        write_jsonl(path, rows)

        if read_jsonl(path) != rows:
            raise ValueError(f"Output verification failed: {name}")

    print("FIELD RECORDS:", len(fields))
    print("FIELD TYPES:", dict(Counter(
        r["field_kind"] for r in fields
    )))
    print("SPECIAL TERM RECORDS:", len(terms))
    print("SPECIAL TERM TYPES:", dict(Counter(
        r["term_type"] for r in terms
    )))
    print("DUPLICATE ID CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBILITY: PENDING")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])