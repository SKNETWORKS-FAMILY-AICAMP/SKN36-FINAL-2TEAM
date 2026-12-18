import sys
from collections import Counter
from uuid import uuid4

from data.handling.legal.common import (
    INTERIM_DIR, STAGING_DIR, VERSION,
    read_jsonl, write_jsonl, make_id, validate_ids,
)

INPUTS = (
    "brokerage_laws_cleaned.jsonl",
    "legal_conversion_articles_cleaned.jsonl",
)


def edition_signature(row):
    return (
        row.get("law_name"),
        row.get("effective_from"),
        row.get("promulgated_at"),
        str(row["law_metadata"].get("공포번호")),
    )


def same_content(left, right):
    fields = (
        "article_title",
        "article_text",
        "article_structure",
        "article_effective_from",
    )
    return all(left.get(k) == right.get(k) for k in fields)


def compare(row, articles, masters):
    if row.get("law_type") == "ordinance":
        return "LOCAL_EDITION_SEPARATE", []

    candidates = []

    for article in articles:
        if (
            row["law_id"] != article["law_id"]
            or row["article_code"] != article["article_code"]
        ):
            continue

        master = masters[(article["law_id"], article["law_mst"])]

        if row.get("law_mst"):
            if row["law_mst"] != article["law_mst"]:
                continue

        if edition_signature(row) == edition_signature(master):
            candidates.append(article)

    if not candidates:
        return "EDITION_UNVERIFIED", []

    if len(candidates) != 1:
        return "AMBIGUOUS_MATCH", candidates

    target = candidates[0]

    if not same_content(row, target):
        return "CONTENT_DIFFERENCE_REVIEW", candidates

    if not row.get("law_mst"):
        return "EDITION_CANDIDATE", candidates

    return "EXACT_DUPLICATE", candidates


def main(run_id):
    output = STAGING_DIR / "runs" / run_id
    records = read_jsonl(output / "law_records.jsonl")

    masters = {
        (r["law_id"], r["law_mst"]): r
        for r in records if r["record_type"] == "metadata"
    }

    articles = [
        r for r in records if r["record_type"] == "article"
    ]

    results = []

    for filename in INPUTS:
        sources = read_jsonl(INTERIM_DIR / filename)
        validate_ids(sources)

        for row in sources:
            status, matches = compare(row, articles, masters)

            refs = sorted(r["handled_record_id"] for r in matches)

            results.append({
                **row,
                "handled_record_id": make_id(
                    row["source_dataset_id"], row["record_id"]
                ),
                "input_record_id": row["record_id"],
                "lineage_id": make_id(
                    row["source_dataset_id"], row["record_id"]
                ),
                "duplicate_status": status,
                "candidate_record_ids": refs,
                "canonical_record_id": (
                    refs[0] if status == "EXACT_DUPLICATE" else None
                ),
                "handling_version": VERSION,
                "handling_quality_status": "WARNING",
                "service_eligible": False,
            })

    validate_ids(records + results, "handled_record_id")

    path = output / "law_supplemental_review.jsonl"
    temp = path.with_name(f".{uuid4().hex}.tmp")

    try:
        write_jsonl(temp, results)

        if read_jsonl(temp) != results:
            raise ValueError("Output verification failed")

        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)

    print("INPUT RECORDS:", len(results))
    print("MATCH STATUS:", dict(Counter(
        r["duplicate_status"] for r in results
    )))
    print("DUPLICATE ID CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", path)


if __name__ == "__main__":
    main(sys.argv[1])