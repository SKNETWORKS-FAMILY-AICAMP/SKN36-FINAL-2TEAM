import sys
from collections import Counter
from datetime import date

from data.common.manifest import (
    new_run_id, read_json, file_entry, write_json_atomic,
)
from data.common.promotion import DATA, token, verify
from data.handling.legal.common import (
    INTERIM_DIR, STAGING_DIR, VERSION,
    read_jsonl, write_jsonl, make_id,
    content_hash, validate_ids,
)

GROUPS = ("metadata", "articles", "addenda", "appendices", "amendments")
LEVELS = {"항": "paragraph", "호": "item", "목": "subitem"}


def edition_key(row):
    return row["law_id"], row["law_mst"], row["effective_from"]


def effective_state(row, reference_date):
    dates = [
        date.fromisoformat(row[key])
        for key in ("effective_from", "article_effective_from")
        if row.get(key)
    ]

    if any(value > reference_date for value in dates):
        return "FUTURE"

    if not dates:
        return "UNVERIFIED"

    return "EFFECTIVE_DATE_REACHED_UNVERIFIED"


def article_nodes(article, structure, parent_id, locator):
    """항·호·목 구조를 재귀적으로 추출합니다."""

    for key, level in LEVELS.items():
        children = structure.get(key)

        if children is None or children == "":
            continue

        units = children if isinstance(children, list) else [children]

        for i, unit in enumerate(units):
            if not isinstance(unit, dict):
                raise ValueError(f"Unexpected structure: {locator}/{key}")

            suffix = f"[{i}]" if isinstance(children, list) else ""
            path = f"{locator}.{key}{suffix}"
            node_id = make_id(article["handled_record_id"], path)

            yield {
                "handled_record_id": node_id,
                "parent_id": parent_id,
                "article_id": article["handled_record_id"],
                "input_record_id": article["record_id"],
                "law_id": article["law_id"],
                "law_mst": article["law_mst"],
                "law_edition_id": article["law_edition_id"],
                "effective_from": article["effective_from"],
                "law_name": article["law_name"],
                "article_code": article["article_code"],
                "node_type": level,
                "node_number": unit.get(f"{key}번호"),
                "original_text": unit.get(f"{key}내용"),
                "source_url": article["source_url"],
                "source_locator": path,
                "effective_status": article["effective_status"],
                "lineage_id": make_id(article["record_id"], path),
                "handling_version": VERSION,
                "handling_quality_status": "WARNING",
                "service_eligible": False,
            }

            yield from article_nodes(article, unit, node_id, path)


def main(reference_date, run_id=None, preprocess_run=None):
    input_dir = INTERIM_DIR
    source_manifest = None

    if preprocess_run:
        token(preprocess_run)

        input_dir = (
            INTERIM_DIR / "rental_laws/runs" / preprocess_run
        )

        manifest_path = input_dir / "manifest.json"
        manifest = read_json(manifest_path)

        if (
            manifest["dataset_id"] != "rental_laws"
            or manifest["run_id"] != preprocess_run
            or manifest["status"] != "success"
            or manifest["reference_date"] != reference_date.isoformat()
        ):
            raise ValueError("Invalid preprocessing manifest")

        entries = [
            file_entry(
                input_dir / f"rental_law_{g}_cleaned.jsonl", DATA
            )
            for g in GROUPS
        ]

        if sorted(entries, key=lambda x: x["path"]) != sorted(
            manifest["files"], key=lambda x: x["path"]
        ):
            raise ValueError("Preprocessing integrity mismatch")

        verify(DATA, entries)

        source_manifest = {
            "preprocess_run_id": preprocess_run,
            "manifest": file_entry(manifest_path, DATA),
            "files": entries,
        }

    records = [
        row for group in GROUPS
        for row in read_jsonl(
            input_dir / f"rental_law_{group}_cleaned.jsonl"
        )
    ]

    validate_ids(records)

    metadata = {
        edition_key(row): row
        for row in records
        if row["record_type"] == "metadata"
    }

    if len(metadata) != sum(r["record_type"] == "metadata" for r in records):
        raise ValueError("Duplicate law edition")

    nodes = []

    for row in records:
        master = metadata[edition_key(row)]
        record_id = row["record_id"]

        row.update({
            "handled_record_id": make_id("legal_rag", record_id),
            "input_record_id": record_id,
            "law_edition_id": make_id(*edition_key(row)),
            "metadata_input_record_id": master["record_id"],
            "lineage_id": make_id(record_id, master["record_id"]),
            "content_hash": content_hash(row),
            "reference_date": reference_date.isoformat(),
            "effective_status": effective_state(row, reference_date),
            "handling_version": VERSION,
            "handling_quality_status": "WARNING",
            "service_eligible": False,
        })

        if row["record_type"] == "article":
            nodes.extend(article_nodes(
                row, row["article_structure"],
                row["handled_record_id"],
                row["source_locator"],
            ))

    validate_ids(records + nodes, "handled_record_id")

    run_id = run_id or new_run_id()
    output = STAGING_DIR / "runs" / run_id
    output.mkdir(parents=True, exist_ok=False)

    if source_manifest:
        verify(DATA, source_manifest["files"])
        verify(DATA, [source_manifest["manifest"]])
        write_json_atomic(output / "law_input.json", source_manifest)

    write_jsonl(output / "law_records.jsonl", records)
    write_jsonl(output / "law_article_nodes.jsonl", nodes)

    print("LAW EDITIONS:", len(metadata))
    print("LAW RECORDS:", len(records))
    print("RECORD TYPES:", dict(Counter(
        r["record_type"] for r in records
    )))
    print("ARTICLE NODES:", dict(Counter(
        r["node_type"] for r in nodes
    )))
    print("TOTAL NODES:", len(nodes))
    print("EFFECTIVE STATUS:", dict(Counter(
        r["effective_status"] for r in records
    )))
    print("DUPLICATE IDs: 0")
    print("SERVICE ELIGIBILITY: PENDING")
    print("RUN ID:", run_id)
    print("OUTPUT:", output)


if __name__ == "__main__":
    main(date.fromisoformat(sys.argv[1]))