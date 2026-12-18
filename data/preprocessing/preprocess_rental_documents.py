import json
import hashlib
import re
import unicodedata
from pathlib import Path
from collections import Counter

import pymupdf

from pdf_page_review import get_page_review

STORAGE = Path(__file__).resolve().parents[1] / "storage"

RAW = STORAGE / "raw" / "legal"
OUTPUT = STORAGE / "interim" / "legal"

DATASET_ID = "rental_documents"
VERSION = "1.1.0"

TARGETS = {
    "real_estate_agent_act.pdf": {
        "document_id": "real_estate_agent_act",
        "document_name": "공인중개사법",
        "document_type": "law",
        "published_at": "2026-02-27",
        "effective_from": "2026-08-28",
        "source_url": (
            "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=283713"
        ),
    },
    "rental_law_guide.pdf": {
        "document_id": "rental_law_guide",
        "document_name": "주택임대차보호법 해설집",
        "document_type": "official_guide",
        "published_at": "2020-08",
        "effective_from": None,
        "source_url": (
            "https://mojhome.moj.go.kr/bbs/moj/118/415199/download.do"
        ),
    },
}

GROUPS = ("metadata", "pages", "blocks", "tables")


def normalize(text):
    return unicodedata.normalize("NFC", text).strip()


def header_signature(text):
    text = re.sub(r"\d+", "#", text)
    return re.sub(r"\s+", "", text)


def main():
    results = {group: [] for group in GROUPS}
    keys = set()

    for filename, target in TARGETS.items():
        path = RAW / filename
        source_bytes = path.read_bytes()
        source_version = hashlib.sha256(source_bytes).hexdigest()

        common = {
            "document_id": target["document_id"],
            "document_version": source_version,
            "source_dataset_id": DATASET_ID,
            "source_file_name": filename,
            "source_version": source_version,
            "preprocessing_version": VERSION,
            "source_row_number": None,
            "source_row_number_status": "NOT_APPLICABLE",
            "source_record_id": None,
            "source_record_id_status": "NOT_PROVIDED",
        }

        def append(group, locator, status="PASS", **fields):
            key = (
                f"{target['document_id']}|"
                f"{source_version}|{locator}"
            )

            if key in keys:
                raise ValueError(f"Duplicate key: {key}")

            keys.add(key)

            results[group].append({
                **common,
                "source_locator": locator,
                "quality_status": status,
                "record_id": hashlib.sha256(
                    key.encode("utf-8")
                ).hexdigest(),
                **fields,
            })

        with pymupdf.open(path) as doc:
            if doc.is_encrypted or len(doc) == 0:
                raise ValueError(f"Invalid PDF: {filename}")

            append(
                "metadata", "$document",
                "WARNING",
                **target,
                page_count=len(doc),
                file_size=len(source_bytes),
                pdf_metadata=doc.metadata,
                table_of_contents=doc.get_toc(),
                published_at_precision=(
                    "MONTH" if len(target["published_at"]) == 7
                    else "DAY"
                ),
                effective_to=None,
                effective_to_status="UNVERIFIED",
                extractor_version=pymupdf.VersionBind,
            )

            # 반복되는 머리말·꼬리말 후보 확인
            repeated = Counter()

            for page in doc:
                signatures = set()

                for block in page.get_text("blocks"):
                    if block[6] != 0:
                        continue

                    text = normalize(block[4])

                    if (
                        block[1] < page.rect.height * 0.1
                        or block[3] > page.rect.height * 0.9
                    ) and text:
                        signatures.add(header_signature(text))

                repeated.update(signatures)

            for page in doc:
                page_no = page.number + 1
                locator = f"page:{page_no}"

                text = page.get_text("text")
                images = page.get_image_info()
                tables = page.find_tables().tables

                blocks = [
                    b for b in page.get_text("blocks", sort=True)
                    if b[6] == 0
                ]

                ocr_candidate = len(text.strip()) < 30
                broken = text.count("\ufffd")

                review = get_page_review(
                    filename, source_version, page_no
                )

                warnings = []

                if ocr_candidate and review["ocr_required"] is not False:
                    warnings.append("LOW_TEXT_COUNT")

                if review["supplement_required"] is True:
                    warnings.append("SUPPLEMENT_REQUIRED")

                if images:
                    warnings.append("IMAGE_CONTENT_UNVERIFIED")

                if broken:
                    warnings.append("REPLACEMENT_CHARACTER")

                # 페이지 및 이미지 위치 정보 보존
                append(
                    "pages", locator,
                    "WARNING" if warnings else "PASS",
                    page_number=page_no,
                    page_width=page.rect.width,
                    page_height=page.rect.height,
                    rotation=page.rotation,
                    coordinate_unit="pt",
                    coordinate_system="pymupdf_unrotated",
                    character_count=len(text.strip()),
                    text_block_count=len(blocks),
                    table_count=len(tables),
                    image_count=len(images),
                    image_locations=[
                        {
                            "bbox": list(img["bbox"]),
                            "width": img["width"],
                            "height": img["height"],
                        }
                        for img in images
                    ],
                    ocr_candidate=ocr_candidate,
                    quality_warnings=warnings,
                    **review,
                )

                # 텍스트 블록 및 읽기 순서 보존
                for order, block in enumerate(blocks, 1):
                    raw_text = block[4]
                    clean_text = normalize(raw_text)

                    margin = (
                        block[1] < page.rect.height * 0.1
                        or block[3] > page.rect.height * 0.9
                    )

                    repeated_candidate = (
                        margin
                        and repeated[header_signature(clean_text)] >= 3
                    )

                    append(
                        "blocks",
                        f"{locator}/block:{block[5]}",
                        "WARNING" if (
                            not clean_text
                            or repeated_candidate
                            or "\ufffd" in clean_text
                        ) else "PASS",
                        page_number=page_no,
                        block_number=block[5],
                        block_order=order,
                        bbox=list(block[:4]),
                        raw_text=raw_text,
                        text=clean_text,
                        header_footer_candidate=repeated_candidate,
                        extraction_method="native_text",
                    )

                # 표의 행·열 및 셀 위치 보존
                for order, table in enumerate(tables, 1):
                    append(
                        "tables",
                        f"{locator}/table:{order}",
                        "WARNING",
                        page_number=page_no,
                        table_number=order,
                        bbox=list(table.bbox),
                        row_count=table.row_count,
                        column_count=table.col_count,
                        cells=table.extract(),
                        cell_bboxes=[
                            [
                                list(cell) if cell else None
                                for cell in row.cells
                            ]
                            for row in table.rows
                        ],
                        extraction_status="UNVERIFIED",
                    )

        print(f"DOCUMENT: PASS | {filename}")

    total = sum(len(rows) for rows in results.values())

    if total != len(keys):
        raise ValueError("Record count mismatch")

    OUTPUT.mkdir(parents=True, exist_ok=True)

    for group, rows in results.items():
        path = OUTPUT / f"rental_document_{group}_cleaned.jsonl"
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

    print("\n=== PREPROCESSING COMPLETE ===")

    for group, rows in results.items():
        print(f"{group.upper()}: {len(rows):,}")

    print(f"TOTAL RECORDS: {total:,}")
    print(f"DUPLICATE KEYS: {total - len(keys)}")

    print(
        "OCR CANDIDATES:",
        [
            (r["source_file_name"], r["page_number"])
            for r in results["pages"]
            if r["ocr_candidate"]
        ]
    )

    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    main()