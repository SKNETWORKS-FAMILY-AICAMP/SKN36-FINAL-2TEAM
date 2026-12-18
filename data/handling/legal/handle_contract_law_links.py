import re
import sys
from collections import Counter

from data.handling.legal.common import (
    STAGING_DIR, VERSION, read_jsonl,
    write_jsonl, make_id, validate_ids,
)
from data.handling.legal.handle_contract_clauses import CONTRACT_STAGING
from data.handling.legal.handle_contract_fields import compact

# 위험 유형별 조문 제목 검색 후보
TOPICS = {
    1: ["보증금", "우선변제"],
    2: ["차임", "증액"],
    3: ["임대차기간", "갱신", "존속기간"],
    4: ["해제", "해지"],
    5: ["수선", "유지", "필요비"],
    6: ["원상회복", "원상복구"],
    7: ["관리비"],
    8: ["대항력", "우선변제", "담보권", "정보제공"],
    9: ["보증보험", "보증가입", "임대보증금에대한보증"],
    10: ["강행규정", "불리한약정"],
    11: ["대리권", "대리인"],
    12: ["계약금", "변제"],
    13: ["중개보수"],
    14: ["하자", "위반건축물"],
    15: ["확인·설명", "계약서", "거래계약서"],
    16: ["분쟁조정", "손해배상"],
}


def main(legal_run_id, run_id):
    output = CONTRACT_STAGING / "runs" / run_id

    def load(name):
        return read_jsonl(output / f"{name}.jsonl")

    laws = read_jsonl(
        STAGING_DIR / "runs" / legal_run_id
        / "law_records.jsonl"
    )

    articles = [
        r for r in laws
        if r["record_type"] == "article"
        and r["effective_status"] ==
        "EFFECTIVE_DATE_REACHED_UNVERIFIED"
    ]

    rules = load("contract_risk_rules")
    checklist = load("contract_checklist")
    links = []

    def add(source_id, kind, key, text, matches):
        targets = sorted({
            r["handled_record_id"] for r in matches
        })

        links.append({
            "link_id": make_id(source_id, kind, key),
            "source_record_id": source_id,
            "link_type": kind,
            "matched_text": text,
            "candidate_record_ids": targets,
            "link_status": (
                "CANDIDATE" if targets else "TARGET_NOT_FOUND"
            ),
            "legal_basis_verified": False,
            "handling_version": VERSION,
            "service_eligible": False,
        })

    # 법령명 + 조문 번호가 명시된 참조 추출
    names = sorted(
        {r["law_name"] for r in laws}
        | {"국세징수법", "지방세징수법"},
        key=lambda s: (-len(s), s),
    )

    pattern = re.compile(
        "(" + "|".join(map(re.escape, names)) + ")"
        r"[」｣]?\s*제\s*(\d+)\s*조"
        r"(?:\s*의\s*(\d+))?"
    )

    for filename, field in (
        ("contract_clause_master", "original_text"),
        ("contract_special_terms", "original_text"),
        ("contract_checklist", "check_method"),
    ):
        for row in load(filename):
            text = row.get(field) or ""

            for match in pattern.finditer(text):
                name, number, branch = match.groups()
                code = number.zfill(4) + (branch or "0").zfill(2)

                matches = [
                    r for r in articles
                    if r["law_name"] == name
                    and r["article_code"] == code
                ]

                add(
                    row["handled_record_id"],
                    "EXPLICIT_ARTICLE_REFERENCE",
                    match.start(), match.group(), matches,
                )

    # 위험 유형별 의미 기반 조문 후보
    for rule in rules:
        number = int(rule["risk_type_id"].split("-")[1])

        for article in articles:
            title = compact(article.get("article_title") or "")
            matched = [
                word for word in TOPICS[number]
                if compact(word) in title
            ]

            if matched:
                add(
                    rule["handled_record_id"],
                    "ARTICLE_TITLE_CANDIDATE",
                    article["handled_record_id"],
                    matched,
                    [article],
                )

    validate_ids(links, "link_id")

    law_ids = {r["handled_record_id"] for r in articles}

    for row in links:
        if not set(row["candidate_record_ids"]) <= law_ids:
            raise ValueError("Invalid law reference")

    # 위험 규칙별 공식 안내 및 법령 후보 연결 현황
    reviews = []

    for rule in rules:
        risk_id = rule["risk_type_id"]

        guidance = [
            r["handled_record_id"] for r in checklist
            if risk_id in r["risk_type_ids"]
        ]

        sources = set(rule["source_record_ids"]) | set(guidance)
        sources.add(rule["handled_record_id"])

        related = [
            r for r in links
            if r["source_record_id"] in sources
        ]

        targets = sorted({
            target
            for row in related
            for target in row["candidate_record_ids"]
        })

        reviews.append({
            "review_id": make_id("rule_evidence", risk_id),
            "rule_id": rule["rule_id"],
            "risk_type_id": risk_id,
            "contract_source_candidate_ids": rule["source_record_ids"],
            "guidance_candidate_ids": sorted(guidance),
            "law_candidate_ids": targets,
            "law_link_ids": sorted(r["link_id"] for r in related),
            "law_evidence_status": (
                "CANDIDATE" if targets else "MISSING"
            ),
            "guidance_evidence_status": (
                "CANDIDATE" if guidance else "MISSING"
            ),
            "handling_version": VERSION,
            "legal_basis_verified": False,
            "service_eligible": False,
        })

    validate_ids(reviews, "review_id")

    for name, rows, key in (
        ("contract_law_links", links, "link_id"),
        ("contract_rule_evidence_review", reviews, "review_id"),
    ):
        rows.sort(key=lambda r: r[key])
        path = output / f"{name}.jsonl"
        write_jsonl(path, rows)

        if read_jsonl(path) != rows:
            raise ValueError(f"Output verification failed: {name}")

    print("LAW LINK RECORDS:", len(links))
    print("LINK TYPES:", dict(Counter(
        r["link_type"] for r in links
    )))
    print("LINK STATUS:", dict(Counter(
        r["link_status"] for r in links
    )))
    print("RULE EVIDENCE REVIEWS:", len(reviews))
    print("RULE LAW EVIDENCE:", dict(Counter(
        r["law_evidence_status"] for r in reviews
    )))
    print("RULE GUIDANCE EVIDENCE:", dict(Counter(
        r["guidance_evidence_status"] for r in reviews
    )))
    print("REFERENCE INTEGRITY: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBILITY: PENDING")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])