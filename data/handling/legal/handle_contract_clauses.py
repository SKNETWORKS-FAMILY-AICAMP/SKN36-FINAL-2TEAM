import re
import sys
from collections import Counter

from data.common.manifest import new_run_id
from data.handling.legal.common import (
    STAGING_DIR, VERSION, read_jsonl,
    write_jsonl, make_id, validate_ids,
)

CONTRACT_STAGING = STAGING_DIR.parent / "contract_risk"

ARTICLE = re.compile(
    r"(?m)^[ \t]*제[ \t]*(\d+)[ \t]*조"
    r"[ \t]*\(([^)\n]+)\)"
)

SPECIAL = re.compile(r"(?m)^[ \t]*\[[ \t]*특약사항[ \t]*\]")


def extract_clauses(master, blocks):
    boundaries = []
    special = None

    for i, block in enumerate(blocks):
        text = block["raw_text"]

        if match := SPECIAL.search(text):
            special = (i, match.start())
            break

        for match in ARTICLE.finditer(text):
            boundaries.append((
                i, match.start(),
                int(match[1]), match[2],
            ))

    if [b[2] for b in boundaries] != list(range(1, 14)):
        raise ValueError("Unexpected contract article sequence")

    if special is None:
        raise ValueError("Special terms boundary missing")

    results = []

    for n, (start, offset, number, title) in enumerate(boundaries):
        end, end_offset = (
            boundaries[n + 1][:2]
            if n + 1 < len(boundaries)
            else special
        )

        fragments = []

        for i in range(start, end + 1):
            block = blocks[i]
            text = block["raw_text"]

            left = offset if i == start else 0
            right = end_offset if i == end else len(text)

            if left >= right:
                continue

            fragments.append({
                "input_record_id": block["record_id"],
                "legal_record_id": block["handled_record_id"],
                "page_number": block["page_number"],
                "block_order": block["block_order"],
                "bbox": block["bbox"],
                "source_locator": block["source_locator"],
                "start_offset": left,
                "end_offset": right,
                "raw_text": text[left:right],
            })

        ids = sorted({f["input_record_id"] for f in fragments})

        results.append({
            "handled_record_id": make_id(
                "contract_clause",
                master["document_version"], number
            ),
            "document_id": master["document_id"],
            "document_version": master["document_version"],
            "edition_label_date": master["edition_label_date"],
            "article_number": number,
            "article_title": title,
            "original_text": "\n".join(
                f["raw_text"] for f in fragments
            ),
            "source_fragments": fragments,
            "source_dataset_id": master["source_dataset_id"],
            "source_url": master["source_url"],
            "source_version": master["source_version"],
            "metadata_input_record_id": master["record_id"],
            "input_record_ids": ids,
            "lineage_id": make_id(master["record_id"], *ids),
            "authority_type": "CONTRACT_TEMPLATE",
            "layout_review_status": "UNVERIFIED",
            "handling_version": VERSION,
            "handling_quality_status": "WARNING",
            "service_eligible": False,
        })

    return results


def main(legal_run_id, run_id=None):
    records = read_jsonl(
        STAGING_DIR / "runs" / legal_run_id
        / "document_records.jsonl"
    )

    templates = [
        r for r in records
        if r["authority_type"] == "CONTRACT_TEMPLATE"
    ]

    masters = [
        r for r in templates
        if r["record_type"] == "metadata"
    ]

    results = []

    for master in sorted(
        masters, key=lambda r: r["edition_label_date"]
    ):
        blocks = sorted(
            (
                r for r in templates
                if r["record_type"] == "blocks"
                and r["document_root_id"] == master["handled_record_id"]
            ),
            key=lambda r: (r["page_number"], r["block_order"]),
        )

        results.extend(extract_clauses(master, blocks))

    validate_ids(results, "handled_record_id")

    run_id = run_id or new_run_id()
    output = CONTRACT_STAGING / "runs" / run_id
    output.mkdir(parents=True, exist_ok=False)

    path = output / "contract_clause_master.jsonl"
    write_jsonl(path, results)

    if read_jsonl(path) != results:
        raise ValueError("Output verification failed")

    print("CONTRACT EDITIONS:", len(masters))
    print("CONTRACT CLAUSES:", len(results))
    print("CLAUSES BY EDITION:", dict(Counter(
        r["edition_label_date"] for r in results
    )))
    print("DUPLICATE ID CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("SERVICE ELIGIBILITY: PENDING")
    print("RUN ID:", run_id)
    print("OUTPUT:", path)
    return run_id 


if __name__ == "__main__":
    main(sys.argv[1])