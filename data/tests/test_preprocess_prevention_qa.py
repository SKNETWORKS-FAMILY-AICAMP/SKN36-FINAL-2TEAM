"""백문백답 전처리 테스트 (합성 데이터만 사용)."""

import json
import tempfile
import unittest
from pathlib import Path

from data.preprocessing import preprocess_prevention_qa as qa
from data.preprocessing.prevention_living_common import SourceBundle, SourceFile, open_source, sha256_bytes


def item(seq, **extra):
    return {
        "onhunqueSeq": seq, "onhunqnaAstSeq": "84", "onhunqnaAstNm": "부동산/임대차",
        "onhunqueCatNm": "전세사기 피해자 지원", "onhunqueSubjNm": "주제",
        "onhunqueCts": "질문입니까?", "onhunansCts": "<p>답변</p><p>둘째</p>",
        "onhunansServiceDt": "2024-10-31 16:49:34.0", "webTitleLink": "", "onhunqueRecomCnt": "",
        **extra,
    }


def payload(items, total=None):
    return {"response": {"body": {"totalCount": len(items) if total is None else total, "items": {"item": items}}}}


class QaTest(unittest.TestCase):
    def test_legacy_file_name_request_param(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "백문백답_459_전세사기피해자지원.json"
            path.write_text(json.dumps(payload([item("1"), item("2"), item("1")]), ensure_ascii=False), encoding="utf-8")
            outputs, _, results, stats, _ = qa.build(open_source(tmp, legacy=True))

        records = outputs["lifelaw_qa_cleaned.jsonl"]
        self.assertEqual(len(records), 2)
        self.assertEqual(results["qa_count_reconciliation"]["counts"]["duplicate"], 1)
        # totalCount는 중복 포함 원천 항목 수(3)와 대조한다
        self.assertEqual(results["qa_source_total_count"]["status"], "PASS")
        record = records[0]
        self.assertEqual(record["request_sub_category_seq"], "459")
        self.assertEqual(record["request_sub_category_seq_source"], "LEGACY_FILE_NAME")
        self.assertEqual(record["answer_service_datetime"], "2024-10-31T16:49:34.000")
        self.assertEqual(record["answer_service_timezone_status"], "NOT_PROVIDED_NO_TIMEZONE_ASSIGNED")
        self.assertEqual(record["answer_text"], "답변\n둘째")
        self.assertEqual(record["question_text"], "질문입니까?")
        self.assertIn("webTitleLink", record["empty_other_source_fields"])

    def test_collector_request_param(self):
        data = json.dumps(payload([item("1")])).encode("utf-8")
        bundle = SourceBundle(
            [SourceFile("runs/r1/84/sub_459.json", data, sha256_bytes(data))],
            {"source_collection_type": "COLLECTOR_RUN",
             "collector_request": {"params": {"onhunqnaAstSeq": "84", "onhunqueAstSeq": "459"}}},
        )
        outputs, _, results, _, _ = qa.build(bundle)
        record = outputs["lifelaw_qa_cleaned.jsonl"][0]
        self.assertEqual(record["request_sub_category_seq_source"], "COLLECTOR_MANIFEST_REQUEST")
        self.assertEqual(record["request_category_ast_seq"], "84")
        self.assertEqual(results["qa_source_total_count"]["status"], "PASS")

        bundle.info["collector_request"]["params"]["onhunqueAstSeq"] = "460"
        with self.assertRaises(ValueError):
            qa.build(bundle)

    def test_local_datetime(self):
        self.assertEqual(qa.local_datetime("2024-01-02 03:04:05.123456"), "2024-01-02T03:04:05.123")
        self.assertIsNone(qa.local_datetime("2024/01/02"))


class QaCompletenessAndPiiTest(unittest.TestCase):
    def build_legacy(self, name, items, total=None):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, name).write_text(json.dumps(payload(items, total), ensure_ascii=False), encoding="utf-8")
            return qa.build(open_source(tmp, legacy=True))

    def test_fake_email_masked_everywhere(self):
        """GPT 재현 사례: 탐지 1건인데 answer_text에 남던 문제."""
        rec = item("1", onhunansCts="<p>문의: fake.user@example.com</p>", onhunqueSubjNm="연락 010-2222-3333",
                   webTitleLink="https://x/?m=help@example.org")
        outputs, _, results, _, _ = self.build_legacy("백문백답_459_x.json", [rec])
        record = outputs["lifelaw_qa_cleaned.jsonl"][0]
        dumped = json.dumps(record, ensure_ascii=False)
        for raw in ("fake.user@example.com", "010-2222-3333", "help@example.org"):
            self.assertNotIn(raw, dumped)
        self.assertEqual(record["pii_residual_count"], 0)
        self.assertEqual(record["pii_detected_counts"]["EMAIL"], 3)  # answer_html, answer_text, 기타 필드
        self.assertEqual(results["qa_residual_pii"]["status"], "PASS")

    def test_request_category_checked(self):
        _, _, results, _, _ = self.build_legacy("백문백답_459_x.json", [item("1")])
        self.assertEqual(results["qa_request_category"]["status"], "PASS")
        self.assertEqual(qa.expected_request(), ("84", "459"))

        _, _, results, _, _ = self.build_legacy("백문백답_460_x.json", [item("1")])
        self.assertEqual(results["qa_request_category"]["status"], "FAIL")

        _, _, results, _, _ = self.build_legacy("백문백답_459_x.json", [item("1", onhunqnaAstSeq="85")])
        self.assertEqual(results["qa_request_category"]["status"], "FAIL")

    def test_official_zero_and_missing_file_distinguished(self):
        _, _, results, _, _ = self.build_legacy("백문백답_459_x.json", [], total=0)
        self.assertEqual(results["qa_required_input"]["input_status"], "OFFICIAL_ZERO")
        self.assertEqual(results["qa_required_input"]["status"], "FAIL")

        _, _, results, _, _ = self.build_legacy("other.json", [item("1")])
        self.assertEqual(results["qa_required_input"]["input_status"], "INPUT_MISSING")
        self.assertEqual(results["qa_input_file_found"]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
