import os
from collections import Counter

import pytest

from data.handling.legal.common import STAGING_DIR, read_jsonl
from data.handling.legal.handle_contract_clauses import CONTRACT_STAGING


@pytest.fixture(scope="module")
def data():
    root = CONTRACT_STAGING / "runs" / os.environ["CONTRACT_RUN_ID"]
    return {
        p.stem: read_jsonl(p)
        for p in root.glob("*.jsonl")
    }


@pytest.fixture(scope="module")
def legal():
    root = STAGING_DIR / "runs" / os.environ["LEGAL_RUN_ID"]
    return {
        r["handled_record_id"]: r
        for name in ("document_records", "law_records")
        for r in read_jsonl(root / f"{name}.jsonl")
    }


@pytest.fixture(scope="module")
def indexed(data):
    return {
        r["handled_record_id"]: r
        for rows in data.values()
        for r in rows
        if "handled_record_id" in r
    }


def test_unique_ids(data):
    for rows in data.values():
        for key in ("handled_record_id", "relation_id",
                    "link_id", "review_id"):
            ids = [r[key] for r in rows if key in r]
            assert all(ids)
            assert len(ids) == len(set(ids))


def test_clause_coverage(data):
    rows = data["contract_clause_master"]
    editions = {r["document_version"] for r in rows}

    assert len(editions) == 3
    assert len(rows) == 39

    for version in editions:
        assert sorted(
            r["article_number"] for r in rows
            if r["document_version"] == version
        ) == list(range(1, 14))


def test_clause_original_preserved(data, legal):
    for row in data["contract_clause_master"]:
        fragments = row["source_fragments"]

        for fragment in fragments:
            source = legal[fragment["legal_record_id"]]

            assert source["document_version"] == row["document_version"]
            assert source["raw_text"][
                fragment["start_offset"]:fragment["end_offset"]
            ] == fragment["raw_text"]

        assert row["original_text"] == "\n".join(
            f["raw_text"] for f in fragments
        )


def test_special_terms(data, legal):
    rows = data["contract_special_terms"]

    assert Counter(r["term_type"] for r in rows) == {
        "PRESET_TERM": 17,
        "ANNOTATION": 3,
        "CUSTOM_TERM_PLACEHOLDER": 3,
    }

    for row in rows:
        for fragment in row["source_fragments"]:
            source = legal[fragment["legal_record_id"]]
            assert source["raw_text"] == fragment["raw_text"]
            assert source["document_version"] == row["document_version"]

        assert "본 계약을 증명하기 위하여" not in row["original_text"]


def test_field_candidates(data, legal):
    rows = data["contract_field_master"]

    assert Counter(r["field_kind"] for r in rows) == {
        "LAYOUT_FIELD_CANDIDATE": 122,
        "SEMANTIC_FIELD_CANDIDATE": 95,
    }

    for row in rows:
        if row["field_kind"] == "LAYOUT_FIELD_CANDIDATE":
            page = legal[row["legal_record_id"]]
            assert row["candidate"] == page[
                "form_candidates"
            ][row["candidate_index"]]

        else:
            for fragment in row["source_fragments"]:
                source = legal[fragment["legal_record_id"]]
                assert source.get("cells") == fragment["cells"]
                assert source.get("raw_text") == fragment["raw_text"]
                assert source["document_version"] == row["document_version"]


def test_relation_integrity(data, indexed):
    for row in data["contract_clause_relations"]:
        source = indexed[row["source_record_id"]]
        target = indexed[row["target_record_id"]]

        assert target.get("document_version") in (
            None, source["document_version"]
        )
        assert row["relation_verified"] is False


def test_risk_rule_coverage(data, indexed):
    risks = data["contract_risk_types"]
    rules = data["contract_risk_rules"]

    assert len(risks) == len(rules) == 16
    assert {r["risk_type_id"] for r in risks} == {
        r["risk_type_id"] for r in rules
    }

    for row in rules:
        assert row["required_inputs"]
        assert row["exception_context"]
        assert row["required_evidence"]
        assert set(row["source_record_ids"]) <= indexed.keys()
        assert row["automatic_decision_allowed"] is False


def test_checklist_original_preserved(data, legal):
    rows = data["contract_checklist"]

    assert len(rows) == 25

    for row in rows:
        source = legal[row["legal_record_id"]]

        assert row["original_item"] == source[
            "supplement_rows"
        ][row["supplement_row_index"]]

        assert row["source_review_status"] == "UNVERIFIED"


def test_law_link_integrity(data, legal, indexed):
    for row in data["contract_law_links"]:
        assert row["source_record_id"] in indexed

        for target_id in row["candidate_record_ids"]:
            target = legal[target_id]

            assert target["record_type"] == "article"
            assert target["effective_status"] == (
                "EFFECTIVE_DATE_REACHED_UNVERIFIED"
            )

        assert row["legal_basis_verified"] is False


def test_rule_evidence_integrity(data, legal, indexed):
    rules = data["contract_risk_rules"]
    reviews = data["contract_rule_evidence_review"]

    assert {r["rule_id"] for r in rules} == {
        r["rule_id"] for r in reviews
    }

    link_ids = {
        r["link_id"] for r in data["contract_law_links"]
    }

    for row in reviews:
        assert set(row["contract_source_candidate_ids"]) <= indexed.keys()
        assert set(row["guidance_candidate_ids"]) <= indexed.keys()
        assert set(row["law_candidate_ids"]) <= legal.keys()
        assert set(row["law_link_ids"]) <= link_ids


def test_service_approval(data):
    assert all(
        r["service_eligible"] is False
        for rows in data.values()
        for r in rows
    )