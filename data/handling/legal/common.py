import hashlib
import json
import unicodedata
from pathlib import Path
from data.common.validation import read_records as read_jsonl

STORAGE = Path(__file__).resolve().parents[2] / "storage"

INTERIM_DIR = STORAGE / "interim" / "legal"
PROCESSED_DIR = STORAGE / "processed" / "legal"
STAGING_DIR = STORAGE / "processed" / ".staging" / "legal_rag"

VERSION = "1.0.0"


def read_jsonl(path):
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8") as file:
        for row in records:
            file.write(json.dumps(
                row, ensure_ascii=False, sort_keys=True
            ) + "\n")


def make_id(*values):
    return hashlib.sha256(
        "|".join(map(str, values)).encode("utf-8")
    ).hexdigest()


def content_hash(value):
    return make_id(json.dumps(
        value, ensure_ascii=False, sort_keys=True
    ))


def normalize(text):
    return unicodedata.normalize("NFC", text).strip()


def validate_ids(records, field="record_id"):
    ids = [row[field] for row in records]

    if not all(ids) or len(ids) != len(set(ids)):
        raise ValueError(f"Invalid or duplicate IDs: {field}")