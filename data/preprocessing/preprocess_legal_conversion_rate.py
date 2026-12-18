import json
import hashlib
import re
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse, parse_qs

# 경로 및 환경 설정
STORAGE = Path(__file__).resolve().parents[1] / "storage"

RAW_DIR = STORAGE / "raw" / "legal"
INTERIM_DIR = STORAGE / "interim" / "legal"

DATASET_ID = "legal_conversion_articles"
VERSION = "1.0.0"

INPUT = RAW_DIR / "rental_laws.json"
OUTPUT = INTERIM_DIR / f"{DATASET_ID}_cleaned.jsonl"

TARGETS = {
    "001248": "000702",
    "004950": "000900",
}


def parse_date(value):
    return datetime.strptime(value, "%Y%m%d").date().isoformat() if value else None


def main():
    source_bytes = INPUT.read_bytes()
    source_version = hashlib.sha256(source_bytes).hexdigest()
    data = json.loads(source_bytes.decode("utf-8-sig"))

    records = []
    keys = set()
    found = set()

    for i, item in enumerate(data):
        law = item["법령"]
        meta = law["기본정보"]
        law_id = str(meta["법령ID"]).zfill(6)

        if law_id not in TARGETS:
            continue

        source_url = item["source_url"]
        params = parse_qs(urlparse(source_url).query)
        mst = params.get("lsiSeq", [None])[0]

        articles = law["조문"]["조문단위"]
        single = isinstance(articles, dict)
        articles = [articles] if single else articles

        for j, article in enumerate(articles):
            number = str(article.get("조문번호") or 0).zfill(4)
            branch = str(article.get("조문가지번호") or 0).zfill(2)
            article_code = number + branch

            if article_code != TARGETS[law_id]:
                continue

            law_key = law["법령키"]
            article_key = article["조문키"]
            article_text = article["조문내용"]

            if not all([mst, law_key, article_key, article_text]):
                raise ValueError(f"Missing required value: {law_id}")

            key = f"{law_id}|{mst}|{article_key}"

            if key in keys:
                raise ValueError(f"Duplicate key: {key}")

            keys.add(key)
            found.add(law_id)

            locator = f"$[{i}].법령.조문.조문단위"
            if not single:
                locator += f"[{j}]"

            records.append({
                "law_id": law_id,
                "law_mst": mst,
                "law_key": law_key,
                "law_name": meta["법령명_한글"],
                "article_code": article_code,
                "article_key": article_key,
                "article_title": article.get("조문제목"),
                "article_text": article_text,
                "promulgated_at": parse_date(meta.get("공포일자")),
                "effective_from": parse_date(meta.get("시행일자")),
                "article_effective_from": parse_date(
                    article.get("조문시행일자")
                ),
                "effective_to": None,
                "effective_to_status": "UNVERIFIED",

                # 법령 원문 및 계층 구조 보존
                "article_structure": article,
                "addenda": law.get("부칙"),
                "amendment_text": law.get("개정문"),
                "law_metadata": meta,

                # 원천 정보
                "source_provider": item["source"],
                "source_url": source_url,
                "collected_at": item.get("collected_at"),
                "source_dataset_id": DATASET_ID,
                "source_file_name": INPUT.name,
                "source_record_id": article_key,
                "source_row_number": None,
                "source_locator": locator,
                "source_version": source_version,
                "preprocessing_version": VERSION,
                "quality_status": "WARNING",
                "record_id": hashlib.sha256(key.encode()).hexdigest(),
            })

    if found != set(TARGETS):
        raise ValueError(f"Missing targets: {set(TARGETS) - found}")

    content = "\n".join(
        json.dumps(record, ensure_ascii=False)
        for record in records
    ) + "\n"

    # API 인증정보 노출 검사
    if re.search(r"[?&](OC|serviceKey|api_key)=", content, re.I):
        raise ValueError("API credential exposure detected")

    INTERIM_DIR.mkdir(parents=True, exist_ok=True)

    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(OUTPUT)

    print("=== PREPROCESSING COMPLETE ===")
    print(f"SOURCE LAWS: {len(data)}")
    print(f"TARGET LAWS: {len(found)}")
    print(f"OUTPUT RECORDS: {len(records)}")
    print(f"DUPLICATE KEYS: {len(records) - len(keys)}")
    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    main()