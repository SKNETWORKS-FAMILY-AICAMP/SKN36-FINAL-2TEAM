import sys
from collections import Counter

from data.handling.legal.common import (
    VERSION, read_jsonl, write_jsonl, make_id, validate_ids,
)
from data.handling.legal.handle_contract_clauses import CONTRACT_STAGING
from data.handling.legal.handle_contract_fields import compact

RISK_TYPES = {
    1: "보증금",
    2: "임대료",
    3: "계약 기간 및 갱신",
    4: "계약 해제 및 해지",
    5: "수리 및 유지보수",
    6: "원상복구",
    7: "관리비",
    8: "권리관계",
    9: "보증보험",
    10: "특약사항",
    11: "계약 당사자",
    12: "계약금 및 잔금",
    13: "중개보수",
    14: "주택 상태",
    15: "필수 정보 누락",
    16: "분쟁 해결 및 손해배상",
}

ARTICLE_RISKS = {
    1: [1, 2, 7, 12],
    2: [3],
    3: [5, 14],
    4: [5],
    5: [4, 12],
    6: [16],
    7: [2, 4],
    8: [3],
    9: [1, 6],
    10: [7],
    11: [16],
    12: [13],
    13: [15],
}

FIELD_ARTICLES = {
    "payment": 1,
    "period": 2,
    "repair": 3,
}

TERM_RISKS = {
    "주택을인도받은임차인은": [8, 10],
    "임대인이위특약에위반하여": [4, 8, 10, 16],
    "임대차계약을체결한임차인은": [4, 8, 10],
    "주택임대차계약과관련하여분쟁이있는경우": [16],
    "주택의철거또는재건축": [3, 14],
    "상세주소가없는경우": [10, 15],
}


def main(run_id):
    output = CONTRACT_STAGING / "runs" / run_id

    def load(name):
        return read_jsonl(output / f"{name}.jsonl")

    clauses = load("contract_clause_master")
    fields = load("contract_field_master")
    terms = load("contract_special_terms")

    risks = {
        n: {
            "handled_record_id": make_id("contract_risk_type", n),
            "risk_type_id": f"CR-{n:03d}",
            "risk_type_name": name,
            "definition_source": "PROJECT_TAXONOMY",
            "handling_version": VERSION,
            "handling_quality_status": "WARNING",
            "service_eligible": False,
        }
        for n, name in RISK_TYPES.items()
    }

    articles = {
        (r["document_version"], r["article_number"]): r
        for r in clauses
    }

    relations = []

    def link(source, target, kind):
        source_id = source["handled_record_id"]
        target_id = target["handled_record_id"]

        if target.get("document_version") not in (
            None, source["document_version"]
        ):
            raise ValueError("Cross-edition relation")

        relations.append({
            "relation_id": make_id(source_id, target_id, kind),
            "source_record_id": source_id,
            "target_record_id": target_id,
            "document_version": source["document_version"],
            "relation_type": kind,
            "relation_status": "CANDIDATE",
            "relation_verified": False,
            "handling_version": VERSION,
            "service_eligible": False,
        })

    for row in clauses:
        for risk in ARTICLE_RISKS[row["article_number"]]:
            link(row, risks[risk], "CLAUSE_RISK")

    for row in fields:
        number = FIELD_ARTICLES.get(row.get("field_group"))

        if number:
            target = articles[row["document_version"], number]
            link(row, target, "FIELD_CLAUSE")

    for row in terms:
        if row["term_type"] != "PRESET_TERM":
            continue

        text = compact(row["original_text"]).lstrip("Ÿ")

        matches = [
            ids for prefix, ids in TERM_RISKS.items()
            if text.startswith(prefix)
        ]

        if len(matches) != 1:
            raise ValueError("Unclassified special term")

        for risk in matches[0]:
            link(row, risks[risk], "SPECIAL_TERM_RISK")

        if "제5조에도불구하고" in text:
            target = articles[row["document_version"], 5]
            link(row, target, "EXPLICIT_CLAUSE_REFERENCE")

    validate_ids(relations, "relation_id")
    validate_ids(list(risks.values()), "handled_record_id")

    ids = {
        r["handled_record_id"]
        for r in clauses + fields + terms + list(risks.values())
    }

    for row in relations:
        if not {row["source_record_id"], row["target_record_id"]} <= ids:
            raise ValueError("Invalid relation reference")

    for name, rows, key in (
        ("contract_risk_types", list(risks.values()), "handled_record_id"),
        ("contract_clause_relations", relations, "relation_id"),
    ):
        rows.sort(key=lambda r: r[key])
        path = output / f"{name}.jsonl"
        write_jsonl(path, rows)

        if read_jsonl(path) != rows:
            raise ValueError(f"Output verification failed: {name}")

    print("RISK TYPES:", len(risks))
    print("RELATION RECORDS:", len(relations))
    print("RELATION TYPES:", dict(Counter(
        r["relation_type"] for r in relations
    )))
    print("REFERENCE INTEGRITY: PASS")
    print("DUPLICATE ID CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBILITY: PENDING")


if __name__ == "__main__":
    main(sys.argv[1])