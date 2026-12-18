import json
import hashlib
import re
import unicodedata
from pathlib import Path
from datetime import datetime

import pymupdf

STORAGE = Path(__file__).resolve().parents[1] / "storage"

RAW = STORAGE / "raw" / "legal"
OUTPUT = STORAGE / "interim" / "legal"

DATASET_ID = "standard_contracts"
VERSION = "1.0.0"

BASE_URL = "https://www.moj.go.kr/bbs/moj/118"

TARGETS = {
    "standard_contract_20221121.pdf": "447218",
    "standard_contract_20230418.pdf": "452786",
    "standard_contract_20231006.pdf": "459550",
}

GROUPS = ("metadata", "pages", "blocks", "tables")


def normalize(text):
    return unicodedata.normalize("NFC", text).strip()


def form_candidates(page):
    candidates = []

    pattern = re.compile(
        r"[□☐☑☒]|_{2,}|(?<!\w)q(?=\s*[가-힣])"
    )

    for block in page.get_text("rawdict")["blocks"]:
        if block["type"] != 0:
            continue

        for line in block.get("lines", []):
            for span in line.get("spans", []):
                chars = span.get("chars", [])
                text = "".join(c["c"] for c in chars)

                for match in pattern.finditer(text):
                    selected = chars[match.start():match.end()]

                    rect = pymupdf.Rect(selected[0]["bbox"])

                    for char in selected[1:]:
                        rect |= pymupdf.Rect(char["bbox"])

                    candidates.append({
                        "candidate_type": (
                            "blank_input"
                            if match.group().startswith("_")
                            else "checkbox"
                        ),
                        "raw_text": match.group(),
                        "bbox": list(rect),
                        "font": span.get("font"),
                        "review_status": "UNVERIFIED",
                    })

    return candidates


def main():
    results = {group: [] for group in GROUPS}
    keys = set()

    for filename, source_id in TARGETS.items():
        path = RAW / filename
        source_bytes = path.read_bytes()
        source_version = hashlib.sha256(source_bytes).hexdigest()

        edition_date = datetime.strptime(
            path.stem.rsplit("_", 1)[-1],
            "%Y%m%d"
        ).date().isoformat()

        common = {
            "document_id": "standard_rental_contract",
            "document_version": source_version,
            "edition_label_date": edition_date,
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
            key = f"{source_version}|{locator}"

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
                "metadata", "$document", "WARNING",
                document_name="주택임대차표준계약서",
                document_type="standard_contract",
                source_provider="법무부",
                source_url=f"{BASE_URL}/{source_id}/download.do",
                edition_date_source="source_file_name",
                published_at=None,
                published_at_status="UNVERIFIED",
                page_count=len(doc),
                file_size=len(source_bytes),
                pdf_metadata=doc.metadata,
                extractor_version=pymupdf.VersionBind,
            )

            for page in doc:
                page_no = page.number + 1
                locator = f"page:{page_no}"

                text = page.get_text("text")
                tables = page.find_tables().tables
                widgets = list(page.widgets() or [])

                blocks = [
                    b for b in page.get_text("blocks", sort=True)
                    if b[6] == 0
                ]

                candidates = form_candidates(page)

                # 인쇄된 페이지 번호와 실제 페이지 번호 비교
                match = re.search(
                    r"(?m)^\s*-\s*(\d+)\s*/\s*(\d+)\s*-\s*$",
                    text
                )

                printed_page = (
                    int(match.group(1)) if match else None
                )
                printed_total = (
                    int(match.group(2)) if match else None
                )

                numbering_mismatch = bool(
                    match and (
                        printed_page != page_no
                        or printed_total != len(doc)
                    )
                )

                warnings = ["STATIC_LAYOUT_REVIEW_REQUIRED"]

                if numbering_mismatch:
                    warnings.append("PAGE_NUMBER_MISMATCH")

                if len(text.strip()) < 30:
                    warnings.append("LOW_TEXT_COUNT")

                if "\ufffd" in text:
                    warnings.append("REPLACEMENT_CHARACTER")

                if any(
                    unicodedata.category(c) == "Co"
                    for c in text
                ):
                    warnings.append("PRIVATE_USE_CHARACTER")

                # 실제 개인정보로 의심되는 번호 검출
                if re.search(r"\b\d{6}-[1-8]\d{6}\b", text):
                    raise ValueError(
                        f"Possible personal information: "
                        f"{filename}, page {page_no}"
                    )

                append(
                    "pages", locator, "WARNING",
                    page_number=page_no,
                    printed_page_number=printed_page,
                    printed_page_total=printed_total,
                    page_number_mismatch=numbering_mismatch,
                    page_width=page.rect.width,
                    page_height=page.rect.height,
                    rotation=page.rotation,
                    coordinate_unit="pt",
                    coordinate_system="pymupdf_unrotated",
                    character_count=len(text.strip()),
                    text_block_count=len(blocks),
                    table_count=len(tables),
                    drawing_count=len(page.get_drawings()),
                    form_field_count=len(widgets),
                    form_fields=[
                        {
                            "field_name": w.field_name,
                            "field_type": w.field_type_string,
                            "bbox": list(w.rect),
                        }
                        for w in widgets
                    ],
                    form_candidates=candidates,
                    form_candidate_count=len(candidates),
                    ocr_candidate=len(text.strip()) < 30,
                    quality_warnings=warnings,
                )

                # 원문 공백과 빈칸을 임의로 제거하지 않음
                for order, block in enumerate(blocks, 1):
                    append(
                        "blocks",
                        f"{locator}/block:{block[5]}",
                        "WARNING" if "\ufffd" in block[4] else "PASS",
                        page_number=page_no,
                        block_number=block[5],
                        block_order=order,
                        bbox=list(block[:4]),
                        raw_text=block[4],
                        text=normalize(block[4]),
                        extraction_method="native_text",
                    )

                # 표 및 빈 셀 구조 보존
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
        path = OUTPUT / f"standard_contract_{group}_cleaned.jsonl"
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

    print("FORM CANDIDATES:", sum(
        r["form_candidate_count"]
        for r in results["pages"]
    ))

    print("PAGE NUMBER MISMATCH:", sum(
        r["page_number_mismatch"]
        for r in results["pages"]
    ))

    print(f"OUTPUT: {OUTPUT}")


if __name__ == "__main__":
    main()