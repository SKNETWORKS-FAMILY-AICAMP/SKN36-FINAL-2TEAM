import re
import sys
from collections import Counter
from uuid import uuid4

from data.handling.legal.common import (
    STAGING_DIR, VERSION, read_jsonl,
    write_jsonl, make_id, validate_ids,
)

LEVELS = {"편": 1, "장": 2, "절": 3, "관": 4}
HEADING = re.compile(r"^\s*제\s*\d+\s*(편|장|절|관)(?:의\s*\d+)?")


def get_level(row):
    for field in ("article_text", "article_title"):
        text = row.get(field)

        if isinstance(text, str) and (match := HEADING.match(text)):
            return LEVELS[match.group(1)]

    return None


def build_links(records):
    groups = {}

    for row in records:
        groups.setdefault(row["law_edition_id"], []).append(row)

    links = []

    def add(row, parent, ancestors, status):
        links.append({
            "relation_id": make_id(row["handled_record_id"], "hierarchy"),
            "handled_record_id": row["handled_record_id"],
            "law_edition_id": row["law_edition_id"],
            "parent_id": parent,
            "ancestor_ids": ancestors,
            "record_type": row["record_type"],
            "hierarchy_status": status,
            "handling_version": VERSION,
        })

    for _, rows in sorted(groups.items()):
        masters = [r for r in rows if r["record_type"] == "metadata"]

        if len(masters) != 1:
            raise ValueError("Invalid edition master")

        root = masters[0]["handled_record_id"]
        add(masters[0], None, [], "ROOT")

        articles = sorted(
            (r for r in rows if r["record_type"] in {"article", "heading"}),
            key=lambda r: r["article_order"],
        )

        orders = [r["article_order"] for r in articles]

        if len(orders) != len(set(orders)):
            raise ValueError("Duplicate article order")

        stack = []
        review_required = False

        for row in articles:
            if row["record_type"] == "heading":
                level = get_level(row)

                if level is None:
                    stack.clear()
                    review_required = True
                    add(row, root, [root], "HEADING_UNVERIFIED")
                    continue

                while stack and stack[-1][0] >= level:
                    stack.pop()

            ancestors = [root] + [node_id for _, node_id in stack]

            add(
                row, ancestors[-1], ancestors,
                "REVIEW_REQUIRED" if review_required else "STRUCTURE_LINKED",
            )

            if row["record_type"] == "heading":
                stack.append((level, row["handled_record_id"]))

        # 부칙·별표·개정문은 동일 판본에 연결
        for row in rows:
            if row["record_type"] not in {"metadata", "article", "heading"}:
                add(row, root, [root], "EDITION_LINKED")

    validate_ids(links, "relation_id")

    ids = {r["handled_record_id"] for r in records}

    if len(links) != len(records):
        raise ValueError("Hierarchy record count mismatch")

    for row in links:
        if not set(row["ancestor_ids"]) <= ids:
            raise ValueError("Invalid ancestor reference")

    return sorted(links, key=lambda r: r["relation_id"])


def main(run_id):
    output = STAGING_DIR / "runs" / run_id
    records = read_jsonl(output / "law_records.jsonl")
    links = build_links(records)

    path = output / "law_hierarchy_links.jsonl"
    temp = path.with_name(f".{uuid4().hex}.tmp")

    try:
        write_jsonl(temp, links)

        if read_jsonl(temp) != links:
            raise ValueError("Output verification failed")

        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)

    print("HIERARCHY RECORDS:", len(links))
    print("HIERARCHY STATUS:", dict(Counter(
        r["hierarchy_status"] for r in links
    )))
    print("PARENT REFERENCE CHECK: PASS")
    print("OUTPUT VERIFICATION: PASS")
    print("OUTPUT:", path)


if __name__ == "__main__":
    main(sys.argv[1])