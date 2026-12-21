"""Audit contract candidate migration without granting legal or service approval."""
import argparse
from collections import Counter, defaultdict

import yaml

from data.common.manifest import file_entry, new_run_id, now_kst, read_json, write_manifest
from data.common.promotion import DATA, staging, token, verify
from data.common.validation import read_records
from data.handling.legal.common import write_jsonl

VERSION = "1.0.0"


def unique(rows, key):
    indexed = {}
    for row in rows:
        value = row[key]
        if not value or value in indexed:
            raise ValueError(f"Invalid or duplicate {key}")
        indexed[value] = row
    return indexed


def load_run(dataset, run):
    token(run)
    manifest_path = DATA / "validation" / dataset / "handling/runs" / run / "manifest.json"
    manifest = read_json(manifest_path)
    if (manifest["dataset_id"], manifest["run_id"], manifest["status"]) != (dataset, run, "PENDING_APPROVAL"):
        raise ValueError("Invalid handling manifest")
    entries = [file_entry(manifest_path, DATA), *manifest["outputs"]]
    verify(DATA, entries)
    return manifest, entries, DATA / staging(dataset, run)


def load_file(root, name, manifest):
    path = root / f"{name}.jsonl"
    if file_entry(path, DATA) not in manifest["outputs"]:
        raise ValueError(f"Untracked output: {name}")
    return read_records(path)


def article_key(row):
    return str(int(row["law_id"])), row["article_code"]


def edition_key(row):
    return str(int(row["law_mst"])), row["effective_from"]


def detail_matches(details, articles):
    indexed = unique([r for r in details if r["kind"] == "article_structure" and r.get("local_record_id")], "local_record_id")
    matched = set()
    for rid, article in articles.items():
        row = indexed.get(rid)
        if (row and row["status"] == "MATCH" and row.get("article_date_status") == "MATCH"
                and row["law_edition_id"] == article["law_edition_id"]
                and row["key"] == article["article_code"]):
            matched.add(rid)
    return matched


def candidate_groups(links, articles):
    groups = defaultdict(set)
    unique(links, "link_id")
    for link in links:
        ids = link["candidate_record_ids"]
        if len(ids) != len(set(ids)) or not set(ids) <= articles.keys():
            raise ValueError("Invalid candidate IDs")
        if link["legal_basis_verified"] is not False or link["service_eligible"] is not False:
            raise ValueError("Unexpected legal or service approval")
        if link["link_status"] != ("CANDIDATE" if ids else "TARGET_NOT_FOUND"):
            raise ValueError("Invalid link status")
        for rid in ids:
            article = articles[rid]
            if article["effective_status"] != "EFFECTIVE_DATE_REACHED_UNVERIFIED":
                raise ValueError("Candidate is not an eligible review target")
            key = (link["source_record_id"], link["link_type"], *article_key(article))
            groups[key].add(rid)
    return groups


def compare_candidates(old_links, new_links, old_articles, new_articles, matched):
    old = candidate_groups(old_links, old_articles)
    new = candidate_groups(new_links, new_articles)
    results = []
    for key in sorted(old.keys() | new.keys()):
        left, right = sorted(old.get(key, ())), sorted(new.get(key, ()))
        edition_changed = content_changed = None
        if len(left) > 1 or len(right) > 1:
            status = "AMBIGUOUS_EDITION"
        elif not left:
            status = "ADDED_CANDIDATE"
        elif not right:
            status = "REMOVED_CANDIDATE"
        else:
            a, b = old_articles[left[0]], new_articles[right[0]]
            edition_changed = edition_key(a) != edition_key(b)
            content_changed = any(a.get(k) != b.get(k) for k in (
                "article_structure", "article_text", "article_title", "article_effective_from"))
            status = "CONTENT_CHANGED" if content_changed else "EDITION_CHANGED" if edition_changed else "ID_CHANGED" if left != right else "UNCHANGED"
        results.append({
            "source_record_id": key[0], "link_type": key[1], "law_id": key[2], "article_code": key[3],
            "old_candidate_ids": left, "new_candidate_ids": right,
            "status": status, "edition_changed": edition_changed, "content_changed": content_changed,
            "official_detail_status": "NOT_APPLICABLE" if not right else "MATCH" if set(right) <= matched else "REVIEW_REQUIRED",
            "legal_basis_verified": False, "service_eligible": False,
        })
    return results


def audit_rules(rules, reviews, links, matched):
    rule_index = unique(rules, "rule_id")
    review_index = unique(reviews, "rule_id")
    link_index = unique(links, "link_id")
    if set(rule_index) != set(review_index) or len(rules) != 16 or len({r["risk_type_id"] for r in rules}) != 16:
        raise ValueError("Risk rule coverage mismatch")
    result = []
    for rule_id, rule in sorted(rule_index.items()):
        row = review_index[rule_id]
        if row["risk_type_id"] != rule["risk_type_id"] or row["legal_basis_verified"] is not False or row["service_eligible"] is not False or rule["automatic_decision_allowed"] is not False or rule["service_eligible"] is not False:
            raise ValueError("Invalid rule review")
        allowed_sources = set(rule["source_record_ids"]) | set(row["guidance_candidate_ids"]) | {rule["handled_record_id"]}
        expected_links = {link["link_id"] for link in links if link["source_record_id"] in allowed_sources}
        if set(row["law_link_ids"]) != expected_links:
            raise ValueError("Rule link coverage mismatch")
        candidates = {rid for lid in expected_links for rid in link_index[lid]["candidate_record_ids"]}
        if candidates != set(row["law_candidate_ids"]):
            raise ValueError("Rule candidate coverage mismatch")
        result.append({"rule_id": rule_id, "risk_type_id": rule["risk_type_id"],
                       "candidate_count": len(candidates), "matched_detail_count": len(candidates & matched),
                       "guidance_count": len(row["guidance_candidate_ids"]),
                       "official_detail_status": "MISSING" if not candidates else "MATCH" if candidates <= matched else "REVIEW_REQUIRED",
                       "legal_basis_verified": False, "automatic_decision_allowed": False, "service_eligible": False})
    return result


def main(old_contract, new_contract, detail_run):
    token(detail_run)
    if old_contract == new_contract:
        raise ValueError("Distinct contract runs required")
    evidence = {}

    def add_entries(entries):
        for entry in entries:
            if entry["path"] in evidence and evidence[entry["path"]] != entry:
                raise ValueError("Conflicting input evidence")
            evidence[entry["path"]] = entry

    def contract_bundle(run):
        cm, ce, cr = load_run("contract_risk", run)
        legal_run = cm["upstream_run_id"]
        lm, le, lr = load_run("legal_rag", legal_run)
        expected = [le[0], file_entry(lr / "law_records.jsonl", DATA), file_entry(lr / "document_records.jsonl", DATA)]
        if not all(e in cm["inputs"] for e in expected):
            raise ValueError("Contract upstream evidence mismatch")
        add_entries(ce + le)
        articles = unique([r for r in load_file(lr, "law_records", lm) if r["record_type"] == "article"], "handled_record_id")
        links = load_file(cr, "contract_law_links", cm)
        rules = load_file(cr, "contract_risk_rules", cm)
        reviews = load_file(cr, "contract_rule_evidence_review", cm)
        sources = set()
        for name in ("contract_clause_master", "contract_special_terms", "contract_checklist", "contract_risk_rules"):
            sources.update(unique(load_file(cr, name, cm), "handled_record_id"))
        if any(link["source_record_id"] not in sources for link in links):
            raise ValueError("Contract link source missing")
        return legal_run, lm, lr, articles, links, rules, reviews

    old_legal, _, _, old_articles, old_links, old_rules, old_reviews = contract_bundle(old_contract)
    new_legal, lm, lr, new_articles, new_links, new_rules, new_reviews = contract_bundle(new_contract)
    if old_legal == new_legal:
        raise ValueError("Distinct upstream legal runs required")
    if {(r["rule_id"], r["risk_type_id"]) for r in old_rules} != {(r["rule_id"], r["risk_type_id"]) for r in new_rules}:
        raise ValueError("Risk rule identity changed")
    # Check the baseline's existing rule coverage too, without assigning official status.
    audit_rules(old_rules, old_reviews, old_links, set())
    detail_dir = DATA / "validation/legal_rag/detail_verification/runs" / detail_run
    detail_path = detail_dir / "detail_verification_report.json"
    report = read_json(detail_path)
    if (report["dataset_id"], report["run_id"], report["source_run_id"], report["service_eligibility"]) != ("legal_rag", detail_run, new_legal, "PENDING"):
        raise ValueError("Detail verification run mismatch")
    law_manifest = DATA / "validation/legal_rag/handling/runs" / new_legal / "manifest.json"
    if not all(file_entry(p, DATA) in report["inputs"] for p in (law_manifest, lr / "law_records.jsonl")):
        raise ValueError("Detail verification upstream mismatch")
    detail_rows = detail_dir / "detail_results.jsonl"
    if file_entry(detail_rows, DATA) not in report["outputs"]:
        raise ValueError("Detail results not tracked")
    add_entries([file_entry(detail_path, DATA)] + report["inputs"] + report["outputs"])
    verify(DATA, list(evidence.values()))
    masters = unique([r for r in load_file(lr, "law_records", lm) if r["record_type"] == "metadata"], "law_edition_id")
    editions = unique(report["editions"], "law_edition_id")
    if set(editions) != set(masters) or any(e["status"] != "MATCH" for e in editions.values()):
        raise ValueError("Official edition verification incomplete")
    matched = detail_matches(read_records(detail_rows), new_articles)
    comparisons = compare_candidates(old_links, new_links, old_articles, new_articles, matched)
    rules = audit_rules(new_rules, new_reviews, new_links, matched)
    link_review = [{"link_id": r["link_id"], "source_record_id": r["source_record_id"],
                    "candidate_record_ids": r["candidate_record_ids"],
                    "official_detail_status": "MISSING" if not r["candidate_record_ids"] else "MATCH" if set(r["candidate_record_ids"]) <= matched else "REVIEW_REQUIRED",
                    "legal_basis_verified": False, "service_eligible": False} for r in new_links]
    config_path = DATA / "configs/fraud_cases.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8-sig"))
    fraud_upstream = {name: config["upstream"][name]["run_id"] for name in ("contract_risk", "legal_rag")}
    add_entries([file_entry(config_path, DATA)])
    verify(DATA, list(evidence.values()))
    fraud_status = "CONFIG_ALIGNED_NOT_RERUN" if fraud_upstream == {"contract_risk": new_contract, "legal_rag": new_legal} else "UPSTREAM_RELINK_REQUIRED"
    run = new_run_id()
    out = DATA / "validation/contract_risk/relink_verification/runs" / run
    out.mkdir(parents=True, exist_ok=False)
    outputs = []
    for name, rows in (("candidate_migration", comparisons), ("contract_link_review", link_review), ("rule_evidence_review", rules)):
        path = out / f"{name}.jsonl"
        write_jsonl(path, rows)
        if read_records(path) != rows:
            raise ValueError("Output verification failed")
        outputs.append(file_entry(path, DATA))
    complete = matched == set(new_articles) and all(r["official_detail_status"] != "REVIEW_REQUIRED" for r in link_review)
    summary = {"dataset_id": "contract_risk", "run_id": run, "verification_version": VERSION,
               "old_contract_run_id": old_contract, "new_contract_run_id": new_contract,
               "old_legal_run_id": old_legal, "new_legal_run_id": new_legal, "detail_verification_run_id": detail_run,
               "verified_at": now_kst(), "status": "PASS" if complete else "REVIEW_REQUIRED",
               "old_link_count": len(old_links), "new_link_count": len(new_links),
               "official_articles_matched": len(matched), "official_articles_expected": len(new_articles),
               "migration_counts": dict(Counter(r["status"] for r in comparisons)),
               "link_detail_counts": dict(Counter(r["official_detail_status"] for r in link_review)),
               "rule_detail_counts": dict(Counter(r["official_detail_status"] for r in rules)),
               "fraud_config_upstream": fraud_upstream, "fraud_integration_status": fraud_status,
               "service_eligibility": "PENDING", "inputs": list(evidence.values()), "outputs": outputs}
    write_manifest(out / "relink_verification_report.json", summary)
    for key in ("status", "official_articles_matched", "official_articles_expected", "old_link_count", "new_link_count", "migration_counts", "link_detail_counts", "rule_detail_counts", "fraud_integration_status", "service_eligibility"):
        print(key.upper(), summary[key])
    print("RUN ID:", run)
    print("OUTPUT:", out)
    if not complete:
        raise SystemExit(1)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("old_contract")
    parser.add_argument("new_contract")
    parser.add_argument("detail_run")
    main(**vars(parser.parse_args()))
