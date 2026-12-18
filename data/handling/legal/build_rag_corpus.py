import sys
import json
from collections import Counter, defaultdict
from uuid import uuid4

from data.handling.legal.common import (
    STAGING_DIR, VERSION, read_jsonl, write_jsonl,
    normalize, content_hash, validate_ids,
)

TEXT_FIELDS = (
    "article_text", "original_text", "addendum_text",
    "appendix_text", "raw_text",
)


def get_text(row):
    for field in TEXT_FIELDS:
        value = row.get(field)

        if isinstance(value, str) and value.strip():
            return value

        if isinstance(value, list):
            return json.dumps(value, ensure_ascii=False)

    return None


def main(run_id):
    output = STAGING_DIR / "runs" / run_id

    def load(name):
        return read_jsonl(output / f"{name}.jsonl")

    laws = load("law_records")
    nodes = load("law_article_nodes")
    supplements = load("law_supplemental_review")
    documents = load("document_records")

    hierarchy = {
        r["handled_record_id"]: r
        for r in load("law_hierarchy_links")
    }
    reviews = {
        r["handled_record_id"]: r
        for r in load("document_quality_review")
    }

    references = defaultdict(list)

    for row in load("law_reference_links"):
        references[row["source_handled_record_id"]].append(
            row["reference_id"]
        )

    records = laws + nodes + supplements + documents
    validate_ids(records, "handled_record_id")

    indexed = {r["handled_record_id"]: r for r in records}
    results = []

    for row in records:
        record_id = row["handled_record_id"]
        kind = row.get("record_type") or row.get("node_type")

        if not kind:
            if row.get("source_dataset_id") == "legal_conversion_articles":
                kind = "article"
            else:
                raise ValueError(f"Unknown record type: {record_id}")
        relation = hierarchy.get(record_id, {})
        review = reviews.get(record_id, {})
        article = indexed.get(row.get("article_id"), {})

        text = get_text(row)
        authority = row.get("authority_type") or (
            "LOCAL_ORDINANCE_UNVERIFIED"
            if row.get("law_type") == "ordinance"
            else "STATUTORY_SOURCE_UNVERIFIED"
        )
        if review:
            status = review["search_status"]
        elif row.get("duplicate_status") == "EXACT_DUPLICATE":
            status = "DUPLICATE_REFERENCE_ONLY"
        elif row.get("effective_status") == "FUTURE":
            status = "FUTURE_EXCLUDED"
        elif kind in {"metadata", "heading"}:
            status = "CONTEXT_ONLY"
        else:
            status = "REVIEW_REQUIRED"

        results.append({
            **row,
            "record_type": kind,
            "authority_type": authority,
            "parent_id": relation.get("parent_id", row.get("parent_id")),
            "ancestor_ids": relation.get("ancestor_ids", []),
            "original_text": text,
            "search_text": normalize(text) if text else None,
            "effective_from": row.get("effective_from", article.get("effective_from")),
            "effective_to": row.get("effective_to", article.get("effective_to")),
            "effective_to_status": row.get(
                "effective_to_status", "UNVERIFIED"
            ),
            "reference_candidate_ids": sorted(references[record_id]),
            "hierarchy_status": relation.get("hierarchy_status"),
            "search_status": status,
            "review_reasons": review.get("review_reasons", []),
            "corpus_content_hash": content_hash(text),
            "handling_version": VERSION,
            "legal_authority_verified": False,
            "service_eligible": False,
        })

    for row in results:
        parent = row["parent_id"]

        if parent and parent not in indexed:
            raise ValueError(f"Missing parent: {parent}")

        if row["service_eligible"]:
            raise ValueError("Unapproved record detected")

    results.sort(key=lambda r: r["handled_record_id"])

    path = output / "legal_rag_corpus.jsonl"
    temp = path.with_name(f".{uuid4().hex}.tmp")

    try:
        write_jsonl(temp, results)

        if read_jsonl(temp) != results:
            raise ValueError("Output verification failed")

        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)

    print("CORPUS RECORDS:", len(results))
    print("RECORD TYPES:", dict(Counter(
        r["record_type"] for r in results
    )))
    print("SEARCH STATUS:", dict(Counter(
        r["search_status"] for r in results
    )))
    print("PARENT REFERENCE CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBLE: 0")
    print("OUTPUT:", path)


if __name__ == "__main__":
    main(sys.argv[1])