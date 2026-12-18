import re
import sys
from collections import Counter, defaultdict
from uuid import uuid4

from data.handling.legal.common import (
    STAGING_DIR, VERSION, read_jsonl,
    write_jsonl, make_id, validate_ids,
)

PATTERN = re.compile(
    r"(?:「(?P<law>[^」]+)」\s*(?:의\s*)?)?"
    r"제\s*(?P<number>\d+)\s*조"
    r"(?:\s*의\s*(?P<branch>\d+))?"
    r"(?:\s*제\s*(?P<paragraph>\d+)\s*항)?"
    r"(?:\s*제\s*(?P<item>\d+)\s*호)?"
    r"(?:\s*(?P<subitem>[가-힣])목)?"
)


def iter_text(value, path="$"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from iter_text(item, f"{path}[{i}]")


def build_references(records, nodes):
    by_edition = defaultdict(list)
    by_name = defaultdict(list)

    for row in records:
        if row["record_type"] != "article":
            continue

        code = row["article_code"]
        by_edition[row["law_id"], row["law_mst"], code].append(row)
        by_name[row["law_name"], code].append(row)

    results = []

    sources = [
        (row, "article_text")
        for row in records
        if row["record_type"] == "article"
    ] + [(row, "original_text") for row in nodes]

    for row, field in sources:
        for text_path, text in iter_text(row.get(field)):
            for match in PATTERN.finditer(text):
                law = match["law"]
                code = (
                    match["number"].zfill(4)
                    + (match["branch"] or "0").zfill(2)
                )

                if law:
                    candidates = by_name[law.strip(), code]
                    status = "EXPLICIT_TITLE_CANDIDATE"
                else:
                    candidates = by_edition[
                        row["law_id"], row["law_mst"], code
                    ]
                    status = "SCOPE_UNVERIFIED"

                if not candidates:
                    status = "TARGET_NOT_FOUND"
                elif len(candidates) > 1:
                    status = "AMBIGUOUS_TARGET"

                results.append({
                    "reference_id": make_id(
                        row["handled_record_id"], field,
                        text_path, match.start()
                    ),
                    "source_handled_record_id": row["handled_record_id"],
                    "source_locator": row["source_locator"],
                    "text_field": field,
                    "text_path": text_path,
                    "start_offset": match.start(),
                    "end_offset": match.end(),
                    "reference_text": match.group(),
                    "target_law_name": law,
                    "target_article_code": code,
                    "target_paragraph": match["paragraph"],
                    "target_item": match["item"],
                    "target_subitem": match["subitem"],
                    "candidate_record_ids": sorted(
                        r["handled_record_id"] for r in candidates
                    ),
                    "reference_status": status,
                    "reference_verified": False,
                    "handling_version": VERSION,
                    "service_eligible": False,
                })

    validate_ids(results, "reference_id")
    return sorted(results, key=lambda r: r["reference_id"])


def main(run_id):
    output = STAGING_DIR / "runs" / run_id

    records = read_jsonl(output / "law_records.jsonl")
    nodes = read_jsonl(output / "law_article_nodes.jsonl")
    results = build_references(records, nodes)

    path = output / "law_reference_links.jsonl"
    temp = path.with_name(f".{uuid4().hex}.tmp")

    try:
        write_jsonl(temp, results)

        if read_jsonl(temp) != results:
            raise ValueError("Output verification failed")

        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)

    print("REFERENCE RECORDS:", len(results))
    print("REFERENCE STATUS:", dict(Counter(
        r["reference_status"] for r in results
    )))
    print("DUPLICATE IDs: 0")
    print("OUTPUT VERIFICATION: PASS")
    print("REFERENCE APPROVAL: PENDING")
    print("OUTPUT:", path)


if __name__ == "__main__":
    main(sys.argv[1])