"""fraud_cases 계약 위험 유형 연결 (Issue #89).

- 효원 님 CR-001..016을 재사용한다. 새 위험 유형 ID를 만들지 않는다.
- 허용 필드(판시사항·판결요지, 공식 QA 질문·답변)에서 사전 용어만 대조한다. 당사자 섹션은 사용하지 않는다.
- 매칭되지 않은 레코드는 억지로 배정하지 않고, 여러 유형 동시 연결을 허용한다.
- 모든 연결은 CANDIDATE이며, 규칙 상태·승인·case_integration_status는 바꾸지 않는다.
- 근거 필드에는 사전 용어와 위치만 남기고 원문·실명을 남기지 않는다.
"""
from data.handling.legal.handle_fraud_precedents import inherit, make_hid

MATCH_METHOD = "KEYWORD_DICTIONARY_V1"
PRECEDENT_FIELDS = {"holding_text": "판시사항", "summary_text": "판결요지"}
QA_FIELDS = {"subject": "QA 제목", "question_text": "QA 질문", "answer_text": "QA 답변"}


def validate_keywords(keywords, risk_types):
    ids = {t["risk_type_id"] for t in risk_types}
    unknown = set(keywords) - ids
    if unknown:
        raise ValueError(f"설정의 위험 유형이 계약 위험 출력에 없음: {sorted(unknown)}")
    for rid, terms in keywords.items():
        if not terms or any(not isinstance(t, str) or len(t.strip()) < 2 for t in terms):
            raise ValueError(f"구체적이지 않은 키워드: {rid}")


def match_terms(text, keywords):
    if not isinstance(text, str) or not text:
        return {}
    hits = {}
    for rid, terms in keywords.items():
        found = sorted({t for t in terms if t in text})
        if found:
            hits[rid] = found
    return hits


def _links(records, fields, keywords, types, contract_run, kind, source_key, source_file, extra):
    rows, lineage = [], []
    for rec in records:
        for field in fields:
            for rid, terms in sorted(match_terms(rec.get(field), keywords).items()):
                key = rec[source_key]
                hid = make_hid(kind, key, rid, field)
                rows.append({
                    "handled_record_id": hid,
                    **extra(rec),
                    "risk_type_id": rid,
                    "risk_type_handled_record_id": types[rid]["handled_record_id"],
                    "upstream_dataset_id": "contract_risk",
                    "upstream_run_id": contract_run,
                    "match_method": MATCH_METHOD,
                    "matched_terms": terms,
                    "matched_field": field,
                    "matched_field_label": fields[field],
                    "source_locator": f"{rec['source_locator']}::{field}",
                    "link_status": "CANDIDATE",
                    "review_status": "PENDING_REVIEW",
                    "recommended_reviewer_role": "contract_risk_owner",
                    **inherit(rec),
                })
                lineage.append((hid, source_file, rec["record_id"], "SOURCE_RECORD"))
                lineage.append((hid, "contract_risk_types", types[rid]["handled_record_id"], "RISK_TYPE"))
    return rows, lineage


def build_precedent_links(precedents, master_ids, keywords, risk_types, contract_run):
    types = {t["risk_type_id"]: t for t in risk_types}
    rows, lineage = _links(
        precedents, PRECEDENT_FIELDS, keywords, types, contract_run, "precedent_risk_link",
        "precedent_serial_number", "precedent_records",
        lambda p: {
            "evidence_type": "PRECEDENT",
            "precedent_handled_record_id": master_ids[p["precedent_serial_number"]],
            "precedent_record_id": p["record_id"],
            "precedent_serial_number": p["precedent_serial_number"],
        },
    )
    rows.sort(key=lambda r: (r["precedent_serial_number"], r["risk_type_id"], r["matched_field"]))
    return rows, lineage


def build_case_links(qa_records, case_ids, keywords, risk_types, contract_run):
    types = {t["risk_type_id"]: t for t in risk_types}
    rows, lineage = _links(
        qa_records, QA_FIELDS, keywords, types, contract_run, "case_risk_link",
        "record_id", "lifelaw_qa",
        lambda q: {
            "evidence_type": "OFFICIAL_QA",
            "case_handled_record_id": case_ids[q["record_id"]],
            "qa_record_id": q["record_id"],
        },
    )
    rows.sort(key=lambda r: (r["qa_record_id"], r["risk_type_id"], r["matched_field"]))
    return rows, lineage


def build_rule_evidence(link_sets, rules, contract_run):
    """link_sets: [(output_file_name, links)]. 위험 유형 ID 단순 조인. 규칙 상태는 읽기만 한다."""
    by_type = {}
    for rule in rules:
        by_type.setdefault(rule["risk_type_id"], []).append(rule)
    rows, lineage = [], []
    for file_name, links in link_sets:
        for link in links:
            for rule in sorted(by_type.get(link["risk_type_id"], []), key=lambda r: r["rule_id"]):
                hid = make_hid("rule_case_evidence", link["handled_record_id"], rule["rule_id"])
                rows.append({
                    "handled_record_id": hid,
                    "rule_id": rule["rule_id"],
                    "rule_handled_record_id": rule["handled_record_id"],
                    "risk_type_id": rule["risk_type_id"],
                    "upstream_dataset_id": "contract_risk",
                    "upstream_run_id": contract_run,
                    "upstream_rule_status": rule["rule_status"],  # 스냅샷(변경하지 않음)
                    "evidence_type": link["evidence_type"],
                    "evidence_link_file": file_name,
                    "evidence_link_record_id": link["handled_record_id"],
                    "match_method": link["match_method"],
                    "matched_terms": link["matched_terms"],
                    "matched_field": link["matched_field"],
                    "source_locator": link["source_locator"],
                    "link_status": "CANDIDATE",
                    "approval_status": "NOT_REVIEWED",
                    "pii_review_status": link["pii_review_status"],
                    "service_use_status": link["service_use_status"],
                    "service_eligible": False,
                })
                lineage.append((hid, file_name, link["handled_record_id"], "EVIDENCE_LINK"))
                lineage.append((hid, "contract_risk_rules", rule["handled_record_id"], "RULE"))
    rows.sort(key=lambda r: (r["rule_id"], r["evidence_link_file"], r["evidence_link_record_id"]))
    return rows, lineage
