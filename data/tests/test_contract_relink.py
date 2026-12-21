from copy import deepcopy

import pytest

from data.validation.contract_risk.verify_contract_relink import (
    audit_rules, compare_candidates, detail_matches,
)


def article(rid, date="2026-01-01", text="text", mst="100"):
    return {"handled_record_id": rid, "law_id": "000001", "law_mst": mst,
            "article_code": "000100", "law_edition_id": "edition-" + date,
            "effective_from": date, "effective_status": "EFFECTIVE_DATE_REACHED_UNVERIFIED",
            "article_text": text, "article_structure": {"text": text},
            "article_effective_from": date, "article_title": "title"}


def link(rid, ids, source="source"):
    return {"link_id": rid, "source_record_id": source, "link_type": "ARTICLE_TITLE_CANDIDATE",
            "candidate_record_ids": ids, "link_status": "CANDIDATE" if ids else "TARGET_NOT_FOUND",
            "legal_basis_verified": False, "service_eligible": False}


def detail(row):
    return {"kind": "article_structure", "local_record_id": row["handled_record_id"],
            "status": "MATCH", "article_date_status": "MATCH", "law_edition_id": row["law_edition_id"],
            "key": row["article_code"]}


def test_id_migration():
    a, b = article("old"), article("new")
    result, = compare_candidates([link("a", ["old"])], [link("b", ["new"])],
                                 {"old": a}, {"new": b}, {"new"})
    assert result["status"] == "ID_CHANGED"
    assert result["official_detail_status"] == "MATCH"
    assert result["legal_basis_verified"] is False
    assert result["service_eligible"] is False


def test_changed_edition_and_content():
    a, b = article("old"), article("new", "2026-02-01", "changed")
    result, = compare_candidates([link("a", ["old"])], [link("b", ["new"])],
                                 {"old": a}, {"new": b}, set())
    assert result["status"] == "CONTENT_CHANGED"
    assert result["edition_changed"] is True
    assert result["official_detail_status"] == "REVIEW_REQUIRED"


def test_added_and_removed():
    a, b = article("old"), article("new")
    rows = compare_candidates([link("a", ["old"], "first")], [link("b", ["new"], "second")],
                              {"old": a}, {"new": b}, {"new"})
    assert {r["status"] for r in rows} == {"ADDED_CANDIDATE", "REMOVED_CANDIDATE"}


def test_ambiguous_edition():
    a, b, c = article("old"), article("new"), article("other", "2026-02-01")
    row, = compare_candidates([link("a", ["old"])], [link("b", ["new", "other"])],
                              {"old": a}, {"new": b, "other": c}, {"new", "other"})
    assert row["status"] == "AMBIGUOUS_EDITION"
    assert row["legal_basis_verified"] is False


@pytest.mark.parametrize("bad_ids", [["missing"], ["new", "new"]])
def test_bad_link_rejected(bad_ids):
    with pytest.raises(ValueError):
        compare_candidates([], [link("b", bad_ids)], {}, {"new": article("new")}, set())


def test_approval_rejected():
    row = link("b", ["new"])
    row["legal_basis_verified"] = True
    with pytest.raises(ValueError):
        compare_candidates([], [row], {}, {"new": article("new")}, {"new"})


@pytest.mark.parametrize("field,value", [("status", "MISMATCH"), ("article_date_status", "REVIEW_REQUIRED"),
                                         ("law_edition_id", "other"), ("key", "000200")])
def test_detail_mismatch(field, value):
    row = article("new")
    evidence = detail(row)
    evidence[field] = value
    assert detail_matches([evidence], {"new": row}) == set()


def test_detail_match():
    row = article("new")
    assert detail_matches([detail(row)], {"new": row}) == {"new"}


def rule_fixture():
    rules, reviews, links = [], [], []
    for i in range(1, 17):
        rule_id, risk_id, source = f"rule-{i}", f"CR-{i:03d}", f"source-{i}"
        rules.append({"rule_id": rule_id, "risk_type_id": risk_id, "handled_record_id": source,
                      "source_record_ids": [], "automatic_decision_allowed": False, "service_eligible": False})
        links.append(link(f"link-{i}", ["new"], source))
        reviews.append({"rule_id": rule_id, "risk_type_id": risk_id, "law_link_ids": [f"link-{i}"],
                        "law_candidate_ids": ["new"], "guidance_candidate_ids": [],
                        "legal_basis_verified": False, "service_eligible": False})
    return rules, reviews, links


def test_rule_coverage():
    rules, reviews, links = rule_fixture()
    output = audit_rules(rules, reviews, links, {"new"})
    assert len(output) == 16
    assert all(r["official_detail_status"] == "MATCH" for r in output)
    assert all(not r["legal_basis_verified"] for r in output)


@pytest.mark.parametrize("field", ["law_link_ids", "law_candidate_ids"])
def test_rule_coverage_rejected(field):
    rules, reviews, links = rule_fixture()
    reviews = deepcopy(reviews)
    reviews[0][field] = []
    with pytest.raises(ValueError):
        audit_rules(rules, reviews, links, {"new"})
