import sys
import unicodedata
from collections import Counter

from data.handling.legal.common import (
    STAGING_DIR, VERSION, read_jsonl,
    write_jsonl, make_id, validate_ids,
)


def review_document(row, page):
    kind = row["record_type"]
    authority = row["authority_type"]
    reasons = set(row.get("page_quality_warnings") or [])
    text = row.get("search_text") or ""

    if row["quality_status"] != "PASS":
        reasons.add("SOURCE_QUALITY_WARNING")

    if page.get("ocr_required") is True:
        reasons.add("OCR_REQUIRED")

    if page.get("supplement_required") is True:
        reasons.add("SUPPLEMENT_REQUIRED")

    if page.get("supplement_rows"):
        if page.get("supplement_review_status") != "VERIFIED":
            reasons.add("SUPPLEMENT_UNVERIFIED")

    if row.get("header_footer_candidate"):
        reasons.add("HEADER_FOOTER_CANDIDATE")

    if kind == "blocks":
        if not text.strip():
            reasons.add("EMPTY_TEXT")

        if "\ufffd" in text:
            reasons.add("BROKEN_CHARACTER")

        if any(unicodedata.category(c) == "Co" for c in text):
            reasons.add("PRIVATE_USE_CHARACTER")

        if page.get("table_count", 0):
            reasons.add("TABLE_CONTEXT_REVIEW")

    if authority == "LAW_PDF_UNVERIFIED":
        reasons.add("LAW_EDITION_UNVERIFIED")

    if authority == "POLICY_ANNOUNCEMENT":
        reasons.add("POLICY_IMPLEMENTATION_UNVERIFIED")

    if authority == "CONTRACT_TEMPLATE":
        reasons.add("CONTRACT_EDITION_REVIEW")

    if kind == "tables":
        reasons.add("TABLE_STRUCTURE_REVIEW")

    if kind == "images":
        reasons.add("IMAGE_CONTENT_REVIEW")

    if kind in {"metadata", "pages"}:
        status = "CONTEXT_ONLY"
    elif reasons:
        status = "REVIEW_REQUIRED"
    else:
        status = "SEARCH_CANDIDATE"

    return {
        "review_id": make_id(row["handled_record_id"], "quality"),
        "handled_record_id": row["handled_record_id"],
        "document_root_id": row["document_root_id"],
        "document_type": row["document_type"],
        "authority_type": authority,
        "record_type": kind,
        "search_status": status,
        "review_reasons": sorted(reasons),
        "legal_authority_verified": False,
        "handling_version": VERSION,
        "service_eligible": False,
    }


def main(run_id):
    output = STAGING_DIR / "runs" / run_id
    records = read_jsonl(output / "document_records.jsonl")

    indexed = {r["handled_record_id"]: r for r in records}

    reviews = [
        review_document(
            row,
            row if row["record_type"] == "pages"
            else indexed.get(row["parent_id"], {}),
        )
        for row in records
    ]

    validate_ids(reviews, "review_id")

    path = output / "document_quality_review.jsonl"
    write_jsonl(path, reviews)

    if read_jsonl(path) != reviews:
        raise ValueError("Output verification failed")

    print("REVIEW RECORDS:", len(reviews))
    print("SEARCH STATUS:", dict(Counter(
        r["search_status"] for r in reviews
    )))
    print("REVIEW REASONS:", dict(Counter(
        reason for r in reviews for reason in r["review_reasons"]
    )))
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", path)


if __name__ == "__main__":
    main(sys.argv[1])