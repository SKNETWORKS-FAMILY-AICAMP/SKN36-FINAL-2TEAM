"""fraud_cases 핸들링 실행기 (Issue #89).

제한 root(레포 밖)에 입력을 준비·검증하고, staging 출력과 공통 관리 산출물을 만든다.
승인 전환·promote·rollback은 하지 않는다. 핸들링 성공은 서비스 승인이 아니다.

    python -m data.handling.legal.run_fraud_cases_handling --root C:/FHI_restricted/fraud_cases --actor <name> \
        --contract-data-zip <zip> --legal-data-zip <zip> --contract-meta-zip <zip> --legal-meta-zip <zip>
"""
import argparse
import json
import platform
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
import yaml

from data.common.manifest import file_entry, git_commit, new_run_id, now_kst, read_json, sha256_file, write_json_atomic
from data.common.promotion import digest, require, safe, staging, token
from data.common.validation import check_files, read_records, validate_rows
from data.handling.legal.common import write_jsonl
from data.handling.legal import fraud_cases_inputs as inputs_mod
from data.handling.legal import handle_fraud_precedents as prec
from data.handling.legal import handle_fraud_prevention_cases as cases
from data.handling.legal import handle_fraud_risk_links as risk
from data.handling.restricted_storage import sync_problems
from data.handling.run_checks import compare_with_previous
from data.preprocessing.prevention_living_common import scan_pii

OUTPUTS = (
    "precedent_master.jsonl", "precedent_law_links.jsonl", "precedent_reference_links.jsonl",
    "prevention_case_master.jsonl", "contract_case_links.jsonl", "contract_precedent_links.jsonl",
    "contract_rule_case_evidence.jsonl", "fraud_case_documents.jsonl",
)
INPUT_ALIASES = {
    "precedent_records": "precedent_records_cleaned.jsonl",
    "precedent_text_sections": "precedent_text_sections_cleaned.jsonl",
    "lifelaw_rule_summaries": "lifelaw_rule_summaries_cleaned.jsonl",
    "lifelaw_precedent_links": "lifelaw_precedent_links_cleaned.jsonl",
    "lifelaw_qa": "lifelaw_qa_cleaned.jsonl",
    "prevention_document_metadata": "prevention_document_metadata_cleaned.jsonl",
    "prevention_document_pages": "prevention_document_pages_cleaned.jsonl",
}
UPSTREAM_ALIASES = {
    "contract_risk_types": ("contract_risk", "contract_risk_types.jsonl"),
    "contract_risk_rules": ("contract_risk", "contract_risk_rules.jsonl"),
    "law_records": ("legal_rag", "law_records.jsonl"),
}
HEX_ID = re.compile(r"[0-9a-f]{64}")
INHERIT = {
    "pii_review_status": {"HUMAN_REVIEW_PENDING"},
    "service_use_status": {"BLOCKED_PENDING_PII_REVIEW", "BLOCKED_PENDING_LICENSE_AND_PII_REVIEW"},
}


def build_outputs(records, cfg, upstream_runs, law_file="law_records"):
    """입력 레코드 → (outputs{name: rows}, lineage[(out, hid, alias, input_id, kind)], summary)."""
    precedents = records["precedent_records"]
    risk_types, rules = records["contract_risk_types"], records["contract_risk_rules"]
    crun, lrun = upstream_runs["contract_risk"], upstream_runs["legal_rag"]
    keywords = cfg["risk_keywords"]
    risk.validate_keywords(keywords, risk_types)

    master_ids = prec.master_ids_for(precedents)
    case_ids = cases.case_ids_for(records["lifelaw_qa"])

    law_links, l_law = prec.build_law_links(precedents, master_ids, records["law_records"], lrun, law_file)
    ref_links, l_ref = prec.build_reference_links(precedents, master_ids)
    p_links, l_plink = risk.build_precedent_links(precedents, master_ids, keywords, risk_types, crun)
    c_links, l_clink = risk.build_case_links(records["lifelaw_qa"], case_ids, keywords, risk_types, crun)
    master, l_master = prec.build_master(precedents, records["precedent_text_sections"], master_ids,
                                         law_links, p_links, cfg)
    case_master, l_case = cases.build_case_master(records["lifelaw_qa"], case_ids, c_links)
    evidence, l_evid = risk.build_rule_evidence(
        [("contract_precedent_links.jsonl", p_links), ("contract_case_links.jsonl", c_links)], rules, crun)
    documents, l_doc = cases.build_documents(records, master_ids, case_ids, cfg)

    outputs = {
        "precedent_master.jsonl": master,
        "precedent_law_links.jsonl": law_links,
        "precedent_reference_links.jsonl": ref_links,
        "prevention_case_master.jsonl": case_master,
        "contract_case_links.jsonl": c_links,
        "contract_precedent_links.jsonl": p_links,
        "contract_rule_case_evidence.jsonl": evidence,
        "fraud_case_documents.jsonl": documents,
    }
    lineage = []
    for name, edges in (
        ("precedent_master.jsonl", l_master), ("precedent_law_links.jsonl", l_law),
        ("precedent_reference_links.jsonl", l_ref), ("prevention_case_master.jsonl", l_case),
        ("contract_case_links.jsonl", l_clink), ("contract_precedent_links.jsonl", l_plink),
        ("contract_rule_case_evidence.jsonl", l_evid), ("fraud_case_documents.jsonl", l_doc),
    ):
        lineage.extend((name, *edge) for edge in edges)
    return outputs, lineage, summarize(outputs, risk_types, cfg)


def summarize(outputs, risk_types, cfg):
    master = outputs["precedent_master.jsonl"]
    per_type = {}
    for t in sorted(risk_types, key=lambda t: t["risk_type_id"]):
        rid = t["risk_type_id"]
        per_type[rid] = {
            "precedent_records": len({r["precedent_serial_number"] for r in outputs["contract_precedent_links.jsonl"]
                                      if r["risk_type_id"] == rid}),
            "qa_records": len({r["qa_record_id"] for r in outputs["contract_case_links.jsonl"]
                               if r["risk_type_id"] == rid}),
            "rule_evidence_rows": sum(r["risk_type_id"] == rid for r in outputs["contract_rule_case_evidence.jsonl"]),
        }
    case_master = outputs["prevention_case_master.jsonl"]
    return {
        "record_counts": {n: len(rows) for n, rows in outputs.items()},
        "precedent_scope_fit": dict(Counter(r["scope_fit_status"] for r in master)),
        "precedent_case_type": dict(Counter(r["case_type_name"] for r in master)),
        "precedent_fraud_term_present": sum(r["fraud_term_present"] for r in master),
        "precedent_case_number_collisions": sum(r["case_number_collision_count"] > 0 for r in master),
        "law_link_status": dict(Counter(r["link_status"] for r in outputs["precedent_law_links.jsonl"])),
        "law_edition_status": dict(Counter(r["edition_status"] for r in outputs["precedent_law_links.jsonl"])),
        "law_name_parse_status": dict(Counter(r["law_name_parse_status"] for r in outputs["precedent_law_links.jsonl"])),
        "law_citation_parse_status": dict(Counter(
            r["citation_parse_status"] for r in outputs["precedent_law_links.jsonl"])),
        "law_citation_context": dict(Counter(r["citation_context"] for r in outputs["precedent_law_links.jsonl"])),
        "law_citation_occurrences": sum(r["citation_count"] for r in outputs["precedent_law_links.jsonl"]),
        "law_edition_status_reason": dict(Counter(
            r["edition_status_reason"] for r in outputs["precedent_law_links.jsonl"])),
        "reference_resolution_status": dict(Counter(
            r["resolution_status"] for r in outputs["precedent_reference_links.jsonl"])),
        "risk_type_candidates": per_type,
        "precedents_without_risk_candidate": sum(not r["risk_type_candidate_ids"] for r in master),
        "qa_without_risk_candidate": sum(not r["risk_type_candidate_ids"] for r in case_master),
        "document_evidence_types": dict(Counter(r["evidence_type"] for r in outputs["fraud_case_documents.jsonl"])),
        "lifelaw_precedent_match_status": dict(Counter(
            r["precedent_match_status"] for r in outputs["fraud_case_documents.jsonl"]
            if r["evidence_type"] == "LIFELAW_PRECEDENT_SUMMARY")),
        "proposed_risk_type_candidates": {
            "count": len(cfg.get("proposed_risk_type_candidates", [])),
            "status": "REPORTED_FOR_REVIEW_ONLY_NO_ID_CREATED",
        },
    }


def validate_outputs(outputs, records):
    """출력 검증. 공통 validate_rows의 allowed는 None을 허용하므로 필수 상태값·FK에는 not_null을 함께 건다.
    미해소 인용 대상처럼 NULL이 의도된 FK는 not_null에서 뺀다."""
    ids = lambda name: {(r["handled_record_id"],) for r in outputs[name]}
    master, cases_ = ids("precedent_master.jsonl"), ids("prevention_case_master.jsonl")
    master_pairs = {(r["handled_record_id"], r["precedent_serial_number"]) for r in outputs["precedent_master.jsonl"]}
    types = {(t["risk_type_id"],) for t in records["contract_risk_types"]}
    type_pairs = {(t["risk_type_id"], t["handled_record_id"]) for t in records["contract_risk_types"]}
    rule_pairs = {(r["rule_id"], r["handled_record_id"], r["risk_type_id"]) for r in records["contract_risk_rules"]}
    links = ids("contract_precedent_links.jsonl") | ids("contract_case_links.jsonl")
    link_pairs = {(r["handled_record_id"], r["risk_type_id"])
                  for r in outputs["contract_precedent_links.jsonl"] + outputs["contract_case_links.jsonl"]}
    laws = {(r["handled_record_id"],) for r in records["law_records"] if r["record_type"] == "article"}
    flags = dict(service_eligible={False}, **INHERIT)
    status_cols = ("handled_record_id", "service_eligible", "service_use_status", "pii_review_status")
    n_prec = len(records["precedent_records"])
    n_docs = sum(len(records[a]) for a in (
        "precedent_records", "lifelaw_rule_summaries", "lifelaw_precedent_links", "lifelaw_qa",
        "prevention_document_metadata", "prevention_document_pages"))
    common = dict(types={"handled_record_id": str, "service_eligible": bool})
    link_cols = (*status_cols, "link_status", "risk_type_id", "risk_type_handled_record_id",
                 "matched_terms", "matched_field", "source_locator", "upstream_run_id")
    return {
        "precedent_master.jsonl": validate_rows(
            outputs["precedent_master.jsonl"], primary_key=("handled_record_id",), expected_count=n_prec,
            not_null=(*status_cols, "precedent_serial_number", "precedent_record_id", "decision_date",
                      "court_name_raw", "scope_fit_status", "evidence_use_status", "legal_basis_verified"),
            allowed={"scope_fit_status": prec.SCOPE_STATUSES, "evidence_type": {"PRECEDENT"},
                     "legal_basis_verified": {False}, "evidence_use_status": {"PENDING_REVIEW"},
                     "fraud_label_status": {"NOT_LABELED_CANDIDATE_ONLY"}, "factual_background": {None},
                     "court_reasoning": {None}, **flags},
            dates=("decision_date",), **common),
        "precedent_law_links.jsonl": validate_rows(
            outputs["precedent_law_links.jsonl"], primary_key=("handled_record_id",),
            not_null=(*status_cols, "link_status", "edition_status", "edition_status_reason",
                      "citation_parse_status", "citation_context", "precedent_handled_record_id",
                      "legal_basis_verified", "citation_locations"),
            references={("precedent_handled_record_id", "precedent_serial_number"): master_pairs,
                        ("current_corpus_article_record_id",): laws},
            allowed={"edition_status": prec.EDITION_STATUSES, "link_status": prec.LAW_LINK_STATUSES,
                     "citation_parse_status": prec.CITATION_PARSE_STATUSES,
                     "citation_context": prec.CITATION_CONTEXTS,
                     "legal_basis_verified": {False}, "applied_edition_record_id": {None}, **flags},
            **common),
        "precedent_reference_links.jsonl": validate_rows(
            outputs["precedent_reference_links.jsonl"], primary_key=("handled_record_id",),
            not_null=(*status_cols, "link_status", "resolution_status", "citing_precedent_handled_record_id"),
            references={("citing_precedent_handled_record_id",): master,
                        ("cited_precedent_handled_record_id",): master},
            allowed={"resolution_status": prec.REFERENCE_STATUSES, "link_status": {"CANDIDATE", "UNRESOLVED"},
                     **flags},
            dates=("cited_decision_date",), **common),
        "prevention_case_master.jsonl": validate_rows(
            outputs["prevention_case_master.jsonl"], primary_key=("handled_record_id",),
            expected_count=len(records["lifelaw_qa"]),
            not_null=(*status_cols, "qa_record_id", "evidence_type", "case_nature"),
            allowed={"evidence_type": {"OFFICIAL_QA"}, "case_nature": {"OFFICIAL_QA_NOT_ACTUAL_VICTIM_CASE"},
                     **flags}, **common),
        "contract_case_links.jsonl": validate_rows(
            outputs["contract_case_links.jsonl"], primary_key=("handled_record_id",),
            not_null=(*link_cols, "case_handled_record_id"),
            references={("risk_type_id", "risk_type_handled_record_id"): type_pairs,
                        ("case_handled_record_id",): cases_},
            allowed={"link_status": {"CANDIDATE"}, **flags}, **common),
        "contract_precedent_links.jsonl": validate_rows(
            outputs["contract_precedent_links.jsonl"], primary_key=("handled_record_id",),
            not_null=(*link_cols, "precedent_handled_record_id"),
            references={("risk_type_id", "risk_type_handled_record_id"): type_pairs,
                        ("precedent_handled_record_id", "precedent_serial_number"): master_pairs},
            allowed={"link_status": {"CANDIDATE"}, **flags}, **common),
        "contract_rule_case_evidence.jsonl": validate_rows(
            outputs["contract_rule_case_evidence.jsonl"], primary_key=("handled_record_id",),
            not_null=(*status_cols, "link_status", "approval_status", "rule_id", "rule_handled_record_id",
                      "risk_type_id", "evidence_link_record_id", "evidence_link_file"),
            references={("rule_id", "rule_handled_record_id", "risk_type_id"): rule_pairs,
                        ("risk_type_id",): types, ("evidence_link_record_id",): links,
                        ("evidence_link_record_id", "risk_type_id"): link_pairs},
            allowed={"link_status": {"CANDIDATE"}, "approval_status": {"NOT_REVIEWED"},
                     "evidence_link_file": {"contract_precedent_links.jsonl", "contract_case_links.jsonl"},
                     **flags}, **common),
        "fraud_case_documents.jsonl": validate_rows(
            outputs["fraud_case_documents.jsonl"], primary_key=("handled_record_id",), expected_count=n_docs,
            not_null=(*status_cols, "evidence_type", "source_record_id", "text_status", "retrieval_scope",
                      "rag_target", "embedding_target"),
            allowed={"evidence_type": cases.EVIDENCE_TYPES, "text": {None}, "rag_target": {False},
                     "embedding_target": {False}, "retrieval_scope": {"INTERNAL_REVIEW_ONLY"},
                     "table_use_status": {None, "NOT_USED_UNVERIFIED_AUTO_DETECTION"}, **flags},
            **common),
    }


def pii_residual(outputs):
    """출력 문자열에서 확정 개인정보 패턴이 없는지 확인한다. 건수만 반환한다."""
    confirmed, candidates = Counter(), 0
    for rows in outputs.values():
        for row in rows:
            for value in row.values():
                texts = value if isinstance(value, list) else [value]
                for text in texts:
                    if isinstance(text, str) and not HEX_ID.fullmatch(text):  # 결정적 ID(16진수) 제외
                        found = scan_pii(text)
                        confirmed.update(found["confirmed"])
                        candidates += found["candidate_count"]
    return {"confirmed_counts": dict(confirmed), "name_candidate_count": candidates}


def build_run(args, root, run, cfg):
    from data.common.metadata import generate_metadata
    from data.common.pipeline import report_path

    dataset = cfg["dataset_id"]
    require(not sync_problems(root), "동기화·공유 경로로 보여 중단")
    stage_rel = staging(dataset, run)
    stage = safe(root, stage_rel.as_posix())
    management = root / "validation" / dataset / "handling" / "runs" / run
    pipeline_path = report_path(root, dataset, run)
    require(not any(p.exists() for p in (stage, management, pipeline_path)), f"Run already exists: {run}")
    pipeline = {"dataset_id": dataset, "run_id": run, "status": "RUNNING", "started_at": now_kst(), "stages": []}
    write_json_atomic(pipeline_path, pipeline)
    try:
        zips = {k: getattr(args, f"{k}_zip") for k in ("contract_data", "legal_data", "contract_meta", "legal_meta")}
        prevention = inputs_mod.prepare_prevention(root, cfg, inputs_mod.REPO_DATA)
        upstream = inputs_mod.prepare_upstream(root, cfg, zips)
        pipeline["stages"].append({"stage": "prepare_inputs", "status": "PASS"})

        alias_paths = {a: f"{prevention['dir']}/{n}" for a, n in INPUT_ALIASES.items()}
        for alias, (ds, name) in UPSTREAM_ALIASES.items():
            alias_paths[alias] = (staging(ds, upstream[ds]["run_id"]) / name).as_posix()
        evidence = [*prevention["evidence"], *upstream["contract_risk"]["evidence"], *upstream["legal_rag"]["evidence"]]
        input_paths = [*alias_paths.values(), *evidence]
        inputs_mod.verify_inputs(root, input_paths)
        input_entries = [file_entry(safe(root, p), root) for p in input_paths]

        records = {a: read_records(safe(root, p)) for a, p in alias_paths.items()}
        upstream_runs = {ds: upstream[ds]["run_id"] for ds in ("contract_risk", "legal_rag")}
        outputs, lineage, summary = build_outputs(records, cfg, upstream_runs)
        results = validate_outputs(outputs, records)
        require(all(r["status"] == "PASS" for r in results.values()),
                f"Output validation failed: { {n: r['errors'] for n, r in results.items() if r['errors']} }")
        pii = pii_residual(outputs)
        require(not pii["confirmed_counts"], "출력에서 확정 개인정보 패턴 발견")
        pipeline["stages"].append({"stage": "handle", "status": "PASS"})

        implementation = [file_entry(Path(m.__file__).resolve(), Path(m.__file__).resolve().parent)
                          for m in (sys.modules[__name__], inputs_mod, prec, cases, risk)]
        context = {
            "dataset_id": dataset, "run_id": run, "git_commit": git_commit(Path(__file__).resolve().parents[3]),
            "python_version": platform.python_version(), "pyarrow_version": pa.__version__,
            "pyyaml_version": yaml.__version__,
            "handling_version": cfg["handling_version"], "calculation_version": cfg["calculation_version"],
            "config_sha256": sha256_file(args.config),
            "implementation": implementation,
            "prevention_preprocessing_run_id": prevention["run_id"],
            "upstream": {ds: {"run_id": upstream[ds]["run_id"],
                              "manifest_status": upstream[ds]["manifest"].get("status"),
                              "validation_status": upstream[ds]["report"].get("status")}
                         for ds in ("contract_risk", "legal_rag")},
            "input_preparation_actions": {k: upstream["actions"].get(k) or prevention["actions"].get(k)
                                          for k in sorted({*upstream["actions"], *prevention["actions"]})},
            "service_status": "INTERNAL_REVIEW_ONLY_PENDING_PII_AND_LICENSE_REVIEW",
        }
        if args.previous_run:
            previous = root / "validation" / dataset / "handling" / "runs" / token(args.previous_run)
            prior = read_json(previous / "manifest.json")
            prior_context = read_json(previous / "run_context.json")
            require(args.previous_run != run and prior["inputs"] == input_entries
                    and all(prior_context[k] == context[k] for k in (
                        "implementation", "python_version", "pyarrow_version", "config_sha256",
                        "handling_version", "calculation_version", "upstream")),
                    "Previous run has different evidence, code, environment, or configuration")

        test_status = "NOT_RUN"
        if args.run_tests:
            ret = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                  "data/tests/test_fraud_cases_handling.py"],
                                 cwd=Path(__file__).resolve().parents[3], check=False)
            test_status = "PASS" if ret.returncode == 0 else "FAIL"

        stage.mkdir(parents=True, exist_ok=False)
        ids = {alias_paths[a]: ("handled_record_id" if a in UPSTREAM_ALIASES else "record_id")
               for a in alias_paths}
        relations = []
        for name, rows in outputs.items():
            write_jsonl(stage / name, rows)
            require(read_records(stage / name) == json.loads(json.dumps(rows)), f"JSONL round trip failed: {name}")
            ids[(stage_rel / name).as_posix()] = "handled_record_id"
        for out, hid, alias, input_id, kind in lineage:
            src = (stage_rel / alias).as_posix() if alias in outputs else alias_paths[alias]
            out_path = (stage_rel / out).as_posix()
            relations.append(dict(output_file=out_path, handled_record_id=hid, input_file=src,
                                  input_record_id=input_id, relation_type=kind,
                                  lineage_id=digest([out_path, hid, src, input_id, kind])))
        # 출력→출력(규칙 근거→연결) 엣지의 원천 파일도 lineage 입력 목록에 있어야 한다.
        lineage_inputs = [e["path"] for e in input_entries]

        require(check_files(root, input_entries), "Input evidence changed during handling")
        warnings = [
            "모든 연결은 CANDIDATE이며 법적 근거 검증(legal_basis_verified)은 false입니다.",
            "판례·QA 원천의 개인정보 검토가 대기 중이므로 서비스 사용이 차단되어 있습니다.",
            "판결 당시 적용 법령 판본은 말뭉치에 없어 확인할 수 없습니다.",
            "HUG 상담 시나리오 추출은 이용조건 확인 전까지 보류되었습니다.",
            "공식 PDF 이용조건(KOGL 제4유형·미확인)이 확정되지 않았습니다.",
        ]
        report = generate_metadata(
            dataset, run, lineage_inputs, list(outputs), id_columns=ids, relations=relations,
            results=results, features={"INTERNAL_REVIEW_fraud_case_evidence": list(outputs)},
            actor=args.actor, previous_run=args.previous_run, pytest_status=test_status,
            warnings=warnings, root=root,
            definitions=[
                ("scope_fit_status", "주택임대차보호법 인용·임대차 용어·위험 유형 후보 신호 조합", "검토 우선순위 후보"),
                ("edition_status", "법령명·조문·판본(판결일 대비 말뭉치 시행일) 구분", "적용 판본 미확정 표시"),
                ("resolution_status", "법원+선고일+사건번호 일치 여부", "참조판례 내부 연결 후보"),
                ("risk_type_id 연결", "허용 필드 내 사전 용어 일치(KEYWORD_DICTIONARY_V1)", "계약 위험 근거 후보"),
            ],
        )
        write_json_atomic(management / "run_context.json", context)
        write_json_atomic(management / "fraud_cases_summary.json", {**summary, "pii_residual_check": pii})
        if args.previous_run:
            check = compare_with_previous(root, dataset, args.previous_run, run)
            write_json_atomic(management / "reproducibility_check.json", check)
            pipeline["reproducibility_check"] = {k: check[k] for k in ("manifest_hashes_verified", "data_files", "lineage")}
        pipeline["stages"].append({"stage": "validate_metadata", "status": report["status"]})
        if report["status"] == "FAIL":
            pipeline["status"] = "FAILED"
        elif (test_status == report["reproducibility"] == "PASS"
              and pipeline.get("reproducibility_check", {}).get("lineage") == "PASS"):
            pipeline["status"] = "PENDING_APPROVAL"  # 승인 대기 표시일 뿐 승인 전환이 아님
        else:
            pipeline["status"] = "PENDING_VALIDATION"
        pipeline["summary"] = summary["record_counts"]
        return pipeline
    except Exception as exc:
        pipeline["status"] = "FAILED"
        pipeline["error_type"] = type(exc).__name__
        raise
    finally:
        pipeline["finished_at"] = now_kst()
        write_json_atomic(pipeline_path, pipeline)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", required=True, type=Path, help="레포 밖 제한 root")
    parser.add_argument("--actor", required=True, help="검토 대기 기록을 만드는 실행자")
    parser.add_argument("--config", type=Path, default=inputs_mod.CONFIG_PATH)
    for name in ("contract-data", "legal-data", "contract-meta", "legal-meta"):
        parser.add_argument(f"--{name}-zip", type=Path, default=None)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--previous-run", help="동일 입력·코드·환경의 비교 실행 ID")
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args(argv)
    cfg = inputs_mod.load_config(args.config)
    root = inputs_mod.restricted_root(args.root, cfg["approved_restricted_roots"])
    run = token(args.run_id or new_run_id())
    report = build_run(args, root, run, cfg)
    print(f"{cfg['dataset_id']} {run}: {report['status']}")
    print(json.dumps(report["summary"], ensure_ascii=False))
    if report.get("reproducibility_check"):
        print("reproducibility:", json.dumps(report["reproducibility_check"]))
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
