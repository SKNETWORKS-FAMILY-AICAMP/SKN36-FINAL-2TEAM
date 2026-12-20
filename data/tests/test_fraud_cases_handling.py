"""fraud_cases 핸들링 합성 테스트 (Issue #89). 실제 판례·QA·PDF·효원 님 산출물을 사용하지 않는다."""
import argparse
import json
from pathlib import Path

import pytest

from data.common.manifest import read_json, sha256_file, write_json_atomic
from data.common.promotion import staging
from data.handling.legal import fraud_cases_inputs as inputs_mod
from data.handling.legal import handle_fraud_precedents as prec
from data.handling.legal import handle_fraud_risk_links as risk
from data.handling.legal import run_fraud_cases_handling as runner
from data.handling.legal.common import write_jsonl

CFG = inputs_mod.load_config()
CRUN = CFG["upstream"]["contract_risk"]["run_id"]
LRUN = CFG["upstream"]["legal_rag"]["run_id"]
PRUN = "20260101T000000_pppp"
SECRET_TEXT = "합성판시사항본문문장"  # 출력에 복사되면 안 되는 본문 표식
STATUS = {"quality_status": "PASS", "pii_review_status": "HUMAN_REVIEW_PENDING",
          "service_use_status": "BLOCKED_PENDING_PII_REVIEW"}


def precedent(serial, number, court="대법원", day="2026-03-01", *, articles=(), refs=(), holding=None, ctype="민사"):
    return {
        "record_id": f"P{serial}", "source_dataset_id": "law_precedent_housing_lease",
        "source_locator": f"synthetic#{serial}", "precedent_serial_number": serial,
        "case_number_raw": number, "case_number_parts": [number], "case_name": "보증금반환",
        "court_name_raw": court, "court_name_standardization_status": "NOT_STANDARDIZED_NO_OFFICIAL_MAPPING",
        "court_type_code": "400201", "decision_date": day, "case_type_name": ctype, "judgment_type": "판결",
        "data_source_name": "합성", "holding_text": holding, "summary_text": None,
        "reference_articles_lines": list(articles), "reference_precedents_lines": list(refs), **STATUS,
    }


def law(name, art, eff="2026-01-02", rtype="article"):
    code = f"{art:04d}00"
    return {"handled_record_id": f"L-{name}-{code}-{rtype}", "record_id": f"LR-{name}-{code}-{rtype}",
            "law_name": name, "law_id": "000001", "record_type": rtype, "article_code": code if rtype == "article" else None,
            "effective_from": eff, "effective_status": "EFFECTIVE_DATE_REACHED_UNVERIFIED",
            "article_effective_from": eff}


LAWS = [law("주택임대차보호법", 3), law("주택임대차보호법", 3, rtype="addendum"), law("민법", 618, "2026-03-17")]
TYPES = [{"risk_type_id": f"CR-{i:03d}", "risk_type_name": f"t{i}", "handled_record_id": f"T{i}"} for i in range(1, 17)]
RULES = [{"rule_id": f"CR-{i:03d}-R001", "risk_type_id": f"CR-{i:03d}", "handled_record_id": f"R{i}",
          "rule_status": "UNVERIFIED"} for i in range(1, 17)]


def records():
    precs = [
        precedent("1", "2025다1001", day="2026-03-01",
                  articles=["[1] 주택임대차보호법 제3조 제1항 / [2] 민법 제618조",
                            "구 주택임대차보호법(2020. 1. 1. 법률 제1호로 개정되기 전의 것) 제3조",
                            "경매법 제9조, 주택임대차보호법 제99조, 주택임대차보호법 부칙 제2조"],
                  refs=["대법원 2026. 2. 1. 선고 2024다2002 판결, 2026. 2. 1. 선고 2024다3003 판결",
                        "서울고등법원 2026. 2. 1. 선고 2024다2002 판결", "대법원 1999. 1. 1. 선고 98다1 판결"],
                  holding=f"{SECRET_TEXT} 임차인의 대항력과 보증금 반환"),
        precedent("2", "2024다2002", day="2026-02-01", articles=["주택임대차보호법 제3조"],
                  holding="임대차 계약금 문제"),
        precedent("3", "2024다3003", court="대법원", day="2026-02-01"),
        precedent("4", "2024다3003", court="서울중앙지방법원", day="2026-02-01", ctype="형사"),
        precedent("5", "2010다5", day="2010-01-01", articles=["주택임대차보호법 제3조"], holding="관련 없음"),
    ]
    sections = [{"record_id": f"S{i}", "precedent_record_id": "P1", "section_order": i, "section_label": lab, **STATUS}
                for i, lab in enumerate(["원고,상고인", "주문", "이유"])]
    base = {"source_dataset_id": "lifelaw", **STATUS}
    return {
        "precedent_records": precs,
        "precedent_text_sections": sections,
        "lifelaw_rule_summaries": [{"record_id": "G1", "source_locator": "g#1", **base}],
        "lifelaw_precedent_links": [
            {"record_id": "LL1", "source_locator": "ll#1", "parsed_case_number": ", 2024다2002",
             "parsed_court_name_raw": "﻿대법원", "parsed_decision_date": "2026-02-01", **base},
            {"record_id": "LL2", "source_locator": "ll#2", "parsed_case_number": "77다7",
             "parsed_court_name_raw": "대법원", "parsed_decision_date": None, **base}],
        "lifelaw_qa": [{"record_id": "Q1", "source_record_id": "q1", "source_locator": "qa#1", "question_seq": "1",
                        "category_name": "임대차", "subject": "보증보험 가입", "question_text": "전입신고와 확정일자",
                        "answer_text": SECRET_TEXT, "answer_service_datetime": "2026-01-01T00:00:00+09:00",
                        "answer_service_timezone_status": "ASSUMED", **base},
                       {"record_id": "Q2", "source_record_id": "q2", "source_locator": "qa#2", "question_seq": "2",
                        "category_name": "기타", "subject": "일반", "question_text": "무관", "answer_text": "무관",
                        "answer_service_datetime": None, "answer_service_timezone_status": "MISSING", **base}],
        "prevention_document_metadata": [
            {"record_id": "D1", "source_locator": "d#1", "document_id": "seoul_jeonse_atoz_2025",
             "document_type": "official_guide", "document_name": "합성 가이드", "license_status": "MARKED_IN_DOCUMENT",
             "license_type": "KOGL_TYPE_4", "service_use_permission_status": "REVIEW_REQUIRED",
             "rag_promotion_status": "NOT_PROMOTED", **base,
             "service_use_status": "BLOCKED_PENDING_LICENSE_AND_PII_REVIEW"},
            {"record_id": "D2", "source_locator": "d#2", "document_id": "hug_jeonse_casebook_2025",
             "document_type": "counseling_casebook", "document_name": "합성 사례집", "license_status": "UNCONFIRMED",
             "license_type": None, "service_use_permission_status": "UNCONFIRMED",
             "rag_promotion_status": "NOT_PROMOTED", **base,
             "service_use_status": "BLOCKED_PENDING_LICENSE_AND_PII_REVIEW"}],
        "prevention_document_pages": [
            {"record_id": f"PG{i}", "source_locator": f"pg#{i}", "document_id": doc, "page_number": i,
             "printed_page_labels": [], "table_count": 1, "license_status": "UNCONFIRMED", "license_type": None,
             "service_use_permission_status": "UNCONFIRMED", "rag_promotion_status": "NOT_PROMOTED", **base,
             "service_use_status": "BLOCKED_PENDING_LICENSE_AND_PII_REVIEW"}
            for i, doc in ((1, "seoul_jeonse_atoz_2025"), (2, "hug_jeonse_casebook_2025"))],
        "contract_risk_types": TYPES, "contract_risk_rules": RULES, "law_records": LAWS,
    }


def build(recs=None):
    return runner.build_outputs(recs or records(), CFG, {"contract_risk": CRUN, "legal_rag": LRUN})


def by_serial(rows, serial, key="precedent_serial_number"):
    return [r for r in rows if r[key] == serial]


# ---------------------------------------------------------------- 규칙 단위

def test_ids_stable_and_all_precedents_kept():
    a, _, sa = build()
    b, _, _ = build()
    assert a == b
    master = a["precedent_master.jsonl"]
    assert len(master) == 5 and sa["record_counts"]["precedent_master.jsonl"] == 5
    assert {r["fraud_label_status"] for r in master} == {"NOT_LABELED_CANDIDATE_ONLY"}
    assert prec.master_ids_for(records()["precedent_records"])["1"] == prec.make_hid("precedent", "1")


def test_duplicate_serial_rejected():
    recs = records()
    recs["precedent_records"].append(dict(recs["precedent_records"][0]))
    with pytest.raises(ValueError):
        build(recs)


def test_law_link_statuses_and_no_cross_edition_link():
    links = build()[0]["precedent_law_links.jsonl"]
    p1 = {(r["law_key"], r["article_code"], r["old_version_explicit"], r["addendum_reference"]): r
          for r in by_serial(links, "1") if r["citation_context"] == "MAIN"}
    ok = p1[("주택임대차보호법", "000300", False, False)]
    assert ok["edition_status"] == "APPLICABLE_EDITION_UNVERIFIED" and ok["link_status"] == "CANDIDATE"
    assert ok["current_corpus_article_record_id"] and ok["applied_edition_record_id"] is None
    assert ok["legal_basis_verified"] is False
    old = p1[("주택임대차보호법", "000300", True, False)]
    assert old["edition_status"] == "OLD_VERSION_EXPLICIT" and old["current_corpus_article_record_id"] is None
    civil = p1[("민법", "061800", False, False)]  # 판결일 < 말뭉치 시행일
    assert civil["edition_status"] == "APPLICABLE_EDITION_NOT_AVAILABLE" and civil["link_status"] == "UNRESOLVED_EDITION"
    assert civil["current_corpus_article_record_id"] is None
    assert p1[("경매법", "000900", False, False)]["link_status"] == "UNRESOLVED_LAW"
    assert p1[("주택임대차보호법", "009900", False, False)]["link_status"] == "UNRESOLVED_ARTICLE"
    assert p1[("주택임대차보호법", "000200", False, True)]["edition_status"] == "ARTICLE_NOT_FOUND_IN_EDITION"
    old_case = by_serial(links, "5")[0]
    assert old_case["edition_status"] == "APPLICABLE_EDITION_NOT_AVAILABLE"
    assert {r["issue_number"] for r in by_serial(links, "1") if r["law_key"] == "민법"} == {"2"}


def test_reference_links_require_court_date_number():
    refs = by_serial(build()[0]["precedent_reference_links.jsonl"], "1", "citing_precedent_serial_number")
    status = {(r["cited_court_name_compare"], r["cited_case_number_compare"]): r for r in refs}
    matched = status[("대법원", "2024다2002")]
    assert matched["resolution_status"] == "INTERNAL_MATCHED" and matched["link_status"] == "CANDIDATE"
    # 같은 번호·날짜가 두 법원에 있어도 법원으로 구분한다 (줄 안에서 법원 승계)
    inherited = status[("대법원", "2024다3003")]
    assert inherited["cited_court_inherited_in_line"] and inherited["resolution_status"] == "INTERNAL_MATCHED"
    assert status[("서울고등법원", "2024다2002")]["resolution_status"] == "COURT_MISMATCH_UNRESOLVED"
    assert status[("대법원", "98다1")]["resolution_status"] == "EXTERNAL_UNRESOLVED"
    assert all(r["cited_precedent_handled_record_id"] is None for r in refs if r["link_status"] != "CANDIDATE")


def test_case_number_collision_recorded():
    master = {r["precedent_serial_number"]: r for r in build()[0]["precedent_master.jsonl"]}
    assert master["3"]["case_number_collision_count"] == 1 and master["4"]["case_number_collision_count"] == 1
    assert master["1"]["case_number_collision_count"] == 0


def test_risk_links_candidate_only_and_fk():
    out = build()[0]
    plinks = out["contract_precedent_links.jsonl"]
    assert {r["risk_type_id"] for r in by_serial(plinks, "1")} == {"CR-001", "CR-008"}
    assert {r["link_status"] for r in plinks} == {"CANDIDATE"}
    assert all(r["matched_field"] in risk.PRECEDENT_FIELDS and r["matched_terms"] for r in plinks)
    assert not by_serial(plinks, "5")  # 매칭 안 되면 억지 배정하지 않음
    evidence = out["contract_rule_case_evidence.jsonl"]
    link_ids = {r["handled_record_id"] for r in plinks + out["contract_case_links.jsonl"]}
    assert evidence and all(r["evidence_link_record_id"] in link_ids for r in evidence)
    assert all(r["rule_id"] == f"{r['risk_type_id']}-R001" for r in evidence)
    assert {r["approval_status"] for r in evidence} == {"NOT_REVIEWED"}
    assert {r["upstream_rule_status"] for r in evidence} == {"UNVERIFIED"}


def test_unknown_or_vague_keyword_rejected():
    with pytest.raises(ValueError):
        risk.validate_keywords({"CR-999": ["보증금반환"]}, TYPES)
    with pytest.raises(ValueError):
        risk.validate_keywords({"CR-001": ["보"]}, TYPES)


def test_missing_facts_null_and_scope_candidates():
    master = {r["precedent_serial_number"]: r for r in build()[0]["precedent_master.jsonl"]}
    assert all(r["factual_background"] is None and r["factual_background_status"] == prec.NOT_PROVIDED
               for r in master.values())
    assert master["1"]["scope_fit_status"] == "IN_SCOPE_CANDIDATE"
    assert master["4"]["scope_fit_status"] == "OUT_OF_SCOPE_CANDIDATE"
    assert master["1"]["order_section_record_id"] == "S1" and master["1"]["reason_section_record_id"] == "S2"


def test_qa_case_master_is_official_qa_not_victim_case():
    cases = build()[0]["prevention_case_master.jsonl"]
    assert len(cases) == 2
    assert {c["case_nature"] for c in cases} == {"OFFICIAL_QA_NOT_ACTUAL_VICTIM_CASE"}
    assert next(c for c in cases if c["qa_record_id"] == "Q2")["risk_type_candidate_ids"] == []


def test_documents_reference_only_inherit_license_and_pii():
    out, _, summary = build()
    docs = out["fraud_case_documents.jsonl"]
    assert len(docs) == 5 + 1 + 2 + 2 + 2 + 2
    assert {d["text"] for d in docs} == {None}
    assert not any(d["rag_target"] or d["embedding_target"] for d in docs)
    pages = [d for d in docs if d["source_file"] == "prevention_document_pages"]
    assert {d["table_use_status"] for d in pages} == {"NOT_USED_UNVERIFIED_AUTO_DETECTION"}
    hug = [d for d in docs if d["document_id"] == "hug_jeonse_casebook_2025"]
    assert {d["scenario_extraction_status"] for d in hug} == {"DEFERRED_PENDING_LICENSE"}
    assert {d["evidence_type"] for d in hug} == {"COUNSELING_SCENARIO"}
    guide = next(d for d in docs if d["source_record_id"] == "D1")
    assert guide["license_type"] == "KOGL_TYPE_4" and guide["service_use_status"].startswith("BLOCKED")
    assert {d["pii_review_status"] for d in docs} == {"HUMAN_REVIEW_PENDING"}
    lifelaw = {d["source_record_id"]: d for d in docs if d["evidence_type"] == "LIFELAW_PRECEDENT_SUMMARY"}
    assert lifelaw["LL1"]["precedent_match_status"] == "MATCHED_COURT_DATE_NUMBER"  # BOM은 비교값에서만 제거
    assert lifelaw["LL2"]["precedent_match_status"] == "NOT_EVALUATED_MISSING_KEY"
    assert summary["record_counts"]["precedent_master.jsonl"] == 5  # 생활법령 판례는 425건에 병합하지 않음


def test_no_text_copied_into_any_output():
    out, _, _ = build()
    dumped = json.dumps(out, ensure_ascii=False)
    assert SECRET_TEXT not in dumped
    assert all(r["service_eligible"] is False for rows in out.values() for r in rows)


def test_validation_passes_and_pii_check():
    out, _, _ = build()
    results = runner.validate_outputs(out, records())
    assert {r["status"] for r in results.values()} == {"PASS"}
    assert runner.pii_residual(out)["confirmed_counts"] == {}
    bad = {**out, "precedent_master.jsonl": [dict(out["precedent_master.jsonl"][0], service_eligible=True)]}
    assert runner.validate_outputs(bad, records())["precedent_master.jsonl"]["status"] == "FAIL"


# ---------------------------------------------------------------- 실행기 (합성 제한 root)

def setup_sources(tmp_path):
    recs = records()
    repo = tmp_path / "repo_data"
    base = repo / CFG["prevention_input"]["base_dir"]
    run_dir = base / "runs" / PRUN
    files, counts = [], {}
    for alias, name in runner.INPUT_ALIASES.items():
        write_jsonl(run_dir / name, recs[alias])
        files.append({"path": f"runs/{PRUN}/{name}", "sha256": sha256_file(run_dir / name)})
        counts[name] = len(recs[alias])
    write_json_atomic(run_dir / "manifest.json", {
        "run_id": PRUN, "status": "success", "pointer_name": "latest_success.json", "files": files,
        "output_record_counts": counts})
    write_json_atomic(base / "latest_success.json", {
        "run_id": PRUN, "manifest": f"runs/{PRUN}/manifest.json",
        "manifest_sha256": sha256_file(run_dir / "manifest.json")})

    root = (tmp_path / "restricted").resolve()
    out = {}
    for ds, run, names in (("legal_rag", LRUN, {"law_records.jsonl": "law_records"}),
                           ("contract_risk", CRUN, {"contract_risk_types.jsonl": "contract_risk_types",
                                                    "contract_risk_rules.jsonl": "contract_risk_rules"})):
        stage = root / staging(ds, run)
        entries = []
        for name, alias in names.items():
            write_jsonl(stage / name, recs[alias])
            entries.append({"path": (staging(ds, run) / name).as_posix(), "sha256": sha256_file(stage / name)})
        meta = root / "validation" / ds / "handling" / "runs" / run
        manifest = {"dataset_id": ds, "run_id": run, "outputs": entries, "status": "PENDING_APPROVAL"}
        if ds == "contract_risk":
            manifest["upstream_run_id"] = LRUN
            manifest["inputs"] = [out["legal_manifest"], *out["legal_outputs"]]
        write_json_atomic(meta / "manifest.json", manifest)
        write_json_atomic(meta / "validation_report.json", {"dataset_id": ds, "run_id": run, "status": "WARNING"})
        if ds == "legal_rag":
            out["legal_manifest"] = {"path": f"validation/legal_rag/handling/runs/{LRUN}/manifest.json",
                                     "sha256": sha256_file(meta / "manifest.json")}
            out["legal_outputs"] = entries
    return repo, root


def args(run_id, previous=None):
    zips = {f"{k}_zip": None for k in ("contract_data", "legal_data", "contract_meta", "legal_meta")}
    return argparse.Namespace(actor="tester", config=inputs_mod.CONFIG_PATH, run_id=run_id,
                              previous_run=previous, run_tests=False, **zips)


def test_runner_two_runs_reproducible_and_isolated(tmp_path, monkeypatch):
    repo, root = setup_sources(tmp_path)
    monkeypatch.setattr(inputs_mod, "REPO_DATA", repo)
    r1, r2 = "20260105T000000_aaaa", "20260105T000001_bbbb"
    assert runner.build_run(args(r1), root, r1, CFG)["status"] == "PENDING_VALIDATION"
    assert runner.build_run(args(r2, r1), root, r2, CFG)["status"] == "PENDING_VALIDATION"
    folder = root / "validation/fraud_cases/handling/runs" / r2
    report = read_json(folder / "validation_report.json")
    assert report["reproducibility"] == "PASS" and report["lineage_integrity"] == "PASS"
    assert report["file_integrity"] == "PASS" and report["pytest_status"] == "NOT_RUN"
    for name in ("schema.json", "data_dictionary.xlsx", "feature_definition.xlsx", "handling_report.md",
                 "run_context.json", "fraud_cases_summary.json"):
        assert (folder / name).is_file()
    assert (root / staging("fraud_cases", r2) / "lineage.parquet").is_file()
    check = read_json(folder / "reproducibility_check.json")
    assert check["manifest_hashes_verified"] == check["data_files"] == check["lineage"] == "PASS"
    assert check["lineage_rows"]["only_previous"] == check["lineage_rows"]["only_current"] == 0
    elig = read_json(root / "validation/fraud_cases/handling/service_eligibility.json")
    assert {a["eligibility_status"] for a in elig["approvals"]} == {"PENDING"}
    manifest = read_json(folder / "manifest.json")
    assert all((root / e["path"]).resolve().is_relative_to(root) for e in manifest["inputs"] + manifest["outputs"])
    ctx = read_json(folder / "run_context.json")
    assert ctx["upstream"]["contract_risk"]["run_id"] == CRUN and ctx["prevention_preprocessing_run_id"] == PRUN

    # 상류 파일 변조 → 실패하고 이전 실행은 보존
    first = root / staging("fraud_cases", r1) / "precedent_master.jsonl"
    before = sha256_file(first)
    law_file = root / staging("legal_rag", LRUN) / "law_records.jsonl"
    law_file.write_text(law_file.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    r3 = "20260105T000002_cccc"
    with pytest.raises(ValueError):
        runner.build_run(args(r3), root, r3, CFG)
    assert read_json(root / f"validation/fraud_cases/pipeline/runs/{r3}/pipeline_report.json")["status"] == "FAILED"
    assert not (root / "validation/fraud_cases/handling/runs" / r3).exists()
    assert sha256_file(first) == before


def test_prevention_input_hash_and_legacy_checks(tmp_path):
    repo, root = setup_sources(tmp_path)
    run_dir = repo / CFG["prevention_input"]["base_dir"] / "runs" / PRUN
    (run_dir / "lifelaw_qa_cleaned.jsonl").write_text("{}\n", encoding="utf-8")
    with pytest.raises(ValueError):
        inputs_mod.prepare_prevention(root, CFG, repo)
    legacy = {**CFG, "prevention_input": {**CFG["prevention_input"], "pointer": "latest_legacy_success.json"}}
    with pytest.raises(ValueError):
        inputs_mod.prepare_prevention(root, legacy, repo)


def test_existing_different_file_not_overwritten(tmp_path):
    dest = tmp_path / "a.txt"
    dest.write_text("old", encoding="utf-8")
    with pytest.raises(ValueError):
        inputs_mod._place(dest, b"new", "0" * 64)
    assert dest.read_text(encoding="utf-8") == "old"


def test_restricted_root_outside_repo_and_approved_only(tmp_path):
    with pytest.raises(ValueError):
        inputs_mod.restricted_root(inputs_mod.REPO_DATA / "storage" / "x", [inputs_mod.REPO_DATA / "storage" / "x"])
    with pytest.raises(ValueError):  # 레포 밖이어도 승인 목록에 없으면 거부
        inputs_mod.restricted_root(tmp_path / "other", CFG["approved_restricted_roots"])
    assert CFG["approved_restricted_roots"] == ["C:/FHI_restricted/fraud_cases"]


def test_sync_folder_rejected(tmp_path, monkeypatch):
    from data.handling.restricted_storage import approved_root, sync_problems
    synced = tmp_path / "OneDrive" / "x"
    synced.mkdir(parents=True)
    assert sync_problems(synced)
    with pytest.raises(ValueError):
        approved_root(synced, [synced], inputs_mod.REPO_DATA.parent)
    monkeypatch.setenv("OneDrive", str(tmp_path / "cloud"))
    (tmp_path / "cloud" / "r").mkdir(parents=True)
    assert sync_problems(tmp_path / "cloud" / "r")


# ---------------------------------------------------------------- GPT 교차 검수 재현 (v2)

def cites(line):
    return [(c["parse_status"], c["law"] and (c["law"]["law_key"], c["law"]["old_version_explicit"],
                                              c["law"]["addendum"]), c["article"], c["sub_units"], c["context"])
            for c in prec.parse_article_citations(line)]


def law_links_for(lines, day="2026-03-01"):
    recs = records()
    recs["precedent_records"] = [precedent("9", "2026다9", day=day, articles=lines)]
    return build(recs)[0]["precedent_law_links.jsonl"]


def test_current_and_old_version_same_article_kept_separately():
    links = law_links_for(["주택임대차보호법 제3조, 구 주택임대차보호법 제3조"])
    assert len(links) == 2
    by_old = {r["old_version_explicit"]: r for r in links}
    assert by_old[False]["link_status"] == "CANDIDATE"
    assert by_old[True]["edition_status"] == "OLD_VERSION_EXPLICIT"
    assert by_old[True]["current_corpus_article_record_id"] is None
    assert by_old[False]["handled_record_id"] != by_old[True]["handled_record_id"]


def test_repeated_citation_merged_with_locations_preserved():
    links = law_links_for(["주택임대차보호법 제3조", "[1] 주택임대차보호법 제3조 / [2] 주택임대차보호법 제3조"])
    plain = [r for r in links if r["issue_number"] is None]
    assert len(plain) == 1 and plain[0]["citation_count"] == 1
    assert len(links) == 3  # 쟁점이 다르면 따로 둔다
    links = law_links_for(["주택임대차보호법 제3조", "주택임대차보호법 제3조"])
    assert len(links) == 1 and links[0]["citation_count"] == 2
    assert [loc["line_index"] for loc in links[0]["citation_locations"]] == [0, 1]
    assert all(set(loc) >= {"char_start", "char_end", "parse_status", "sub_units"} for loc in links[0]["citation_locations"])


def test_article_and_addendum_same_number_kept_separately():
    links = law_links_for(["주택임대차보호법 제3조, 주택임대차보호법 부칙 제3조"])
    assert sorted(r["addendum_reference"] for r in links) == [False, True]
    add = next(r for r in links if r["addendum_reference"])
    assert add["link_status"] == "UNRESOLVED_ARTICLE" and add["edition_status_reason"] == "ADDENDUM_NOT_ARTICLE_CODED"


def test_different_paragraphs_of_same_article_preserved():
    links = law_links_for(["주택임대차보호법 제3조 제1항, 제3조 제2항"])
    assert len(links) == 1
    assert links[0]["sub_unit_refs"] == ["제1항", "제2항"]
    assert [loc["sub_units"] for loc in links[0]["citation_locations"]] == [["제1항"], ["제2항"]]
    assert SECRET_TEXT not in json.dumps(links, ensure_ascii=False)


def test_unparsed_law_name_not_inherited():
    result = cites("주택임대차보호법 제3조, 알수없는 표현 제4조")
    assert result[0][:3] == ("LAW_NAME_PARSED", ("주택임대차보호법", False, False), 3)
    assert result[1][:3] == ("LAW_NAME_UNPARSED", None, 4)
    links = law_links_for(["주택임대차보호법 제3조, 알수없는 표현 제4조, 제5조"])
    unresolved = [r for r in links if r["law_key"] is None]
    assert {r["citation_parse_status"] for r in unresolved} == {"LAW_NAME_UNPARSED", "PRECEDING_LAW_UNRESOLVED"}
    assert {r["link_status"] for r in unresolved} == {"UNRESOLVED_PARSE"}
    assert all(r["edition_status"] == "NOT_EVALUATED_LAW_UNRESOLVED" for r in unresolved)


def test_explicit_same_law_continuation_and_no_article():
    result = cites("주택임대차보호법 제3조, 제4조, 같은 법 시행령 제2조, 민법")
    assert [r[0] for r in result] == ["LAW_NAME_PARSED", "CONTINUATION", "EXPLICIT_SAME_LAW", "LAW_WITHOUT_ARTICLE"]
    assert result[2][1][0] == "주택임대차보호법시행령"
    assert result[3][1][0] == "민법" and result[3][2] is None
    assert cites("제5조")[0][0] == "NO_PRECEDING_LAW"
    assert cites("같은 법 제5조")[0][:2] == ("NO_PRECEDING_LAW", None)


def test_parsed_law_not_in_corpus_distinct_from_unparsed():
    links = law_links_for(["경매법 제9조, 알수없는 표현 제4조"])
    status = {r["citation_parse_status"]: r for r in links}
    assert status["LAW_NAME_PARSED"]["edition_status"] == "LAW_NOT_IN_CORPUS"
    assert status["LAW_NAME_PARSED"]["law_name_parse_status"] == "PARSED"
    assert status["LAW_NAME_UNPARSED"]["law_name_parse_status"] == "LAW_NAME_UNPARSED"


def test_unparsed_fragment_recorded_not_dropped():
    result = cites("주택임대차보호법 제3조, 이상한 문구, 민법 제618조")
    assert "UNPARSED_FRAGMENT" in [r[0] for r in result]
    frag = next(c for c in prec.parse_article_citations("주택임대차보호법 제3조, 이상한 문구, 민법 제618조")
                if c["parse_status"] == "UNPARSED_FRAGMENT")
    assert frag["char_end"] > frag["char_start"] > 0


def test_current_law_note_in_parenthesis_separate_context():
    result = cites("구 주택임대차보호법(2020. 1. 1. 법률 제1호로 개정되기 전의 것) 제3조(현행 제4조 참조), 제5조")
    main = [r for r in result if r[4] == "MAIN"]
    note = [r for r in result if r[4] != "MAIN"]
    assert [r[2] for r in main] == [3, 5] and all(r[1][1] for r in main)  # 바깥은 구법 문맥 유지
    assert note[0][0] == "EXPLICIT_CURRENT_SAME_LAW" and note[0][1] == ("주택임대차보호법", False, False)
    assert note[0][2] == 4


def test_article_effective_after_decision_not_applicable():
    recs = records()
    recs["law_records"] = [dict(law("주택임대차보호법", 3), article_effective_from="2026-06-01")]
    recs["precedent_records"] = [precedent("9", "2026다9", day="2026-03-01", articles=["주택임대차보호법 제3조"])]
    link = build(recs)[0]["precedent_law_links.jsonl"][0]
    assert link["edition_status"] == "APPLICABLE_EDITION_NOT_AVAILABLE"
    assert link["edition_status_reason"] == "ARTICLE_EFFECTIVE_AFTER_DECISION"
    assert link["current_corpus_article_record_id"] is None and link["link_status"] == "UNRESOLVED_EDITION"


def test_required_status_null_fails_validation():
    out, _, _ = build()
    for name, col in (("precedent_master.jsonl", "service_eligible"),
                      ("contract_precedent_links.jsonl", "link_status"),
                      ("contract_precedent_links.jsonl", "risk_type_id"),
                      ("contract_rule_case_evidence.jsonl", "rule_id"),
                      ("fraud_case_documents.jsonl", "pii_review_status"),
                      ("prevention_case_master.jsonl", "service_use_status")):
        bad = {**out, name: [dict(out[name][0], **{col: None})] + out[name][1:]}
        assert runner.validate_outputs(bad, records())[name]["status"] == "FAIL", (name, col)
    # 미해소 참조판례 대상 NULL은 의도된 값이므로 통과
    assert runner.validate_outputs(out, records())["precedent_reference_links.jsonl"]["status"] == "PASS"


def test_risk_type_id_and_handled_id_must_match_same_upstream_record():
    out, _, _ = build()
    link = out["contract_precedent_links.jsonl"][0]
    other = next(t["handled_record_id"] for t in TYPES if t["risk_type_id"] != link["risk_type_id"])
    bad = {**out, "contract_precedent_links.jsonl": [dict(link, risk_type_handled_record_id=other)]}
    assert runner.validate_outputs(bad, records())["contract_precedent_links.jsonl"]["status"] == "FAIL"
    ev = out["contract_rule_case_evidence.jsonl"][0]
    bad_rule = next(r["handled_record_id"] for r in RULES if r["rule_id"] != ev["rule_id"])
    bad = {**out, "contract_rule_case_evidence.jsonl": [dict(ev, rule_handled_record_id=bad_rule)]}
    assert runner.validate_outputs(bad, records())["contract_rule_case_evidence.jsonl"]["status"] == "FAIL"
