import sys
from collections import Counter
from uuid import uuid4

from data.handling.legal.common import (
    INTERIM_DIR, STAGING_DIR, VERSION,
    read_jsonl, write_jsonl, make_id,
    content_hash, normalize, validate_ids,
)

GROUPS = {
    "rental_document": ("metadata", "pages", "blocks", "tables"),
    "rental_guideline": ("metadata", "pages", "blocks", "tables", "images"),
    "standard_contract": ("metadata", "pages", "blocks", "tables"),
}

AUTHORITY = {
    "law": "LAW_PDF_UNVERIFIED",
    "official_guide": "OFFICIAL_GUIDANCE",
    "official_leaflet": "OFFICIAL_GUIDANCE",
    "official_checklist": "OFFICIAL_GUIDANCE",
    "press_release": "PRESS_RELEASE",
    "policy_announcement": "POLICY_ANNOUNCEMENT",
    "standard_contract": "CONTRACT_TEMPLATE",
}


def document_key(row):
    return row["document_id"], row["document_version"]


def page_key(row):
    return (*document_key(row), row["page_number"])


def handled_id(row):
    return make_id("legal_document", row["record_id"])


def index_records(records, key):
    indexed = {key(row): row for row in records}

    if len(indexed) != len(records):
        raise ValueError("Duplicate document or page key")

    return indexed


def handle_group(prefix, groups):
    data = {
        group: read_jsonl(
            INTERIM_DIR / f"{prefix}_{group}_cleaned.jsonl"
        )
        for group in groups
    }

    masters = index_records(data["metadata"], document_key)
    pages = index_records(data["pages"], page_key)
    results = []

    for group, rows in data.items():
        validate_ids(rows)

        for row in rows:
            master = masters[document_key(row)]
            page = None

            if group not in {"metadata", "pages"}:
                page = pages[page_key(row)]

            parent = (
                None if group == "metadata"
                else handled_id(page or master)
            )

            page_warnings = (
                page.get("quality_warnings", []) if page
                else row.get("quality_warnings", [])
            )

            source_ids = sorted({
                row["record_id"],
                master["record_id"],
                *([page["record_id"]] if page else []),
            })

            text = row.get("text")

            results.append({
                **row,
                "handled_record_id": handled_id(row),
                "input_record_id": row["record_id"],
                "document_root_id": handled_id(master),
                "parent_id": parent,
                "record_type": group,
                "document_name": master["document_name"],
                "document_type": master["document_type"],
                "authority_type": AUTHORITY.get(
                    master["document_type"], "UNVERIFIED"
                ),
                "source_url": master["source_url"],
                "published_at": master.get("published_at"),
                "effective_from": master.get("effective_from"),
                "effective_to": master.get("effective_to"),
                "effective_to_status": "UNVERIFIED",
                "policy_implementation_status": master.get(
                    "policy_implementation_status"
                ),
                "search_text": normalize(text) if isinstance(text, str) else None,
                "page_quality_warnings": page_warnings or [],
                "input_record_ids": source_ids,
                "lineage_id": make_id(*source_ids),
                "content_hash": content_hash(row),
                "handling_version": VERSION,
                "handling_quality_status": "WARNING",
                "service_eligible": False,
            })

    return results


def main(run_id):
    output = STAGING_DIR / "runs" / run_id

    if not output.is_dir():
        raise FileNotFoundError(output)

    records = [
        row
        for prefix, groups in GROUPS.items()
        for row in handle_group(prefix, groups)
    ]

    validate_ids(records, "handled_record_id")

    ids = {row["handled_record_id"] for row in records}

    for row in records:
        if row["parent_id"] and row["parent_id"] not in ids:
            raise ValueError("Missing parent")

        if row["document_root_id"] not in ids:
            raise ValueError("Missing document root")

    records.sort(key=lambda r: r["handled_record_id"])

    path = output / "document_records.jsonl"
    temp = path.with_name(f".{uuid4().hex}.tmp")

    try:
        write_jsonl(temp, records)

        if read_jsonl(temp) != records:
            raise ValueError("Output verification failed")

        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)

    print("DOCUMENT RECORDS:", len(records))
    print("RECORD TYPES:", dict(Counter(
        r["record_type"] for r in records
    )))
    print("AUTHORITY TYPES:", dict(Counter(
        r["authority_type"] for r in records
    )))
    print("PARENT REFERENCE CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", path)


if __name__ == "__main__":
    main(sys.argv[1])