"""Shared offline extraction helpers; do not modify the corpus or dictionary."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import unicodedata

CONFIG = Path(__file__).resolve().parents[3] / "configs" / "legal_dictionary"
VALID_TYPES = frozenset({"article", "paragraph", "item", "subitem"})


def normalize(value):
    return unicodedata.normalize("NFC", value).strip() if isinstance(value, str) else ""


def compact(value):
    return "".join(normalize(value).split())


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def read_config(directory=CONFIG):
    config_raw = (directory / "extraction_config.yaml").read_bytes()
    stop_raw = (directory / "stopwords.yaml").read_bytes()
    config = json.loads(config_raw.decode("utf-8-sig"))
    stopwords = json.loads(stop_raw.decode("utf-8-sig"))
    for key in ("seed_terms", "primary_laws", "domain_terms", "noun_tags"):
        values = config[key]
        if (not isinstance(values, list) or not values
                or any(not isinstance(v, str) or not compact(v) or "?" in v or "\ufffd" in v for v in values)
                or len({compact(v) for v in values}) != len(values)):
            raise ValueError(f"Invalid extraction list: {key}")
    if (not isinstance(stopwords, list) or not stopwords
            or any(not isinstance(v, str) or not compact(v) for v in stopwords)):
        raise ValueError("Invalid stopwords")
    for key in ("min_term_chars", "max_term_chars", "max_ngram", "source_sample_limit", "kiwi_workers"):
        if type(config[key]) is not int or config[key] < 1:
            raise ValueError(f"Invalid extraction integer: {key}")
    if not (config["min_term_chars"] <= config["max_term_chars"] <= 128 and config["max_ngram"] <= 8):
        raise ValueError("Invalid extraction limits")
    if not isinstance(config.get("extraction_version"), str) or not config["extraction_version"].strip():
        raise ValueError("Missing extraction version")
    return config, {compact(v) for v in stopwords}, {
        "extraction_config.yaml": sha256(config_raw), "stopwords.yaml": sha256(stop_raw)
    }


def load_corpus(path):
    """Return rows and hash of the exact input bytes; reject malformed or empty JSONL."""
    rows = []
    digest = hashlib.sha256()
    seen = set()
    with path.open("rb") as stream:
        for line_no, raw in enumerate(stream, 1):
            digest.update(raw)
            try:
                line = raw.decode("utf-8-sig" if line_no == 1 else "utf-8")
                if not line.strip():
                    continue
                row = json.loads(line)
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid corpus line {line_no}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"Invalid corpus record at line {line_no}")
            rid = row.get("handled_record_id")
            if not isinstance(rid, str) or not rid.strip() or rid in seen:
                raise ValueError(f"Missing or duplicate record ID at line {line_no}")
            seen.add(rid)
            rows.append(row)
    if not rows:
        raise ValueError("Empty corpus")
    return rows, digest.hexdigest()


def article_id(row):
    return row.get("handled_record_id") if row.get("record_type") == "article" else row.get("article_id")


def parser(description):
    p = argparse.ArgumentParser(description=description)
    p.add_argument("--corpus", required=True, type=Path)
    p.add_argument("--run-id", required=True)
    p.add_argument("--out", required=True, type=Path, help="New local JSON file outside the source corpus")
    p.add_argument("--config", type=Path, default=CONFIG)
    return p


def inputs(args):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", args.run_id):
        raise ValueError("Invalid run ID")
    if args.corpus.name != "legal_rag_corpus.jsonl" or args.corpus.parent.name != args.run_id:
        raise ValueError("Corpus filename or run directory does not match --run-id")
    if args.out.suffix.lower() != ".json" or args.out.exists():
        raise ValueError("Output must be a new JSON file")
    config, stopwords, hashes = read_config(args.config)
    rows, corpus_hash = load_corpus(args.corpus)
    metadata = {"source_run_id": args.run_id, "corpus_sha256": corpus_hash,
                "extraction_version": config["extraction_version"], "config_sha256": hashes,
                "review_status": "PENDING", "production_enabled": False}
    return rows, config, stopwords, metadata


def write_result(path, result):
    # Exclusive creation prevents replacement of existing files, including dictionary config.
    payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(payload)
