import os
import re

import pytest

from data.handling.legal.common import (
    INTERIM_DIR, STAGING_DIR, read_jsonl,
)
from data.handling.legal.handle_laws import GROUPS
from data.common.manifest import read_json
from data.handling.legal.handle_law_references import iter_text
from data.handling.legal.handle_documents import GROUPS as DOC_GROUPS


@pytest.fixture(scope="module")
def data():
    root = STAGING_DIR / "runs" / os.environ["LEGAL_RUN_ID"]
    return {
        path.stem: read_jsonl(path)
        for path in root.glob("*.jsonl")
    }


def test_corpus_ids(data):
    rows = data["legal_rag_corpus"]
    ids = [r["handled_record_id"] for r in rows]

    assert all(ids)
    assert len(ids) == len(set(ids))
    assert all(r["record_type"] for r in rows)


def test_record_coverage(data):
    groups = (
        "law_records", "law_article_nodes",
        "law_supplemental_review", "document_records",
    )

    assert len(data["legal_rag_corpus"]) == sum(
        len(data[group]) for group in groups
    )


@pytest.mark.parametrize("group", GROUPS)
def test_law_original_preserved(data, group):
    indexed = {
        r["record_id"]: r for r in data["law_records"]
    }

    folder = INTERIM_DIR
    snapshot = STAGING_DIR / "runs" / os.environ["LEGAL_RUN_ID"] / "law_input.json"

    if snapshot.exists():
        folder = (
            INTERIM_DIR / "rental_laws/runs"
            / read_json(snapshot)["preprocess_run_id"]
        )

    for source in read_jsonl(
        folder / f"rental_law_{group}_cleaned.jsonl"
    ):
        target = indexed[source["record_id"]]

        for key, value in source.items():
            assert target[key] == value


def test_article_nodes(data):
    articles = {
        r["handled_record_id"]: r for r in data["law_records"]
    }

    for node in data["law_article_nodes"]:
        article = articles[node["article_id"]]
        suffix = node["source_locator"][len(article["source_locator"]):]
        unit = article["article_structure"]

        for key, index in re.findall(
            r"\.(항|호|목)(?:\[(\d+)\])?", suffix
        ):
            unit = unit[key]
            if index:
                unit = unit[int(index)]

        field = {
            "paragraph": "항",
            "item": "호",
            "subitem": "목",
        }[node["node_type"]]

        assert node["original_text"] == unit.get(f"{field}내용")
        assert node["law_mst"] == article["law_mst"]


def test_parent_integrity(data):
    indexed = {
        r["handled_record_id"]: r
        for r in data["legal_rag_corpus"]
    }

    for row in indexed.values():
        seen = {row["handled_record_id"]}
        parent = row.get("parent_id")

        while parent:
            assert parent in indexed
            assert parent not in seen
            seen.add(parent)
            parent = indexed[parent].get("parent_id")


def test_reference_integrity(data):
    indexed = {
        r["handled_record_id"]: r
        for r in data["law_records"] + data["law_article_nodes"]
    }

    for ref in data["law_reference_links"]:
        source = indexed[ref["source_handled_record_id"]]
        texts = dict(iter_text(source.get(ref["text_field"])))
        text = texts[ref["text_path"]]

        assert text[
            ref["start_offset"]:ref["end_offset"]
        ] == ref["reference_text"]

        assert all(
            i in indexed for i in ref["candidate_record_ids"]
        )
        assert ref["reference_verified"] is False


def test_document_original_preserved(data):
    indexed = {
        r["record_id"]: r for r in data["document_records"]
    }

    for prefix, groups in DOC_GROUPS.items():
        for group in groups:
            for source in read_jsonl(
                INTERIM_DIR / f"{prefix}_{group}_cleaned.jsonl"
            ):
                target = indexed[source["record_id"]]

                for key in ("raw_text", "cells", "bbox",
                            "source_locator", "document_version"):
                    assert target.get(key) == source.get(key)


def test_future_exclusion(data):
    for row in data["legal_rag_corpus"]:
        if row.get("effective_status") == "FUTURE":
            assert row["search_status"] == "FUTURE_EXCLUDED"


def test_duplicate_exclusion(data):
    for row in data["legal_rag_corpus"]:
        if row.get("duplicate_status") == "EXACT_DUPLICATE":
            assert row["search_status"] == "DUPLICATE_REFERENCE_ONLY"


def test_search_candidates(data):
    for row in data["legal_rag_corpus"]:
        if row["search_status"] == "SEARCH_CANDIDATE":
            assert row["search_text"].strip()
            assert not row["review_reasons"]


def test_service_approval(data):
    assert all(
        r["service_eligible"] is False
        for r in data["legal_rag_corpus"]
    )