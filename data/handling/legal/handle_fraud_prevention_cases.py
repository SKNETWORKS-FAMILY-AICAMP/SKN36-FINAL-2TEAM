"""fraud_cases 공식 QA 사례 마스터와 근거 문서 목록 (Issue #89).

- prevention_case_master: 생활법령 백문백답 QA만 OFFICIAL_QA로 둔다. 실제 피해 사례로 표현하지 않는다.
- fraud_case_documents: 출처·참조 카탈로그. 본문을 복사하지 않고 ID와 위치로만 참조한다.
  RAG·임베딩 대상이 아니며, 개인정보·이용조건 상태를 그대로 승계한다.
- 생활법령 연결 판례 86건은 판례 425건과 별도 유형(LIFELAW_PRECEDENT_SUMMARY)으로 두고 병합하지 않는다.
- HUG 상담 시나리오 추출은 이용조건 확인 전까지 보류한다. PDF 자동 감지 표는 근거로 쓰지 않는다.
"""

from data.handling.legal.handle_fraud_precedents import compact, inherit, make_hid, CASE_NUMBER

PDF_EVIDENCE_TYPES = {"official_guide": "OFFICIAL_GUIDE", "counseling_casebook": "COUNSELING_SCENARIO"}
EVIDENCE_TYPES = {
    "PRECEDENT", "LIFELAW_PRECEDENT_SUMMARY", "LIFELAW_GUIDE", "OFFICIAL_QA",
    "COUNSELING_SCENARIO", "OFFICIAL_GUIDE",
}


def case_ids_for(qa_records):
    return {q["record_id"]: make_hid("official_qa_case", q["record_id"]) for q in qa_records}


def build_case_master(qa_records, case_ids, case_links):
    risks = {}
    for link in case_links:
        risks.setdefault(link["qa_record_id"], set()).add(link["risk_type_id"])
    rows, lineage = [], []
    for q in qa_records:
        hid = case_ids[q["record_id"]]
        rows.append({
            "handled_record_id": hid,
            "qa_record_id": q["record_id"],
            "source_dataset_id": q["source_dataset_id"],
            "source_record_id": q["source_record_id"],
            "source_locator": q["source_locator"],
            "question_seq": q["question_seq"],
            "category_name": q["category_name"],
            "evidence_type": "OFFICIAL_QA",
            "case_nature": "OFFICIAL_QA_NOT_ACTUAL_VICTIM_CASE",
            "answer_service_datetime": q["answer_service_datetime"],
            "answer_service_timezone_status": q["answer_service_timezone_status"],
            "text_status": "REFERENCE_ONLY_NOT_COPIED",
            "question_text_ref": f"{q['source_locator']}::question_text",
            "answer_text_ref": f"{q['source_locator']}::answer_text",
            "risk_type_candidate_ids": sorted(risks.get(q["record_id"], ())),
            "evidence_use_status": "PENDING_REVIEW",
            **inherit(q),
        })
        lineage.append((hid, "lifelaw_qa", q["record_id"], "SOURCE_RECORD"))
    rows.sort(key=lambda r: r["question_seq"])
    return rows, lineage


def _doc(evidence_type, src, source_file, related=None, **extra):
    hid = make_hid("document", evidence_type, src["record_id"])
    row = {
        "handled_record_id": hid,
        "evidence_type": evidence_type,
        "source_dataset_id": src["source_dataset_id"],
        "source_file": source_file,
        "source_record_id": src["record_id"],
        "source_locator": src["source_locator"],
        "related_handled_record_id": related,
        "text": None,
        "text_status": "REFERENCE_ONLY_NOT_COPIED",
        "retrieval_scope": "INTERNAL_REVIEW_ONLY",
        "rag_target": False,
        "embedding_target": False,
        "license_status": src.get("license_status"),
        "license_type": src.get("license_type"),
        "service_use_permission_status": src.get("service_use_permission_status"),
        "rag_promotion_status": src.get("rag_promotion_status"),
        "license_status_source": "PREPROCESSING" if "license_status" in src else "NOT_PROVIDED_BY_PREPROCESSING",
        "document_id": None,
        "document_name": None,
        "page_number": None,
        "printed_page_labels": None,
        "table_count": None,
        "table_use_status": None,
        "scenario_extraction_status": None,
        "lifelaw_court_name_compare": None,
        "lifelaw_decision_date": None,
        "lifelaw_case_number_compare": None,
        "precedent_match_status": None,
        "review_status": "PENDING_REVIEW",
        **inherit(src),
    }
    row.update(extra)
    return row


def _lifelaw_match(link, precedents_by_key):
    numbers = CASE_NUMBER.findall(link["parsed_case_number"] or "")
    number = compact(numbers[0]) if numbers else None
    court = compact(link["parsed_court_name_raw"])
    iso = link["parsed_decision_date"]
    if not (number and court and iso):
        return number, court, "NOT_EVALUATED_MISSING_KEY", None
    candidates = precedents_by_key.get((court, iso, number), [])
    if len(candidates) == 1:
        return number, court, "MATCHED_COURT_DATE_NUMBER", candidates[0]
    if len(candidates) > 1:
        return number, court, "AMBIGUOUS", None
    return number, court, "NOT_IN_PRECEDENT_SET", None


def build_documents(inputs, master_ids, case_ids, cfg):
    """inputs: 전처리 레코드 dict. 반환: (rows, lineage)."""
    hug_doc_ids = set(cfg.get("deferred_scenario_documents", []))
    rows, lineage = [], []

    def add(row, source_file):
        rows.append(row)
        lineage.append((row["handled_record_id"], source_file, row["source_record_id"], "SOURCE_RECORD"))

    by_key = {}
    for p in inputs["precedent_records"]:
        add(_doc("PRECEDENT", p, "precedent_records", master_ids[p["precedent_serial_number"]]),
            "precedent_records")
        for number in p["case_number_parts"] or [p["case_number_raw"]]:
            by_key.setdefault((compact(p["court_name_raw"]), p["decision_date"], compact(number)), []).append(p)

    for s in inputs["lifelaw_rule_summaries"]:
        add(_doc("LIFELAW_GUIDE", s, "lifelaw_rule_summaries"), "lifelaw_rule_summaries")

    for link in inputs["lifelaw_precedent_links"]:
        number, court, status, target = _lifelaw_match(link, by_key)
        related = master_ids[target["precedent_serial_number"]] if target else None
        add(_doc("LIFELAW_PRECEDENT_SUMMARY", link, "lifelaw_precedent_links", related,
                 lifelaw_court_name_compare=court, lifelaw_decision_date=link["parsed_decision_date"],
                 lifelaw_case_number_compare=number, precedent_match_status=status),
            "lifelaw_precedent_links")

    for q in inputs["lifelaw_qa"]:
        add(_doc("OFFICIAL_QA", q, "lifelaw_qa", case_ids[q["record_id"]]), "lifelaw_qa")

    meta = {m["document_id"]: m for m in inputs["prevention_document_metadata"]}
    for m in inputs["prevention_document_metadata"]:
        evidence = PDF_EVIDENCE_TYPES[m["document_type"]]
        add(_doc(evidence, m, "prevention_document_metadata",
                 document_id=m["document_id"], document_name=m["document_name"],
                 scenario_extraction_status=("DEFERRED_PENDING_LICENSE" if m["document_id"] in hug_doc_ids
                                             else None)),
            "prevention_document_metadata")

    for page in inputs["prevention_document_pages"]:
        m = meta[page["document_id"]]
        evidence = PDF_EVIDENCE_TYPES[m["document_type"]]
        doc_hid = make_hid("document", evidence, m["record_id"])
        add(_doc(evidence, page, "prevention_document_pages", doc_hid,
                 document_id=page["document_id"], page_number=page["page_number"],
                 printed_page_labels=page["printed_page_labels"], table_count=page["table_count"],
                 table_use_status="NOT_USED_UNVERIFIED_AUTO_DETECTION",
                 scenario_extraction_status=("DEFERRED_PENDING_LICENSE" if page["document_id"] in hug_doc_ids
                                             else None)),
            "prevention_document_pages")

    order = {t: i for i, t in enumerate(sorted(EVIDENCE_TYPES))}
    rows.sort(key=lambda r: (order[r["evidence_type"]], r["source_file"], r["source_record_id"]))
    return rows, lineage
