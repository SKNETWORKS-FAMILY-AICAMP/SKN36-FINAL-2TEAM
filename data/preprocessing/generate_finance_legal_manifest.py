import json
import hashlib
import platform
from pathlib import Path
from collections import Counter
from importlib.metadata import version
from datetime import datetime, timezone

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
STORAGE = ROOT / "storage"
PROCESSING = ROOT / "preprocessing"

OUTPUT = (
    STORAGE / "interim/_qa/finance_legal/manifest.json"
)

DATASETS = {
    "bok_base_rate": (10088, "preprocess_bok_base_rate.py"),
    "legal_conversion_articles": (2, "preprocess_legal_conversion_rate.py"),
    "brokerage_laws": (10, "preprocess_brokerage_laws.py"),
    "brokerage_tables": (16, "preprocess_brokerage_tables.py"),
    "rental_laws": (3567, "preprocess_rental_laws.py"),
    "rental_documents": (3004, "preprocess_rental_documents.py"),
    "standard_contracts": (559, "preprocess_standard_contracts.py"),
    "rental_guidelines": (430, "preprocess_rental_guidelines.py"),
}


def file_info(path):
    with path.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()

    return {
        "path": path.relative_to(ROOT).as_posix(),
        "file_size_bytes": path.stat().st_size,
        "sha256": digest,
    }


def read_rows(path):
    if path.suffix == ".parquet":
        return pq.read_table(path).to_pylist()

    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    datasets = {
        name: {
            "source_dataset_id": name,
            "source_files": {},
            "output_files": [],
            "preprocessing_versions": set(),
            "quality_summary": Counter(),
            "processing_script": file_info(PROCESSING / script),
            "record_count": 0,
        }
        for name, (_, script) in DATASETS.items()
    }

    source_cache = {}

    for category in ("finance", "legal"):
        folder = STORAGE / "interim" / category

        for path in sorted(folder.glob("*_cleaned.*")):

            if path.suffix not in {".jsonl", ".parquet"}:
                continue

            rows = read_rows(path)

            if not rows:
                continue

            dataset = rows[0].get("source_dataset_id")

            if dataset not in datasets:
                continue

            if any(r["source_dataset_id"] != dataset for r in rows):
                raise ValueError(f"Mixed dataset: {path.name}")

            entry = datasets[dataset]

            for row in rows:
                raw = STORAGE / "raw" / category / row["source_file_name"]

                if raw not in source_cache:
                    source_cache[raw] = file_info(raw)

                info = source_cache[raw]

                if row["source_version"] != info["sha256"]:
                    raise ValueError(f"Source hash mismatch: {raw.name}")

                entry["source_files"][info["path"]] = info
                entry["quality_summary"][row["quality_status"]] += 1
                entry["preprocessing_versions"].add(
                    row["preprocessing_version"]
                )

            entry["output_files"].append({
                **file_info(path),
                "format": path.suffix.lstrip("."),
                "record_count": len(rows),
            })

            entry["record_count"] += len(rows)

    overall = Counter()

    for name, entry in datasets.items():
        expected = DATASETS[name][0]

        if entry["record_count"] != expected:
            raise ValueError(f"Record count mismatch: {name}")

        entry["source_files"] = list(entry["source_files"].values())
        entry["preprocessing_versions"] = sorted(
            entry["preprocessing_versions"]
        )

        overall.update(entry["quality_summary"])

        entry["quality_summary"] = {
            status: entry["quality_summary"][status]
            for status in ("PASS", "WARNING", "FAIL")
        }

        print(f"PASS | {name} | {entry['record_count']:,}")

    total_files = sum(
        len(d["output_files"]) for d in datasets.values()
    )

    total_records = sum(
        d["record_count"] for d in datasets.values()
    )

    if (
        len(source_cache) != 13
        or total_files != 22
        or total_records != 17676
        or overall["FAIL"] != 0
        or set(overall) - {"PASS", "WARNING", "FAIL"}
    ):
        raise ValueError("Integrated validation failed")

    manifest = {
        "manifest_version": "1.0.0",
        "project": "escape_home",
        "scope": "finance_legal",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "runtime": {
            "python": platform.python_version(),
            "pyarrow": version("pyarrow"),
            "pymupdf": version("pymupdf"),
        },
        "summary": {
            "datasets": len(datasets),
            "source_files": len(source_cache),
            "output_files": total_files,
            "total_records": total_records,
            "quality_summary": {
                s: overall[s]
                for s in ("PASS", "WARNING", "FAIL")
            },
        },
        "support_files": [
            file_info(PROCESSING / name)
            for name in (
                "pdf_page_review.py",
                "pdf_page_reviews.json",
            )
        ],
        "datasets": list(datasets.values()),
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    temp = OUTPUT.with_suffix(".tmp")

    try:
        temp.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temp.replace(OUTPUT)
    finally:
        temp.unlink(missing_ok=True)

    print("\n=== MANIFEST GENERATION ===")
    print(f"DATASETS: {len(datasets)}")
    print(f"SOURCE FILES: {len(source_cache)}")
    print(f"OUTPUT FILES: {total_files}")
    print(f"TOTAL RECORDS: {total_records:,}")
    print(f"QUALITY: {dict(overall)}")
    print(f"OUTPUT: {OUTPUT}")
    print("VALIDATION: PASS")


if __name__ == "__main__":
    main()
