"""Extract offline noun and compound noun candidates from selected legal articles."""
from collections import defaultdict
from importlib.metadata import version

from .extraction_common import VALID_TYPES, article_id, compact, inputs, normalize, parser, write_result


def valid_term(term, config, stopwords):
    return (config["min_term_chars"] <= len(term) <= config["max_term_chars"]
            and term not in stopwords and all("\uac00" <= char <= "\ud7a3" for char in term))


def extract_candidates(text, tokenizer, config, stopwords):
    tokens = tokenizer.tokenize(text)
    tags = set(config["noun_tags"])
    result = set()
    for i, token in enumerate(tokens):
        if token.tag not in tags:
            continue
        parts = [token.form]
        previous = token
        term = compact(token.form)
        if valid_term(term, config, stopwords):
            result.add(term)
        for j in range(i + 1, min(i + config["max_ngram"], len(tokens))):
            current = tokens[j]
            if current.tag not in tags:
                break
            end = previous.start + previous.len
            if current.start < end:
                break
            gap = text[end:current.start]
            if gap.strip() or "\n" in gap or "\r" in gap:
                break
            parts.append(current.form)
            term = compact("".join(parts))
            if valid_term(term, config, stopwords):
                result.add(term)
            previous = current
    return result


def extract(rows, config, stopwords, tokenizer):
    articles = {r["handled_record_id"]: r for r in rows if r.get("record_type") == "article"}
    if not articles:
        raise ValueError("No articles in corpus")
    selected = {rid for rid, r in articles.items() if r.get("law_name") in config["primary_laws"]}
    needles = tuple(compact(term) for term in config["domain_terms"])
    eligible = []
    orphan_count = 0
    for row in rows:
        if row.get("record_type") not in VALID_TYPES:
            continue
        rid = article_id(row)
        if rid not in articles:
            orphan_count += 1
            continue
        eligible.append((rid, row))
        text = compact(row.get("original_text")) + compact(row.get("article_title"))
        if any(term in text for term in needles):
            selected.add(rid)
    if not selected:
        raise ValueError("No in-domain articles selected")
    term_articles = defaultdict(set)
    term_sources = defaultdict(set)
    processed = 0
    for rid, row in eligible:
        if rid not in selected:
            continue
        title, text = normalize(row.get("article_title")), normalize(row.get("original_text"))
        if not title and not text:
            continue
        for term in extract_candidates(f"{title}\n{text}", tokenizer, config, stopwords):
            term_articles[term].add(rid)
            term_sources[term].add(row.get("law_name") or "UNKNOWN")
        processed += 1
    results = [{"term": term, "document_frequency": len(ids), "law_names": sorted(term_sources[term]),
                "source_article_ids": sorted(ids)[:config["source_sample_limit"]], "review_status": "PENDING"}
               for term, ids in term_articles.items()]
    results.sort(key=lambda r: (-r["document_frequency"], r["term"]))
    return {"total_articles": len(articles), "selected_articles": len(selected), "processed_records": processed,
            "orphan_records_skipped": orphan_count, "candidate_count": len(results), "candidates": results}


def main():
    args = parser(__doc__).parse_args()
    rows, config, stopwords, metadata = inputs(args)
    try:
        from kiwipiepy import Kiwi
    except ImportError as exc:
        raise SystemExit("Install data/configs/requirements_legal_dictionary.txt first") from exc
    versions = {name: version(name) for name in ("kiwipiepy", "kiwipiepy_model")}
    if any(v != "0.26.0" for v in versions.values()):
        raise ValueError(f"Unexpected Kiwi dependency versions: {versions}")
    result = {**metadata, "extractor": "kiwipiepy", "extractor_versions": versions,
              **extract(rows, config, stopwords, Kiwi(num_workers=config["kiwi_workers"]))}
    write_result(args.out, result)
    for field in ("total_articles", "selected_articles", "processed_records", "orphan_records_skipped", "candidate_count"):
        print(f"{field.upper()}: {result[field]}")
    for threshold in (1, 2, 3, 5, 10):
        print(f"DF >= {threshold}: {sum(r['document_frequency'] >= threshold for r in result['candidates'])}")
    print("OUTPUT:", args.out)


if __name__ == "__main__":
    main()
