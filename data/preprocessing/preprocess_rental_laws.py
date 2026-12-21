import sys
import json

from data.common.manifest import (
    new_run_id, now_kst, read_json, file_entry, write_manifest,
)
from data.common.promotion import DATA, token, verify
import hashlib
from pathlib import Path
from datetime import datetime
from urllib.parse import urlparse, parse_qs

STORAGE = Path(__file__).resolve().parents[1] / "storage"

DATASET_ID = "rental_laws"
VERSION = "2.0.0"

RAW = STORAGE / "raw/legal/rental_laws/runs"
INTERIM = STORAGE / "interim/legal/rental_laws/runs"

GROUPS = (
    "metadata",
    "articles",
    "addenda",
    "appendices",
    "amendments",
)


def parse_date(value):
    if not value:
        return None, "NOT_PROVIDED"

    try:
        text = str(value)
        if len(text) != 8 or not text.isdigit():
            raise ValueError

        return datetime.strptime(
            text, "%Y%m%d"
        ).date().isoformat(), "VALID"

    except ValueError:
        return None, "INVALID_VALUE"


def iter_units(value, locator):
    if isinstance(value, list):
        for i, item in enumerate(value):
            yield i, item, f"{locator}[{i}]"

    elif isinstance(value, dict):
        yield 0, value, locator

    elif value not in (None, ""):
        raise ValueError(f"Invalid structure: {locator}")


def effective_state(effective_date, collected_date):
    if effective_date is None:
        return "UNVERIFIED"

    return (
        "FUTURE"
        if effective_date > collected_date
        else "EFFECTIVE_DATE_REACHED"
    )


def main(source_run):
    token(source_run)

    input_path = RAW / source_run / "rental_laws.json"
    manifest = read_json(input_path.parent / "manifest.json")

    if (
        manifest["dataset_id"] != DATASET_ID
        or manifest["run_id"] != source_run
        or manifest["status"] != "success"
    ):
        raise ValueError("Invalid collection manifest")

    source_entry = file_entry(input_path, DATA)

    if source_entry not in manifest["files"]:
        raise ValueError("Source integrity mismatch")

    run_id = new_run_id()
    output = INTERIM / run_id
    source_bytes = input_path.read_bytes()
    source_version = hashlib.sha256(source_bytes).hexdigest()
    data = json.loads(source_bytes.decode("utf-8-sig"))

    if not isinstance(data, list) or not data:
        raise ValueError("Invalid source data")

    results = {group: [] for group in GROUPS}
    keys = set()
    editions = set()

    def append(group, common, kind, identity,
               source_id, locator, **fields):

        key = (
            f"{common['law_id']}|{common['law_mst']}|"
            f"{common['effective_from']}|"
            f"{kind}|{identity}"
        )

        if key in keys:
            raise ValueError(f"Duplicate key: {key}")

        keys.add(key)

        results[group].append({
            **common,
            "record_type": kind,
            **fields,

            # 원천 데이터 추적
            "source_dataset_id": DATASET_ID,
            "source_file_name": input_path.name,
            "source_record_id": source_id,
            "source_record_id_status": (
                "VALID" if source_id else "NOT_PROVIDED"
            ),
            "source_row_number": None,
            "source_row_number_status": "NOT_APPLICABLE",
            "source_locator": locator,
            "source_version": source_version,
            "preprocessing_version": VERSION,
            "quality_status": "WARNING",
            "record_id": hashlib.sha256(
                key.encode("utf-8")
            ).hexdigest(),
        })

    if len(data) != manifest["expected_count"] or len(data) != manifest["collected_count"]:
        raise ValueError("Collection count mismatch")

    for i, item in enumerate(data):
        law = item["법령"]
        meta = law["기본정보"]

        root = f"$[{i}].법령"

        law_id = str(meta["법령ID"]).zfill(6)
        law_key = law["법령키"]

        source_url = item["source_url"]
        mst = parse_qs(
            urlparse(source_url).query
        ).get("lsiSeq", [None])[0]

        if not mst or not law_key:
            raise ValueError(f"Missing law identifier: {law_id}")

        collected_at = item["collected_at"]
        collected_date = datetime.fromisoformat(
            collected_at
        ).date().isoformat()

        effective, effective_status = parse_date(
            meta.get("시행일자")
        )

        promulgated, promulgated_status = parse_date(
            meta.get("공포일자")
        )

        request = item["source_request"]

        if (
            not effective
            or request["target"] != "eflaw"
            or int(request["MST"]) != int(mst)
            or parse_date(request["efYd"])[0] != effective
            or effective > manifest["reference_date"]
        ):
            raise ValueError("Invalid effective edition")

        edition = (law_id, mst, effective)

        if edition in editions:
            raise ValueError("Duplicate law edition")

        editions.add(edition)

        common = {
            "law_type": "national_law",
            "law_id": law_id,
            "law_mst": mst,
            "law_key": law_key,
            "law_name": meta["법령명_한글"],
            "effective_from": effective,
            "effective_from_status": effective_status,
            "effective_to": None,
            "effective_to_status": "UNVERIFIED",
            "edition_effective_state": effective_state(
                effective, collected_date
            ),
            "source_provider": item["source"],
            "source_url": source_url,
            "collected_at": collected_at,
        }

        # 1. 법령 메타데이터
        append(
            "metadata", common, "metadata",
            law_key, law_key, root,
            promulgated_at=promulgated,
            promulgated_at_status=promulgated_status,
            promulgation_number=meta.get("공포번호"),
            law_metadata=meta,
        )

        # 2. 조문 및 편·장·절 등 구조 단위
        articles = law.get("조문", {}).get("조문단위")

        for j, article, locator in iter_units(
            articles, f"{root}.조문.조문단위"
        ):
            article_key = article.get("조문키")
            article_type = article.get("조문여부")

            number = str(
                article.get("조문번호") or 0
            ).zfill(4)

            branch = str(
                article.get("조문가지번호") or 0
            ).zfill(2)

            kind = (
                "article"
                if article_type == "조문"
                else "heading"
                if article_type == "전문"
                else "unknown_unit"
            )

            # 전문은 조문번호가 반복될 수 있으므로 순서 보존
            identity = (
                article_key or number + branch
                if kind == "article"
                else f"{article_key or number}:{j}"
            )

            article_date, date_status = parse_date(
                article.get("조문시행일자")
            )

            append(
                "articles", common, kind,
                identity, article_key, locator,
                article_code=number + branch,
                article_key=article_key,
                article_order=j + 1,
                article_title=article.get("조문제목"),
                article_text=article.get("조문내용"),
                article_effective_from=article_date,
                article_effective_from_status=date_status,
                article_effective_state=effective_state(
                    article_date, collected_date
                ),
                article_structure=article,
            )

        # 3. 부칙 및 경과조치
        addenda = law.get("부칙", {}).get("부칙단위")

        for j, entry, locator in iter_units(
            addenda, f"{root}.부칙.부칙단위"
        ):
            addendum_key = entry.get("부칙키")

            addendum_date, date_status = parse_date(
                entry.get("부칙공포일자")
            )

            append(
                "addenda", common, "addendum",
                addendum_key or f"position:{j}",
                addendum_key, locator,
                addendum_key=addendum_key,
                addendum_order=j + 1,
                addendum_promulgated_at=addendum_date,
                addendum_promulgated_at_status=date_status,
                addendum_text=entry.get("부칙내용"),
                addendum_structure=entry,
            )

        # 4. 별표 및 서식
        appendices = law.get("별표", {}).get("별표단위")

        for j, entry, locator in iter_units(
            appendices, f"{root}.별표.별표단위"
        ):
            appendix_key = entry.get("별표키")

            append(
                "appendices", common, "appendix",
                appendix_key or f"position:{j}",
                appendix_key, locator,
                appendix_key=appendix_key,
                appendix_order=j + 1,
                appendix_type=entry.get("별표구분"),
                appendix_number=entry.get("별표번호"),
                appendix_title=entry.get("별표제목"),
                appendix_text=entry.get("별표내용"),
                appendix_structure=entry,
            )

        # 5. 개정문 및 제·개정 이유
        for field, kind in (
            ("개정문", "amendment"),
            ("제개정이유", "amendment_reason"),
        ):
            if field not in law:
                continue

            append(
                "amendments", common, kind,
                field, None, f"{root}.{field}",
                amendment_structure=law[field],
            )

    # 결과 데이터 검증
    total = sum(len(rows) for rows in results.values())

    if total != len(keys):
        raise ValueError("Record count mismatch")

    for rows in results.values():
        for record in rows:
            content = json.dumps(record, ensure_ascii=False)

            import re
            if re.search(
                r"[?&](OC|serviceKey|api_key)=",
                content, re.I
            ):
                raise ValueError("API credential exposure detected")

    # 전체 검증 후 JSONL 파일 저장
    verify(DATA, [source_entry])
    output.mkdir(parents=True, exist_ok=False)

    for group, rows in results.items():
        path = output / f"rental_law_{group}_cleaned.jsonl"
        temp = path.with_suffix(".tmp")

        try:
            with temp.open("w", encoding="utf-8") as file:
                for record in rows:
                    file.write(
                        json.dumps(record, ensure_ascii=False) + "\n"
                    )

            temp.replace(path)

        finally:
            temp.unlink(missing_ok=True)

    future_count = sum(
        r["edition_effective_state"] == "FUTURE"
        for r in results["metadata"]
    )

    print("=== PREPROCESSING COMPLETE ===")

    for group, rows in results.items():
        print(f"{group.upper()}: {len(rows):,}")

    print(f"TOTAL RECORDS: {total:,}")
    print(f"DUPLICATE KEYS: {total - len(keys)}")
    print(f"FUTURE LAW EDITIONS: {future_count}")
    write_manifest(output / "manifest.json", {
        "dataset_id": DATASET_ID,
        "run_id": run_id,
        "source_run_id": source_run,
        "status": "success",
        "preprocessing_version": VERSION,
        "reference_date": manifest["reference_date"],
        "finished_at": now_kst(),
        "inputs": [source_entry],
        "record_count": total,
        "edition_count": len(editions),
        "counts": {group: len(rows) for group, rows in results.items()},
        "files": [
            file_entry(p, DATA)
            for p in sorted(output.glob("*_cleaned.jsonl"))
        ],
    })

    print("LAW EDITIONS:", len(editions))
    print("SOURCE RUN ID:", source_run)
    print("RUN ID:", run_id)
    print("OUTPUT:", output)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: preprocess_rental_laws <source_run_id>")

    main(sys.argv[1])