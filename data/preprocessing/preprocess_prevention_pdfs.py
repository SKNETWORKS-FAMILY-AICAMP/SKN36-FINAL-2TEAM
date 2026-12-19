"""피해예방 공식 PDF 전처리 (WBS-045, Issue #80).

입력: 수집기 PDF 경로(raw/legal/prevention_cases/pdfs, latest_success.json 또는 runs/{run_id})
      발행일·게시일·수집일·출처 정보는 수집 manifest의 documents 항목을 사용한다.
출력 (팀 preprocess_rental_documents.py와 같은 4개 그룹):
- prevention_document_metadata_cleaned.jsonl  문서 1건 = 1레코드
- prevention_document_pages_cleaned.jsonl     PDF 페이지 1쪽 = 1레코드
- prevention_document_blocks_cleaned.jsonl    텍스트 블록 (읽기 순서)
- prevention_document_tables_cleaned.jsonl    자동 탐지된 표 후보 (셀 대조 미검증)

원칙
- 페이지 수는 PyMuPDF로 센 실제 값. PDF 쪽번호(page_number)와 인쇄 쪽번호(printed_page_labels)를 구분한다.
- 펼침면(가로 폭이 세로보다 큰 페이지)은 좌우 절반으로 나눠 읽기 순서를 정한다.
- 표는 find_tables 자동 탐지 결과만 기록한다 (extraction_status=AUTO_DETECTED_UNVERIFIED).
- OCR은 수행하지 않는다. OCR이 필요한 페이지는 사유와 함께 ocr_status=NOT_PERFORMED로 기록한다.
- 발행일·게시일·수집일을 구분하고, 확인하지 못한 값은 NULL + UNVERIFIED로 둔다.
- 시각 검토 기록은 prevention_pdf_page_reviews.json (팀원 pdf_page_reviews.json은 수정하지 않음).
"""

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

import pymupdf

from data.preprocessing.prevention_living_common import (
    check_result,
    inherit_restrictions,
    protect_records,
    reconcile,
    residual_pii_check,
    restriction_check,
    sha256_bytes,
    source_id_check,
    tracking,
)

DATASET_ID = "prevention_official_pdfs"
VERSION = "1.2.0"
REVIEW_PATH = Path(__file__).with_name("prevention_pdf_page_reviews.json")

# 이번 전처리 대상 판본 (2025 A to Z 원본, 2025 HUG 사례집). 그 외 문서는 OUT_OF_SCOPE.
IN_SCOPE = {
    "seoul_jeonse_atoz_2025": {
        "document_type": "official_guide",
        "document_type_note": "지자체 발간 안내서 (법령 아님)",
    },
    "hug_jeonse_casebook_2025": {
        "document_type": "counseling_casebook",
        "document_type_note": "HUG 상담 사례집 (법령·공식 지침 아님). 팀 법적 권위 분류에 없는 유형",
    },
}

# 문서 이용조건 확인과 서비스 이용 허용은 다른 단계다.
# 표시가 확인된 문서도 서비스 활용·가공 허용 범위를 확인하기 전까지 RAG·서비스로 승격하지 않는다.
SERVICE_USE_STATUS = "BLOCKED_PENDING_LICENSE_AND_PII_REVIEW"
LICENSE_FIELDS = (
    "license_status", "license_type", "service_use_permission_status", "rag_promotion_status",
)

UNVERIFIED_VALUES = {None, "", "확인 필요"}
PAGE_NUMBER = re.compile(r"\d{1,3}")
PRIVATE_USE = re.compile(r"[-]")

DESCRIPTIONS = {
    "document_id": "수집기 doc_id",
    "document_version": "PDF 파일 SHA256",
    "document_type": "문서 유형 (official_guide, counseling_casebook)",
    "normative_authority": "법적 규범 문서 여부 (두 문서 모두 False)",
    "published_date": "자료 자체의 발행일 (확인 못 하면 NULL)",
    "published_at": "published_date와 같은 값 (팀 문서 metadata 필드명 호환)",
    "source_url": "PDF 직접 다운로드 주소 (팀 문서 metadata 필드명 호환, download_url과 같음)",
    "posted_date": "공식 게시글 게시일 (확인 못 하면 NULL)",
    "collected_at": "수집 시각 (수집 manifest)",
    "license_status": "이용조건 확인 상태 (MARKED_IN_DOCUMENT, UNCONFIRMED)",
    "page_number": "PDF 쪽번호 (1부터)",
    "printed_page_labels": "페이지 안 인쇄 쪽번호 (펼침면은 좌/우 각각, 탐지 못 하면 NULL)",
    "layout": "single 또는 spread (펼침면)",
    "spread_half": "펼침면 블록의 위치 (left, right). 단면은 single",
    "reading_order_method": "읽기 순서 결정 방법",
    "ocr_status": "OCR 수행 여부 (항상 NOT_PERFORMED)",
    "ocr_required_reason": "OCR이 필요한 사유 (시각 검토 기록)",
    "extraction_status": "표 추출 상태 (자동 탐지, 셀 대조 미검증)",
    "private_use_char_count": "사용자 정의 영역 문자 수 (아이콘 글리프 등)",
}


def load_reviews(path=REVIEW_PATH):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_")}


def normalize(text):
    return unicodedata.normalize("NFC", text).strip()


def verified(value):
    return None if value in UNVERIFIED_VALUES else value


def page_review(reviews, doc_id, source_version, page_number):
    default = {
        "page_type": None,
        "ocr_required": None,
        "supplement_required": None,
        "visual_review_status": "UNVERIFIED",
        "visual_review_reason": None,
    }
    document = reviews.get(doc_id)

    if not document:
        return default
    if document["source_version"] != source_version:
        return {**default, "visual_review_reason": "SOURCE_VERSION_CHANGED"}

    return {**default, **document["pages"].get(str(page_number), {})}


def is_spread(page):
    return page.rect.width > page.rect.height * 1.2


def half_of(bbox, page):
    if not is_spread(page):
        return "single"
    return "left" if (bbox[0] + bbox[2]) / 2 < page.rect.width / 2 else "right"


def printed_labels(page):
    """상·하단 여백의 숫자만 있는 단어를 인쇄 쪽번호로 본다 (펼침면은 좌/우 각각)."""
    height = page.rect.height
    labels = {}

    for word in page.get_text("words"):
        if PAGE_NUMBER.fullmatch(word[4]) and (word[1] > height * 0.9 or word[3] < height * 0.08):
            labels.setdefault(half_of(word[:4], page), word[4])

    halves = ("left", "right") if is_spread(page) else ("single",)
    return [{"position": h, "label": labels.get(h)} for h in halves]


def ordered_blocks(page):
    """텍스트 블록과 읽기 순서. 펼침면은 왼쪽 절반 → 오른쪽 절반, 각 절반 안에서 위→아래·왼→오른."""
    blocks = [b for b in page.get_text("blocks") if b[6] == 0]

    if is_spread(page):
        rank = {"left": 0, "right": 1}
        blocks.sort(key=lambda b: (rank[half_of(b[:4], page)], round(b[1], 1), round(b[0], 1)))
        return blocks, "SPREAD_HALF_SPLIT_THEN_TOP_LEFT"

    return [b for b in page.get_text("blocks", sort=True) if b[6] == 0], "PYMUPDF_SORT"


def build(bundle, reviews=None):
    reviews = load_reviews() if reviews is None else reviews
    documents = bundle.info.get("collector_documents") or []
    files = {f.name: f for f in bundle.files}

    groups = {g: [] for g in ("metadata", "pages", "blocks", "tables")}
    counts = Counter()
    rejected, used = [], []
    page_stats = []
    seen = set()

    for document in documents:
        counts["input"] += 1
        doc_id = document.get("doc_id")

        if doc_id not in IN_SCOPE:
            counts["out_of_scope"] += 1
            continue
        if doc_id in seen:
            counts["duplicate"] += 1
            continue
        seen.add(doc_id)

        file = files.get(document.get("path"))
        if file is None or file.sha256 != document.get("sha256") or sha256_bytes(file.data) != file.sha256:
            counts["rejected"] += 1
            rejected.append({
                "source_dataset_id": DATASET_ID,
                "source_file_name": document.get("path"),
                "source_version": document.get("sha256"),
                "source_locator": "$document",
                "source_record_id": doc_id,
                "reason_code": "PDF_FILE_MISSING_OR_HASH_MISMATCH",
                "preprocessing_version": VERSION,
            })
            continue

        used.append(file)
        stats = build_document(document, file, reviews, groups, bundle.info["source_collection_type"])
        page_stats.append(stats)
        counts["accepted"] += 1

    groups = apply_restrictions(groups)
    results = validate(groups, counts, page_stats)
    results.update(completeness(bundle, documents, groups))
    stats = {
        "documents": page_stats,
        "input_document_count": counts["input"],
        "out_of_scope_documents": [
            d.get("doc_id") for d in documents if d.get("doc_id") not in IN_SCOPE
        ],
        "output_record_counts": {g: len(rows) for g, rows in groups.items()},
        "extractor_version": pymupdf.VersionBind,
    }

    return {
        f"prevention_document_{group}_cleaned.jsonl": rows for group, rows in groups.items()
    }, rejected, results, stats, used


def build_document(document, file, reviews, groups, collection_type):
    doc_id = document["doc_id"]
    version = file.sha256
    review = reviews.get(doc_id) if (reviews.get(doc_id) or {}).get("source_version") == version else None
    doc_review = (review or {}).get("document", {})
    target = IN_SCOPE[doc_id]

    def append(group, locator, warnings=(), **fields):
        groups[group].append({
            **tracking(
                DATASET_ID, VERSION,
                record_key=(doc_id, version, locator),
                source_record_id=doc_id,
                source_file=file,
                locator=locator,
                warnings=warnings,
            ),
            "source_collection_type": collection_type,
            "document_id": doc_id,
            "document_version": version,
            **fields,
        })

    stats = {"document_id": doc_id, "pages": 0, "blocks": 0, "tables": 0, "images": 0,
             "blank_pages": [], "ocr_required_pages": [], "spread_pages": 0,
             "low_text_unreviewed_pages": [], "replacement_char_pages": [], "private_use_char_pages": [],
             "pages_without_printed_label": []}

    with pymupdf.open(stream=file.data, filetype="pdf") as doc:
        if doc.is_encrypted or len(doc) == 0:
            raise ValueError(f"PDF를 열 수 없음: {doc_id}")

        published = verified(document.get("published_date"))
        posted = verified(document.get("posted_date"))
        meta_warnings = []
        if published is None:
            meta_warnings.append("PUBLISHED_DATE_UNVERIFIED")
        if posted is None:
            meta_warnings.append("POSTED_DATE_UNVERIFIED")
        if doc_review.get("license_status", "UNCONFIRMED") != "MARKED_IN_DOCUMENT":
            meta_warnings.append("LICENSE_UNCONFIRMED")
        if review is None:
            meta_warnings.append("VISUAL_REVIEW_MISSING")

        append(
            "metadata", "$document", meta_warnings,
            document_name=document.get("title"),
            document_type=target["document_type"],
            document_type_note=target["document_type_note"],
            normative_authority=False,
            provider=document.get("provider"),
            edition=document.get("edition"),
            published_date=published,
            published_date_status="VERIFIED" if published else "UNVERIFIED",
            published_date_evidence=doc_review.get("published_date_evidence"),
            posted_date=posted,
            posted_date_status="VERIFIED" if posted else "UNVERIFIED",
            collected_at=document.get("collected_at"),
            first_collected_at=document.get("first_collected_at"),
            post_url=document.get("post_url"),
            download_url=document.get("download_url"),
            # 팀 문서 metadata 필드명과의 호환용 (rental_documents: source_url, published_at)
            source_url=document.get("download_url"),
            published_at=published,
            effective_from=None,
            effective_to=None,
            effective_to_status="NOT_APPLICABLE",
            original_filename=document.get("original_filename"),
            license_collector_value=document.get("license"),
            license_status=doc_review.get("license_status", "UNCONFIRMED"),
            license_type=doc_review.get("license_type"),
            license_marking=doc_review.get("license_marking"),
            license_terms_url=doc_review.get("license_terms_url"),
            license_conditions=doc_review.get("license_conditions") or [],
            license_evidence=doc_review.get("license_evidence"),
            service_use_permission_status=doc_review.get("service_use_permission_status", "UNCONFIRMED"),
            service_use_permission_note=doc_review.get("service_use_permission_note"),
            rag_promotion_status="NOT_PROMOTED",
            copyright_statement=doc_review.get("copyright_statement"),
            usage_notice=doc_review.get("usage_notice"),
            layout_note=doc_review.get("layout_note") or doc_review.get("printed_page_offset_note"),
            page_count=len(doc),
            file_size=len(file.data),
            pdf_metadata={k: v for k, v in (doc.metadata or {}).items() if v},
            table_of_contents=doc.get_toc(),
            extractor_version=pymupdf.VersionBind,
        )

        for page in doc:
            page_no = page.number + 1
            locator = f"page:{page_no}"
            text = page.get_text("text")
            chars = len(text.strip())
            images = page.get_image_info()
            tables = page.find_tables().tables
            blocks, order_method = ordered_blocks(page)
            labels = printed_labels(page)
            p_review = page_review(reviews, doc_id, version, page_no)
            broken = text.count("�")
            private = len(PRIVATE_USE.findall(text))
            spread = is_spread(page)

            warnings = []
            low_text = chars < 30
            if low_text and p_review["page_type"] != "blank" and p_review["ocr_required"] is not False:
                warnings.append("LOW_TEXT_COUNT")
                stats["low_text_unreviewed_pages"].append(page_no)
            if p_review["ocr_required"] is True:
                warnings.append("OCR_REQUIRED_NOT_PERFORMED")
                stats["ocr_required_pages"].append(page_no)
            if p_review["supplement_required"] is True:
                warnings.append("SUPPLEMENT_REQUIRED")
            if images and p_review["visual_review_status"] != "REVIEWED":
                warnings.append("IMAGE_CONTENT_UNVERIFIED")
            if broken:
                warnings.append("REPLACEMENT_CHARACTER")
                stats["replacement_char_pages"].append(page_no)
            if private:
                warnings.append("PRIVATE_USE_CHARACTER")
                stats["private_use_char_pages"].append(page_no)
            if tables:
                warnings.append("TABLE_EXTRACTION_UNVERIFIED")
            if p_review["page_type"] == "blank":
                stats["blank_pages"].append(page_no)
            if all(l["label"] is None for l in labels):
                stats["pages_without_printed_label"].append(page_no)

            append(
                "pages", locator, warnings,
                page_number=page_no,
                printed_page_labels=labels,
                layout="spread" if spread else "single",
                page_width=page.rect.width,
                page_height=page.rect.height,
                rotation=page.rotation,
                coordinate_unit="pt",
                coordinate_system="pymupdf_unrotated",
                character_count=chars,
                text_block_count=len(blocks),
                table_count=len(tables),
                image_count=len(images),
                image_locations=[
                    {"bbox": [round(v, 2) for v in img["bbox"]], "width": img["width"], "height": img["height"],
                     "spread_half": half_of(img["bbox"], page)}
                    for img in images
                ],
                replacement_char_count=broken,
                private_use_char_count=private,
                reading_order_method=order_method,
                ocr_candidate=low_text,
                ocr_status="NOT_PERFORMED",
                ocr_required_reason=p_review["visual_review_reason"] if p_review["ocr_required"] else None,
                **p_review,
            )

            for order, block in enumerate(blocks, 1):
                raw = block[4]
                clean = normalize(raw)
                block_warnings = []
                if not clean:
                    block_warnings.append("EMPTY_BLOCK")
                if "�" in clean:
                    block_warnings.append("REPLACEMENT_CHARACTER")
                if PRIVATE_USE.search(clean):
                    block_warnings.append("PRIVATE_USE_CHARACTER")
                margin = block[1] < page.rect.height * 0.08 or block[3] > page.rect.height * 0.92
                append(
                    "blocks", f"{locator}/block:{block[5]}", block_warnings,
                    page_number=page_no,
                    block_number=block[5],
                    block_order=order,
                    spread_half=half_of(block[:4], page),
                    bbox=[round(v, 2) for v in block[:4]],
                    raw_text=raw,
                    text=clean,
                    margin_block=margin,
                    extraction_method="native_text",
                )

            for order, table in enumerate(tables, 1):
                append(
                    "tables", f"{locator}/table:{order}", ["TABLE_EXTRACTION_UNVERIFIED"],
                    page_number=page_no,
                    table_number=order,
                    spread_half=half_of(table.bbox, page),
                    bbox=[round(v, 2) for v in table.bbox],
                    row_count=table.row_count,
                    column_count=table.col_count,
                    cells=table.extract(),
                    cell_bboxes=[[list(c) if c else None for c in row.cells] for row in table.rows],
                    extraction_method="pymupdf_find_tables",
                    extraction_status="AUTO_DETECTED_UNVERIFIED",
                )

            stats["pages"] += 1
            stats["blocks"] += len(blocks)
            stats["tables"] += len(tables)
            stats["images"] += len(images)
            stats["spread_pages"] += int(spread)

        stats["page_count_pdf"] = len(doc)

    return stats


def apply_restrictions(groups):
    """개인정보 마스킹 후, 문서 metadata의 이용조건·이용 제한 상태를 pages/blocks/tables에 전파한다."""
    metadata = protect_records(groups["metadata"])
    for meta in metadata:
        meta["service_use_status"] = SERVICE_USE_STATUS
    index = {m["document_id"]: m for m in metadata}

    out = {"metadata": metadata}
    for group, texts in (("pages", ()), ("blocks", ("text",)), ("tables", ())):
        rows = []
        for row in protect_records(groups[group], texts):
            meta = index[row["document_id"]]
            row = inherit_restrictions(row, meta)
            row["document_record_id"] = meta["record_id"]
            for key in LICENSE_FIELDS:
                row[key] = meta[key]
            rows.append(row)
        out[group] = rows
    return out


def completeness(bundle, documents, groups):
    """필수 원천 완전성: 입력 문서 존재, 대상 문서 2종 존재·해시 일치, source_id, 이용 제한 전파."""
    accepted = {m["document_id"] for m in groups["metadata"]}
    missing = sorted(set(IN_SCOPE) - accepted)
    children = groups["pages"] + groups["blocks"] + groups["tables"]
    return {
        "pdf_required_documents": {
            **check_result({
                "no_input_documents": [] if documents else ["INPUT_MISSING"],
                "required_document_missing_or_hash_mismatch": missing,
            }, len(documents)),
            "required_document_ids": sorted(IN_SCOPE),
        },
        "pdf_source_id": source_id_check(bundle, DATASET_ID),
        "pdf_restriction_inherited": restriction_check(children, groups["metadata"]),
        "pdf_license_propagated": check_result({
            "license_fields_missing": sum(1 for r in children if any(k not in r for k in LICENSE_FIELDS)),
            "service_use_not_blocked": sum(
                1 for r in groups["metadata"] + children if r.get("service_use_status") != SERVICE_USE_STATUS
            ),
        }, len(children)),
        "pdf_residual_pii": residual_pii_check(groups["metadata"] + children),
    }


def validate(groups, counts, page_stats):
    results = {
        "document_count_reconciliation": reconcile(
            "documents", input=counts["input"], accepted=counts["accepted"], duplicate=counts["duplicate"],
            rejected=counts["rejected"], out_of_scope=counts["out_of_scope"],
        ),
    }

    missing, mismatched = [], []
    for stats in page_stats:
        numbers = sorted(
            r["page_number"] for r in groups["pages"] if r["document_id"] == stats["document_id"]
        )
        if numbers != list(range(1, stats["page_count_pdf"] + 1)):
            missing.append(stats["document_id"])
        if stats["pages"] != stats["page_count_pdf"]:
            mismatched.append(stats["document_id"])

    results["page_completeness"] = check_result(
        {"missing_pages": missing, "page_count_mismatch": mismatched}, len(groups["pages"])
    )
    results["text_extraction"] = check_result({
        "low_text_pages_without_review": [
            f"{s['document_id']}:{p}" for s in page_stats for p in s["low_text_unreviewed_pages"]
        ],
        "replacement_character_pages": [
            f"{s['document_id']}:{p}" for s in page_stats for p in s["replacement_char_pages"]
        ],
    }, len(groups["pages"]))
    results["record_keys_unique"] = check_result({
        "duplicate_record_id": sum(
            n - 1 for n in Counter(r["record_id"] for rows in groups.values() for r in rows).values() if n > 1
        ),
    }, sum(len(rows) for rows in groups.values()))
    return results
