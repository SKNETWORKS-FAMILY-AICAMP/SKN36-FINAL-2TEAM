import json
import hashlib
import re
import unicodedata
from pathlib import Path

import pymupdf

from pdf_page_review import get_page_review

STORAGE = Path(__file__).resolve().parents[1] / "storage"

RAW = STORAGE / "raw" / "legal"
OUTPUT = STORAGE / "interim" / "legal"

DATASET_ID = "rental_guidelines"
VERSION = "1.2.0"

TARGETS = {
    "rental_contract_leaflet.pdf": {
        "document_name": "전세계약 유의사항",
        "document_type": "official_leaflet",
        "published_at": None,
        "source_provider": "국토교통부",
        "source_url": (
            "https://www.molit.go.kr/USR/policyData/dtl.jsp?id=4679"
        ),
    },
    "rental_checklist_20250828.pdf": {
        "document_name": "안심 전세계약 체크리스트",
        "document_type": "official_checklist",
        "published_at": "2025-08-28",
        "source_provider": "국토교통부",
        "source_url": (
            "https://www.molit.go.kr/USR/NEWS/dtl.jsp?id=95091157"
        ),
    },
    "rental_safety_333_20250828.pdf": {
        "document_name": "안심 전세계약 3·3·3 법칙",
        "document_type": "press_release",
        "published_at": "2025-08-28",
        "source_provider": "국토교통부",
        "source_url": (
            "https://www.molit.go.kr/USR/NEWS/dtl.jsp?id=95091157"
        ),
    },
    "rental_risk_20260310.pdf": {
        "document_name": "전세사기 방지 대책",
        "document_type": "policy_announcement",
        "published_at": "2026-03-10",
        "source_provider": "관계부처 합동",
        "source_url": (
            "https://www.cppb.go.kr/bbs/moj/182/491758/download.do"
        ),
    },
}

GROUPS = ("metadata", "pages", "blocks", "tables", "images")


def normalize(text):
    return unicodedata.normalize("NFC", text).strip()


def main():
    results = {group: [] for group in GROUPS}
    keys = set()

    for filename, target in TARGETS.items():
        path = RAW / filename
        source_bytes = path.read_bytes()
        source_version = hashlib.sha256(source_bytes).hexdigest()

        document_id = path.stem

        common = {
            "document_id": document_id,
            "document_version": source_version,
            "source_dataset_id": DATASET_ID,
            "source_file_name": filename,
            "source_version": source_version,
            "preprocessing_version": VERSION,
            "source_record_id": None,
            "source_record_id_status": "NOT_PROVIDED",
            "source_row_number": None,
            "source_row_number_status": "NOT_APPLICABLE",
        }

        def append(group, locator, status="PASS", **fields):
            key = f"{document_id}|{source_version}|{locator}"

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

            # 문서 메타데이터 및 정책 자료 유형 구분
            append(
                "metadata", "$document", "WARNING",
                **target,
                published_at_status=(
                    "VALID" if target["published_at"]
                    else "UNVERIFIED"
                ),
                normative_authority=False,
                policy_implementation_status=(
                    "UNVERIFIED"
                    if target["document_type"] == "policy_announcement"
                    else "NOT_APPLICABLE"
                ),
                page_count=len(doc),
                file_size=len(source_bytes),
                pdf_metadata=doc.metadata,
                table_of_contents=doc.get_toc(),
                extractor_version=pymupdf.VersionBind,
            )

            for page in doc:
                page_no = page.number + 1
                locator = f"page:{page_no}"

                text = page.get_text("text")
                images = page.get_image_info(xrefs=True)
                tables = page.find_tables().tables

                blocks = [
                    b for b in page.get_text("blocks", sort=True)
                    if b[6] == 0
                ]

                ocr_candidate = len(text.strip()) < 30
                review = {
                    "supplement_status": None,
                    "supplement_method": None,
                    "supplement_review_status": None,
                    "supplement_source_locator": None,
                    "supplement_title": None,
                    "supplement_rows": None,
                    **get_page_review(
                        filename, source_version, page_no
                    ),
                }

                warnings = []

                if ocr_candidate and review["ocr_required"] is not False:
                    warnings.append("LOW_TEXT_COUNT")

                if review["supplement_required"] is True:
                    warnings.append("SUPPLEMENT_REQUIRED")

                if images:
                    warnings.append("IMAGE_CONTENT_UNVERIFIED")

                if "\ufffd" in text:
                    warnings.append("REPLACEMENT_CHARACTER")

                if filename == "rental_contract_leaflet.pdf":
                    warnings.append("COMPLEX_LAYOUT_REVIEW_REQUIRED")

                # 페이지 정보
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
                    ocr_candidate=ocr_candidate,
                    quality_warnings=warnings,
                    **review,
                )

                # 텍스트 및 체크리스트 항목 후보
                for order, block in enumerate(blocks, 1):
                    raw_text = block[4]
                    clean_text = normalize(raw_text)

                    checklist_candidate = bool(
                        re.search(r"[□☐☑☒✓➊➋➌]", clean_text)
                    )

                    append(
                        "blocks",
                        f"{locator}/block:{block[5]}",
                        "WARNING" if (
                            not clean_text or "\ufffd" in clean_text
                        ) else "PASS",
                        page_number=page_no,
                        block_number=block[5],
                        block_order=order,
                        bbox=list(block[:4]),
                        raw_text=raw_text,
                        text=clean_text,
                        checklist_candidate=checklist_candidate,
                        extraction_method="native_text",
                    )

                # 표 구조 보존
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

                # 이미지 위치 및 원본 객체 참조 보존
                for order, image in enumerate(images, 1):
                    digest = image.get("digest")

                    append(
                        "images",
                        f"{locator}/image:{order}",
                        "WARNING",
                        page_number=page_no,
                        image_number=order,
                        image_xref=image.get("xref") or None,
                        image_digest=(
                            digest.hex() if digest else None
                        ),
                        bbox=list(image["bbox"]),
                        image_width=image["width"],
                        image_height=image["height"],
                        image_text=None,
                        image_text_status="UNVERIFIED",
                        ocr_candidate=ocr_candidate,
                        visual_review_required=True,
                    )

        print(f"DOCUMENT: PASS | {filename}")

    total = sum(len(rows) for rows in results.values())

    if total != len(keys):
        raise ValueError("Record count mismatch")

    OUTPUT.mkdir(parents=True, exist_ok=True)

    for group, rows in results.items():
        path = OUTPUT / f"rental_guideline_{group}_cleaned.jsonl"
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

    print("CHECKLIST CANDIDATES:", sum(
        r["checklist_candidate"]
        for r in results["blocks"]
    ))

    print("OCR CANDIDATES:", [
        (r["source_file_name"], r["page_number"])
        for r in results["pages"]
        if r["ocr_candidate"]
    ])

    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    main()