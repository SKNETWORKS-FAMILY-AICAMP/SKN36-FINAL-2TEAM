"""Compare handled legal data against fresh effective-date JSON and audit reference candidates."""
import argparse
import hashlib
import json
import unicodedata
from collections import Counter, defaultdict
from datetime import date

import requests

from data.collection.collect_rental_laws import API_OC, TARGETS, collect_law, as_list
from data.common.manifest import new_run_id, now_kst, read_json, file_entry, write_manifest
from data.common.promotion import DATA, staging, token, verify
from data.common.validation import read_records
from data.common.redaction import redact_text
from data.handling.legal.handle_law_references import iter_text
from data.handling.legal.common import write_jsonl, validate_ids

VERSION = "1.0.0"
LEVELS = {"항": "paragraph", "호": "item", "목": "subitem"}
GROUPS = {
    "addendum": ("부칙", "부칙단위", "부칙키", "addendum_key", "addendum_structure"),
    "appendix": ("별표", "별표단위", "별표키", "appendix_key", "appendix_structure"),
}


def article_code(row):
    return str(row["조문번호"]).zfill(4) + str(row.get("조문가지번호") or 0).zfill(2)


def unique_index(rows, key):
    result = {}
    for row in rows:
        k = key(row)
        if k in result:
            raise ValueError("Duplicate comparison key")
        result[k] = row
    return result


def official_nodes(structure, prefix=""):
    for key, level in LEVELS.items():
        children = structure.get(key)
        if children in (None, ""):
            continue
        for i, unit in enumerate(as_list(children)):
            if not isinstance(unit, dict):
                raise ValueError("Invalid official node")
            suffix = f"{prefix}.{key}" + (f"[{i}]" if isinstance(children, list) else "")
            yield suffix, (level, unit.get(f"{key}번호"), unit.get(f"{key}내용"), prefix)
            yield from official_nodes(unit, suffix)


def result(kind, key, local, official, matched, **extra):
    status = ("OFFICIAL_ONLY" if local is None else "LOCAL_ONLY" if official is None
              else "MATCH" if matched else "MISMATCH")
    return {"kind": kind, "key": key, "status": status,
            "local_record_id": local.get("handled_record_id") if local else None,
            "service_eligible": False, **extra}


def compare_edition(master, rows, nodes, official):
    meta = official["법령"]["기본정보"]
    request = official["source_request"]
    checks = [int(meta["법령ID"]) == int(master["law_id"]),
              int(request["MST"]) == int(master["law_mst"]),
              meta["법령명_한글"] == master["law_name"],
              str(meta["시행일자"]) == master["effective_from"].replace("-", ""),
              str(meta["공포일자"]) == master["promulgated_at"].replace("-", ""),
              int(meta["공포번호"]) == int(master["promulgation_number"])]
    if not all(checks):
        raise ValueError("Official edition metadata mismatch")
    law = official["법령"]
    local_articles = unique_index((r for r in rows if r["record_type"] == "article"),
                                  lambda r: r["article_code"])
    remote_articles = unique_index((r for r in as_list(law["조문"]["조문단위"])
                                    if r["조문여부"] == "조문"), article_code)
    node_groups = defaultdict(list)
    for node in nodes:
        node_groups[node["article_id"]].append(node)
    out = []
    for code in sorted(local_articles.keys() | remote_articles.keys()):
        local, remote = local_articles.get(code), remote_articles.get(code)
        out.append(result("article_structure", code, local, remote,
                          bool(local and remote and local["article_structure"] == remote
                               and local["article_text"] == remote.get("조문내용")
                               and local["article_title"] == remote.get("조문제목")),
                          article_date_status=("MATCH" if local and remote and local.get("article_effective_from") and
                              local["article_effective_from"].replace("-", "") ==
                              str(remote.get("조문시행일자") or "") else "REVIEW_REQUIRED")))
        # Compare each extracted node independently, using its relative structural path.
        expected = dict(official_nodes(remote)) if remote else {}
        actual = {}
        if local:
            prefix = local["source_locator"]
            for node in node_groups.pop(local["handled_record_id"], []):
                locator = node["source_locator"]
                if not locator.startswith(prefix + "."):
                    raise ValueError("Node locator mismatch")
                suffix = locator[len(prefix):]
                if suffix in actual:
                    raise ValueError("Duplicate local node locator")
                actual[suffix] = node
        for suffix in sorted(actual.keys() | expected.keys()):
            node, target = actual.get(suffix), expected.get(suffix)
            matched = False
            if node is not None and target is not None:
                level, number, body, parent = target
                parent_row = actual.get(parent) if parent else local
                matched = (parent_row is not None and
                           node["parent_id"] == parent_row["handled_record_id"] and
                           node["law_edition_id"] == master["law_edition_id"] and
                           node["effective_from"] == master["effective_from"] and
                           node["article_code"] == code and
                           (node["node_type"], node.get("node_number"), node.get("original_text")) ==
                           (level, number, body))
            out.append(result("node", code + suffix, node, target, matched))
    if node_groups:
        raise ValueError("Orphan article nodes")
    for kind, (section, unit, remote_key, local_key, structure) in GROUPS.items():
        left = [r for r in rows if r["record_type"] == kind]
        right = as_list((law.get(section) or {}).get(unit))
        # Keyless units are matched by position only; this is not a legal identity claim.
        a = unique_index(enumerate(left), lambda x: ("key", str(x[1][local_key])) if x[1].get(local_key) else ("position", str(x[0])))
        b = unique_index(enumerate(right), lambda x: ("key", str(x[1][remote_key])) if x[1].get(remote_key) else ("position", str(x[0])))
        for key in sorted(a.keys() | b.keys()):
            local = a[key][1] if key in a else None
            remote = b[key][1] if key in b else None
            out.append(result(kind, ":".join(key), local, remote,
                              bool(local and remote and local[structure] == remote
                                   and (local.get("addendum_text") == remote.get("부칙내용") if kind == "addendum" else
                                        all(local.get(k) == remote.get(v) for k, v in (("appendix_text", "별표내용"), ("appendix_type", "별표구분"), ("appendix_number", "별표번호"), ("appendix_title", "별표제목"))))),
                              identity_basis=key[0]))
    return [{"law_edition_id": master["law_edition_id"], **r} for r in out]


def normalized_number(value):
    text = unicodedata.normalize("NFKC", str(value or "")).strip()
    return text.rstrip(".、)").lstrip("(").strip()


def reference_audit(refs, records, nodes, matched_ids):
    indexed = unique_index(records + nodes, lambda r: r["handled_record_id"])
    children = defaultdict(list)
    by_edition, by_name = defaultdict(list), defaultdict(list)
    for row in records:
        if row["record_type"] == "article":
            by_edition[row["law_edition_id"], row["article_code"]].append(row["handled_record_id"])
            by_name[row["law_name"], row["article_code"]].append(row["handled_record_id"])
    for node in nodes:
        children[node["parent_id"]].append(node)

    def descendants(article):
        pending = list(children[article["handled_record_id"]])
        seen = set()
        while pending:
            node = pending.pop()
            nid = node["handled_record_id"]
            if nid in seen:
                raise ValueError("Cyclic node hierarchy")
            seen.add(nid)
            yield node
            pending.extend(children[nid])

    def resolve(article, ref):
        requested = {k: str(ref[f"target_{k}"]) for k in ("paragraph", "item", "subitem") if ref.get(f"target_{k}")}
        if not requested:
            return [article["handled_record_id"]]
        deepest = next(k for k in ("subitem", "item", "paragraph") if k in requested)
        targets = []
        for node in descendants(article):
            if node["node_type"] != deepest:
                continue
            chain = {}
            current = node
            seen = set()
            while current["handled_record_id"] != article["handled_record_id"]:
                nid = current["handled_record_id"]
                if nid in seen or "node_type" not in current:
                    raise ValueError("Invalid node ancestry")
                seen.add(nid)
                chain[current["node_type"]] = normalized_number(current.get("node_number"))
                current = indexed[current["parent_id"]]
            if all(chain.get(k) == v for k, v in requested.items()):
                targets.append(node["handled_record_id"])
        return targets

    for ref in refs:
        source = indexed.get(ref["source_handled_record_id"])
        text = dict(iter_text(source.get(ref["text_field"]))).get(ref["text_path"]) if source else None
        start, end = ref["start_offset"], ref["end_offset"]
        offsets_ok = isinstance(text, str) and 0 <= start < end <= len(text) and text[start:end] == ref["reference_text"]
        ids = ref["candidate_record_ids"]
        targets = []
        name = ref.get("target_law_name")
        code = ref["target_article_code"]
        expected = (by_name[name.strip(), code] if name else
                    by_edition[source["law_edition_id"], code] if source else [])
        valid = offsets_ok and sorted(ids) == sorted(expected)
        for target_id in ids:
            article = indexed.get(target_id)
            if not article or article.get("record_type") != "article" or article["article_code"] != ref["target_article_code"]:
                valid = False
                continue
            name = ref.get("target_law_name")
            if (name and article["law_name"] != name.strip()) or (not name and source and article["law_edition_id"] != source["law_edition_id"]):
                valid = False
                continue
            targets.extend(resolve(article, ref))
        if not valid:
            status = "INTEGRITY_ERROR"
        elif not ids:
            status = "TARGET_NOT_FOUND"
        elif len(ids) > 1 or len(targets) > 1:
            status = "AMBIGUOUS_TARGET"
        elif not targets:
            status = "SUBUNIT_UNRESOLVED"
        elif ref["source_handled_record_id"] not in matched_ids or targets[0] not in matched_ids or any(i not in matched_ids for i in ids):
            status = "OFFICIAL_DETAIL_UNVERIFIED"
        elif not ref.get("target_law_name"):
            status = "SCOPE_UNVERIFIED"
        else:
            status = "EXPLICIT_TARGET_CANDIDATE"
        yield {"reference_id": ref["reference_id"], "status": status,
               "source_handled_record_id": ref["source_handled_record_id"],
               "candidate_record_ids": ids, "candidate_detail_ids": sorted(set(targets)),
               "offset_integrity": offsets_ok, "reference_verified": False,
               "service_eligible": False}


def main(source_run):
    token(source_run)
    if not API_OC:
        raise ValueError("LAW_API_OC required")
    folder = DATA / "validation/legal_rag"
    manifest_path = folder / "handling/runs" / source_run / "manifest.json"
    manifest = read_json(manifest_path)
    if (manifest["dataset_id"], manifest["run_id"]) != ("legal_rag", source_run):
        raise ValueError("Source manifest mismatch")
    source = DATA / staging("legal_rag", source_run)
    names = ("law_records", "law_article_nodes", "law_reference_links")
    entries = [file_entry(source / f"{name}.jsonl", DATA) for name in names]
    if any(e not in manifest["outputs"] for e in entries):
        raise ValueError("Source integrity mismatch")
    evidence = entries + [file_entry(manifest_path, DATA)]
    verify(DATA, evidence)
    records, nodes, refs = (read_records(source / f"{name}.jsonl") for name in names)
    validate_ids(records + nodes, "handled_record_id")
    validate_ids(refs, "reference_id")
    masters = unique_index((r for r in records if r["record_type"] == "metadata"), lambda r: r["law_edition_id"])
    if Counter(m["law_name"] for m in masters.values()) != Counter(TARGETS):
        raise ValueError("Expected one current edition per target law")
    rows_by_edition, nodes_by_edition = defaultdict(list), defaultdict(list)
    for row in records:
        rows_by_edition[row["law_edition_id"]].append(row)
    for row in nodes:
        nodes_by_edition[row["law_edition_id"]].append(row)
    if set(rows_by_edition) != set(masters) or set(nodes_by_edition) - set(masters):
        raise ValueError("Unknown law edition")
    today = now_kst()[:10]
    date.fromisoformat(today)
    details, editions = [], []
    with requests.Session() as session:
        for edition, master in masters.items():
            digest = None
            try:
                official = collect_law(session, master["law_name"], today.replace("-", ""))
                digest = hashlib.sha256(json.dumps(official["법령"], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
                rows = compare_edition(master, rows_by_edition[edition], nodes_by_edition[edition], official)
                details.extend(rows)
                counts = dict(Counter(r["status"] for r in rows))
                status = "MATCH" if all(r["status"] == "MATCH" and r.get("article_date_status", "MATCH") == "MATCH" for r in rows) else "REVIEW_REQUIRED"
            except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
                status, counts = "VERIFICATION_REQUIRED", {}
                print("ERROR:", master["law_name"], redact_text(str(exc), [API_OC])[:200])
            editions.append({"law_edition_id": edition, "law_name": master["law_name"], "status": status, "counts": counts, "official_body_sha256": digest, "service_eligible": False})
            print("DETAIL:", master["law_name"], status, counts)
    matched_ids = {r["local_record_id"] for r in details if r["status"] == "MATCH" and r.get("article_date_status", "MATCH") == "MATCH" and r["local_record_id"]}
    matched_ids -= {n["handled_record_id"] for n in nodes if n["article_id"] not in matched_ids}
    audited = list(reference_audit(refs, records, nodes, matched_ids))
    verify(DATA, evidence)
    run = new_run_id()
    output = folder / "detail_verification/runs" / run
    output.mkdir(parents=True, exist_ok=False)
    detail_path, ref_path = output / "detail_results.jsonl", output / "reference_review.jsonl"
    write_jsonl(detail_path, details)
    write_jsonl(ref_path, audited)
    report = {"dataset_id": "legal_rag", "run_id": run, "source_run_id": source_run,
              "verification_version": VERSION, "reference_date": today, "verified_at": now_kst(),
              "inputs": evidence, "outputs": [file_entry(p, DATA) for p in (detail_path, ref_path)],
              "editions": editions, "edition_counts": dict(Counter(r["status"] for r in editions)),
              "detail_counts": {k: dict(Counter(r["status"] for r in details if r["kind"] == k)) for k in sorted({r["kind"] for r in details})},
              "reference_counts": dict(Counter(r["status"] for r in audited)),
              "service_eligibility": "PENDING"}
    write_manifest(output / "detail_verification_report.json", report, secrets=[API_OC])
    for key in ("edition_counts", "detail_counts", "reference_counts"):
        print(key.upper(), report[key])
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", output)
    if any(r["status"] == "VERIFICATION_REQUIRED" for r in editions) or any(r["status"] == "INTEGRITY_ERROR" for r in audited):
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source_run")
    main(parser.parse_args().source_run)
