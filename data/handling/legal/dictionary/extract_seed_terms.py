"""Reproduce the initial article-only seed term audit (literal search, not legal evidence)."""
from collections import Counter

from .extraction_common import compact, inputs, normalize, parser, write_result


def extract(rows, config):
    articles = [r for r in rows if r.get("record_type") == "article"]
    if not articles:
        raise ValueError("No articles in corpus")
    prepared = [(r, compact(r.get("article_title")) + compact(r.get("original_text"))) for r in articles]
    titles = Counter(normalize(r.get("article_title")) for r in articles if normalize(r.get("article_title")))
    candidates = []
    fields = ("law_name", "article_code", "handled_record_id", "law_edition_id", "source_locator")
    for term in config["seed_terms"]:
        matches = [{k: r.get(k) for k in fields} for r, text in prepared if compact(term) in text]
        matches.sort(key=lambda r: r["handled_record_id"])
        candidates.append({"term": term, "article_count": len(matches), "source_candidates": matches,
                           "review_status": "PENDING"})
    candidates.sort(key=lambda r: (-r["article_count"], r["term"]))
    return {"article_count": len(articles), "article_titles": dict(sorted(titles.items())),
            "seed_count": len(candidates), "matched": sum(r["article_count"] > 0 for r in candidates),
            "term_candidates": candidates}


def main():
    args = parser(__doc__).parse_args()
    rows, config, _, metadata = inputs(args)
    result = {**metadata, **extract(rows, config)}
    write_result(args.out, result)
    print("ARTICLE COUNT:", result["article_count"])
    print("SEED TERMS:", result["seed_count"])
    print("MATCHED:", result["matched"])
    print("UNMATCHED:", result["seed_count"] - result["matched"])
    print("OUTPUT:", args.out)


if __name__ == "__main__":
    main()
