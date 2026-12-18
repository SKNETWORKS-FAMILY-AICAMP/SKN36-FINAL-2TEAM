import json
import hashlib
import re
from pathlib import Path
from datetime import datetime

STORAGE = Path(__file__).resolve().parents[1] / "storage"

DATASET_ID = "brokerage_laws"
VERSION = "1.0.0"

INPUT = STORAGE / "raw" / "legal" / f"{DATASET_ID}.json"
OUTPUT = STORAGE / "interim" / "legal" / f"{DATASET_ID}_cleaned.jsonl"


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def parse_date(value):
    return datetime.strptime(str(value), "%Y%m%d").date().isoformat() if value else None


def main():
    source_bytes = INPUT.read_bytes()
    source_version = hashlib.sha256(source_bytes).hexdigest()
    data = json.loads(source_bytes.decode("utf-8-sig"))

    records = []
    keys = set()

    def append_record(common, kind, code, source_id, title,
                      content, structure, locator, effective=None):

        key = (
            f"{common['law_type']}|{common['law_id']}|"
            f"{common['edition_id']}|{kind}|{code}"
        )

        if key in keys:
            raise ValueError(f"Duplicate key: {key}")

        if not content:
            raise ValueError(f"Empty content: {key}")

        keys.add(key)

        records.append({
            **common,
            "record_type": kind,
            "article_code": code if kind == "article" else None,
            "appendix_code": code if kind == "appendix" else None,
            "article_key": source_id if kind == "article" else None,
            "article_title": title if kind == "article" else None,
            "article_text": content if kind == "article" else None,
            "article_structure": structure if kind == "article" else None,
            "appendix_title": title if kind == "appendix" else None,
            "appendix_text": content if kind == "appendix" else None,
            "appendix_structure": structure if kind == "appendix" else None,
            "article_effective_from": parse_date(effective),
            "effective_to": None,
            "effective_to_status": "UNVERIFIED",

            # 원천 추적 정보
            "source_dataset_id": DATASET_ID,
            "source_file_name": INPUT.name,
            "source_record_id": source_id,
            "source_row_number": None,
            "source_locator": locator,
            "source_version": source_version,
            "preprocessing_version": VERSION,
            "quality_status": "WARNING",
            "record_id": hashlib.sha256(key.encode()).hexdigest(),
        })

    for i, item in enumerate(data):

        # 일반 법령
        if "기본정보" in item:
            meta = item["기본정보"]
            article = item["조문단위"]

            law_id = str(meta["법령ID"]).zfill(6)
            number = str(article["조문번호"]).zfill(4)
            branch = str(article.get("조문가지번호") or 0).zfill(2)

            edition = (
                f"{law_id}|{meta['공포일자']}|"
                f"{meta['공포번호']}|{meta['시행일자']}"
            )

            common = {
                "law_type": "national_law",
                "law_id": law_id,
                "law_mst": None,
                "law_mst_status": "NOT_PROVIDED",
                "ordinance_mst": None,
                "edition_id": edition,
                "law_name": meta["법령명_한글"],
                "jurisdiction": "전국",
                "promulgation_number": meta["공포번호"],
                "promulgated_at": parse_date(meta["공포일자"]),
                "effective_from": parse_date(meta["시행일자"]),
                "law_metadata": meta,
                "addenda": None,
                "amendment_text": None,
                "amendment_reason": None,
                "source_provider": item["source"],
                "source_url": item.get("source_url"),
                "collected_at": item.get("collected_at"),
            }

            append_record(
                common, "article", number + branch,
                article["조문키"],
                article.get("조문제목"),
                article["조문내용"],
                article,
                f"$[{i}].조문단위",
                article.get("조문시행일자"),
            )

        # 서울시 자치법규
        elif "자치법규" in item:
            law = item["자치법규"]
            meta = law["자치법규기본정보"]

            common = {
                "law_type": "ordinance",
                "law_id": meta["자치법규ID"],
                "law_mst": None,
                "law_mst_status": "NOT_APPLICABLE",
                "ordinance_mst": meta["자치법규일련번호"],
                "edition_id": meta["자치법규일련번호"],
                "law_name": meta["자치법규명"],
                "jurisdiction": meta["지자체기관명"],
                "promulgation_number": meta["공포번호"],
                "promulgated_at": parse_date(meta["공포일자"]),
                "effective_from": parse_date(meta["시행일자"]),
                "law_metadata": meta,
                "addenda": law.get("부칙"),
                "amendment_text": law.get("개정문"),
                "amendment_reason": law.get("제개정이유"),
                "source_provider": item["source"],
                "source_url": item.get("source_url"),
                "collected_at": item.get("collected_at"),
            }

            for j, article in enumerate(as_list(law["조문"]["조"])):
                codes = {str(v) for v in as_list(article["조문번호"])}

                if len(codes) != 1:
                    raise ValueError(f"Conflicting article codes: {codes}")

                code = next(iter(codes))

                append_record(
                    common, "article", code, code,
                    article.get("조제목"),
                    article["조내용"],
                    article,
                    f"$[{i}].자치법규.조문.조[{j}]",
                )

            # 별표 원문 및 첨부파일 참조 보존
            for j, appendix in enumerate(as_list(law.get("별표단위"))):
                code = (
                    str(appendix["별표번호"]).zfill(4)
                    + str(appendix.get("별표가지번호") or 0).zfill(2)
                )

                append_record(
                    common, "appendix", code,
                    appendix["별표키"],
                    appendix["별표제목"],
                    appendix["별표내용"],
                    appendix,
                    f"$[{i}].자치법규.별표단위[{j}]",
                )

        else:
            raise ValueError(f"Unknown record structure: {i}")

    if not records:
        raise ValueError("No output records")

    content = "\n".join(
        json.dumps(record, ensure_ascii=False)
        for record in records
    ) + "\n"

    if re.search(r"[?&](OC|serviceKey|api_key)=", content, re.I):
        raise ValueError("API credential exposure detected")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(OUTPUT)

    print("=== PREPROCESSING COMPLETE ===")
    print(f"SOURCE RECORDS: {len(data)}")
    print(f"NATIONAL ARTICLES: {sum(r['law_type'] == 'national_law' for r in records)}")
    print(f"ORDINANCE ARTICLES: {sum(r['law_type'] == 'ordinance' and r['record_type'] == 'article' for r in records)}")
    print(f"APPENDICES: {sum(r['record_type'] == 'appendix' for r in records)}")
    print(f"OUTPUT RECORDS: {len(records)}")
    print(f"DUPLICATE KEYS: {len(records) - len(keys)}")
    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    main()