"""공식 PDF 전처리 테스트 (테스트 안에서 만든 합성 PDF만 사용)."""

import json
import tempfile
import unittest

import pymupdf

from data.preprocessing import preprocess_prevention_pdfs as pdfs
from data.preprocessing.prevention_living_common import SourceBundle, SourceFile, sha256_bytes


def make_pdf():
    """1쪽: 단면 본문(하단 쪽번호 07), 2쪽: 빈 페이지, 3쪽: 펼침면(좌 10 / 우 11)."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "Single page body text for testing purposes only", fontsize=11)
    page.insert_text((290, 820), "07", fontsize=9)
    doc.new_page(width=595, height=842)
    spread = doc.new_page(width=1190, height=842)
    spread.insert_text((640, 100), "Right half text block appears first in stream", fontsize=11)
    spread.insert_text((72, 300), "Left half text block should be read first", fontsize=11)
    spread.insert_text((40, 820), "10", fontsize=9)
    spread.insert_text((1140, 820), "11", fontsize=9)
    data = doc.tobytes()
    doc.close()
    return data


def bundle_for(data, documents=None):
    sha = sha256_bytes(data)
    path = f"files/seoul_jeonse_atoz_2025/{sha[:12]}_x.pdf"
    documents = documents or [
        {"doc_id": "seoul_jeonse_atoz_2025", "path": path, "sha256": sha, "title": "테스트",
         "published_date": "2025-09-24", "posted_date": "확인 필요", "collected_at": "2026-01-01T00:00:00+09:00",
         "license": "확인 필요"},
        {"doc_id": "hug_casebook_2024", "path": "files/old.pdf", "sha256": "0" * 64},
    ]
    return SourceBundle(
        [SourceFile(path, data, sha)],
        {"source_collection_type": "COLLECTOR_RUN", "collector_documents": documents},
    ), sha


class PdfTest(unittest.TestCase):
    def setUp(self):
        self.data = make_pdf()

    def test_groups_counts_and_scope(self):
        bundle, _ = bundle_for(self.data)
        outputs, rejected, results, stats, _ = pdfs.build(bundle, reviews={})

        self.assertEqual(rejected, [])
        self.assertEqual(results["document_count_reconciliation"]["counts"],
                         {"input": 2, "accepted": 1, "duplicate": 0, "rejected": 0, "out_of_scope": 1})
        self.assertEqual(results["page_completeness"]["status"], "PASS")
        pages = outputs["prevention_document_pages_cleaned.jsonl"]
        self.assertEqual([p["page_number"] for p in pages], [1, 2, 3])
        meta = outputs["prevention_document_metadata_cleaned.jsonl"][0]
        self.assertEqual(meta["page_count"], 3)
        self.assertEqual(meta["published_date"], "2025-09-24")
        self.assertIsNone(meta["posted_date"])
        self.assertEqual(meta["posted_date_status"], "UNVERIFIED")
        self.assertEqual(meta["license_status"], "UNCONFIRMED")
        self.assertFalse(meta["normative_authority"])
        self.assertEqual(meta["document_type"], "official_guide")

    def test_printed_labels_and_spread_reading_order(self):
        bundle, _ = bundle_for(self.data)
        outputs, *_ = pdfs.build(bundle, reviews={})
        pages = outputs["prevention_document_pages_cleaned.jsonl"]

        self.assertEqual(pages[0]["printed_page_labels"], [{"position": "single", "label": "07"}])
        self.assertEqual(pages[2]["layout"], "spread")
        self.assertEqual(pages[2]["printed_page_labels"],
                         [{"position": "left", "label": "10"}, {"position": "right", "label": "11"}])

        blocks = [b for b in outputs["prevention_document_blocks_cleaned.jsonl"] if b["page_number"] == 3]
        body = [b for b in blocks if not b["margin_block"]]
        self.assertEqual([b["spread_half"] for b in body], ["left", "right"])
        self.assertTrue(body[0]["text"].startswith("Left half"))

    def test_blank_page_and_ocr_status(self):
        bundle, sha = bundle_for(self.data)
        outputs, _, results, *_ = pdfs.build(bundle, reviews={})
        blank = outputs["prevention_document_pages_cleaned.jsonl"][1]
        self.assertIn("LOW_TEXT_COUNT", blank["quality_warnings"])
        self.assertEqual(blank["ocr_status"], "NOT_PERFORMED")
        self.assertEqual(results["text_extraction"]["status"], "FAIL")

        reviews = {"seoul_jeonse_atoz_2025": {"source_version": sha, "document": {}, "pages": {
            "2": {"page_type": "blank", "ocr_required": False, "visual_review_status": "REVIEWED"}}}}
        outputs, _, results, *_ = pdfs.build(bundle, reviews=reviews)
        blank = outputs["prevention_document_pages_cleaned.jsonl"][1]
        self.assertNotIn("LOW_TEXT_COUNT", blank["quality_warnings"])
        self.assertEqual(results["text_extraction"]["status"], "PASS")

    def test_review_ignored_when_source_version_changes(self):
        bundle, _ = bundle_for(self.data)
        reviews = {"seoul_jeonse_atoz_2025": {"source_version": "other", "document": {"license_status": "MARKED_IN_DOCUMENT"},
                                              "pages": {"2": {"page_type": "blank"}}}}
        outputs, *_ = pdfs.build(bundle, reviews=reviews)
        self.assertEqual(outputs["prevention_document_metadata_cleaned.jsonl"][0]["license_status"], "UNCONFIRMED")
        self.assertEqual(outputs["prevention_document_pages_cleaned.jsonl"][1]["visual_review_reason"],
                         "SOURCE_VERSION_CHANGED")

    def test_hash_mismatch_rejected(self):
        bundle, sha = bundle_for(self.data)
        bundle.info["collector_documents"][0]["sha256"] = "f" * 64
        outputs, rejected, results, *_ = pdfs.build(bundle, reviews={})
        self.assertEqual(rejected[0]["reason_code"], "PDF_FILE_MISSING_OR_HASH_MISMATCH")
        self.assertEqual(outputs["prevention_document_pages_cleaned.jsonl"], [])
        self.assertEqual(results["document_count_reconciliation"]["status"], "PASS")

    def test_record_ids_deterministic(self):
        bundle, _ = bundle_for(self.data)
        first, *_ = pdfs.build(bundle, reviews={})
        second, *_ = pdfs.build(bundle, reviews={})
        ids = lambda o: [r["record_id"] for rows in o.values() for r in rows]
        self.assertEqual(ids(first), ids(second))
        self.assertEqual(len(set(ids(first))), len(ids(first)))

    def test_review_file_is_valid(self):
        reviews = pdfs.load_reviews()
        self.assertEqual(set(reviews), set(pdfs.IN_SCOPE))
        for review in reviews.values():
            self.assertEqual(len(review["source_version"]), 64)


def two_document_bundle(data):
    sha = sha256_bytes(data)
    docs, files = [], []
    for doc_id in ("seoul_jeonse_atoz_2025", "hug_jeonse_casebook_2025"):
        path = f"files/{doc_id}/{sha[:12]}_x.pdf"
        docs.append({"doc_id": doc_id, "path": path, "sha256": sha, "published_date": "확인 필요"})
        files.append(SourceFile(path, data, sha))
    return SourceBundle(files, {"source_collection_type": "COLLECTOR_RUN", "collector_documents": docs,
                                "collector_source_id": "prevention_official_pdfs"})


class PdfCompletenessTest(unittest.TestCase):
    def test_zero_documents_fail(self):
        bundle = SourceBundle([], {"source_collection_type": "COLLECTOR_RUN", "collector_documents": [],
                                   "collector_source_id": "prevention_official_pdfs"})
        _, _, results, _, _ = pdfs.build(bundle, reviews={})
        self.assertEqual(results["document_count_reconciliation"]["status"], "PASS")
        self.assertEqual(results["pdf_required_documents"]["status"], "FAIL")

    def test_one_required_document_missing_fails_both_pass(self):
        bundle, _ = bundle_for(make_pdf())  # A to Z만 있음
        _, _, results, _, _ = pdfs.build(bundle, reviews={})
        self.assertEqual(results["pdf_required_documents"]["status"], "FAIL")

        _, _, results, _, _ = pdfs.build(two_document_bundle(make_pdf()), reviews={})
        self.assertEqual(results["pdf_required_documents"]["status"], "PASS")
        self.assertEqual(results["pdf_source_id"]["status"], "PASS")

    def test_restrictions_propagated_to_children(self):
        outputs, _, results, _, _ = pdfs.build(two_document_bundle(make_pdf()), reviews={})
        meta = {m["document_id"]: m for m in outputs["prevention_document_metadata_cleaned.jsonl"]}
        for group in ("pages", "blocks", "tables"):
            for row in outputs[f"prevention_document_{group}_cleaned.jsonl"]:
                parent = meta[row["document_id"]]
                self.assertEqual(row["parent_record_id"], parent["record_id"])
                self.assertEqual(row["service_use_status"], pdfs.SERVICE_USE_STATUS)
                self.assertEqual(row["license_status"], parent["license_status"])
                self.assertEqual(row["rag_promotion_status"], "NOT_PROMOTED")
        self.assertEqual(results["pdf_restriction_inherited"]["status"], "PASS")
        self.assertEqual(results["pdf_license_propagated"]["status"], "PASS")

    def test_pdf_text_pii_masked(self):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((72, 100), "Contact pdf.user@example.com or 010-4444-5555 for help", fontsize=11)
        data = doc.tobytes()
        outputs, _, results, _, _ = pdfs.build(two_document_bundle(data), reviews={})
        dumped = json.dumps(outputs, ensure_ascii=False)
        self.assertNotIn("pdf.user@example.com", dumped)
        self.assertNotIn("010-4444-5555", dumped)
        self.assertEqual(results["pdf_residual_pii"]["status"], "PASS")

    def test_atoz_license_review_kept_separate_from_permission(self):
        reviews = pdfs.load_reviews()
        atoz, hug = reviews["seoul_jeonse_atoz_2025"]["document"], reviews["hug_jeonse_casebook_2025"]["document"]
        self.assertEqual(atoz["license_type"], "KOGL_TYPE_4")
        self.assertEqual(atoz["service_use_permission_status"], "REVIEW_REQUIRED")
        self.assertEqual(hug["license_status"], "UNCONFIRMED")
        self.assertEqual(hug["service_use_permission_status"], "UNCONFIRMED")


if __name__ == "__main__":
    unittest.main()
