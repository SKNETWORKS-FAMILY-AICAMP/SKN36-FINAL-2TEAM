"""판례 전처리 + 실행 격리 저장 공통 함수 테스트 (합성 데이터만 사용)."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from data.common.manifest import LATEST_SUCCESS, load_latest_success, publish_latest_success, read_json, verify_files
from data.preprocessing import preprocess_prevention_precedents as prec
from data.preprocessing.prevention_living_common import (
    LEGACY_POINTER,
    finalize_run,
    load_pointer,
    protect_record,
    html_to_text,
    open_source,
    pii_fields,
    scan_pii,
    sha256_bytes,
)

LIST_DIR = "snap/판례/목록"
DETAIL_DIR = "snap/판례/본문"


def list_item(serial, row_id, **extra):
    return {
        "id": str(row_id),
        "판례일련번호": serial,
        "사건명": f"사건 {serial}",
        "사건번호": "2020다1234",
        "법원명": "대법원",
        "법원종류코드": "400201",
        "선고일자": "2021.03.04",
        "사건종류명": "민사",
        "판결유형": "판결",
        "선고": "선고",
        "데이터출처명": "대법원",
        "판례상세링크": f"/DRF/lawService.do?OC=REMOVED&target=prec&ID={serial}&type=HTML&mobileYn=",
        **extra,
    }


def detail(serial, **extra):
    body = {
        "판례정보일련번호": serial,
        "사건명": f"사건 {serial}",
        "사건번호": "2020다1234",
        "법원명": "대법원",
        "법원종류코드": "400201",
        "선고일자": "20210304",
        "사건종류명": "민사",
        "사건종류코드": "400101",
        "판결유형": "판결",
        "선고": "선고",
        "판시사항": "[1] 대항력 요건<br/>[2] 우선변제",
        "판결요지": "",
        "참조조문": "주택임대차보호법 제3조 제1항<br/>민법 제618조",
        "참조판례": "",
        "판례내용": "【원    고】 원고 1<br/>【주    문】<br/>상고를 기각한다.<br/>【이    유】<br/>이유 본문 &amp; 설명",
        **extra,
    }
    return {"PrecService": body}


def write_snapshot(root, items, details, total=None):
    root = Path(root)
    pages = [items[i:i + 2] for i in range(0, len(items), 2)] + [[]]
    for number, page in enumerate(pages, 1):
        payload = {"PrecSearch": {"page": str(number), "target": "prec", "totalCnt": str(total or len(items)), "section": "lawNm"}}
        if page:
            payload["PrecSearch"]["prec"] = page
        path = root / LIST_DIR / f"list_주택임대차보호법_p{number}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    for serial, payload in details.items():
        path = root / DETAIL_DIR / f"{serial}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return root


class ValueConversionTest(unittest.TestCase):
    def test_normalize_date(self):
        self.assertEqual(prec.normalize_date("20210304"), "2021-03-04")
        self.assertEqual(prec.normalize_date("2021.03.04"), "2021-03-04")
        self.assertIsNone(prec.normalize_date("20210231"))
        self.assertIsNone(prec.normalize_date(""))

    def test_remove_secret_params_plain_encoded_nested(self):
        link, removed = prec.remove_secret_params("/DRF/lawService.do?OC=abc&target=prec&ID=1")
        self.assertTrue(removed)
        self.assertNotIn("OC", link)
        self.assertIn("ID=1", link)

        nested = "/go?returnUrl=" + "%2FDRF%2FlawService.do%3FOC%3Dabc%26ID%3D2"
        link, removed = prec.remove_secret_params(nested)
        self.assertTrue(removed)
        self.assertNotIn("abc", link)

        link, removed = prec.remove_secret_params("/DRF/lawService.do?target=prec&ID=3")
        self.assertFalse(removed)

    def test_html_to_text_keeps_line_breaks(self):
        self.assertEqual(html_to_text("가<br/>나 &amp; 다<br>"), "가\n나 & 다")
        self.assertIsNone(html_to_text("<br/>"))

    def test_split_sections_offsets(self):
        text = "머리말\n【주    문】\n기각\n【이 유】\n본문"
        sections = prec.split_sections(text)
        self.assertEqual([s["section_label"] for s in sections], ["$preamble", "주문", "이유"])
        for s in sections:
            self.assertEqual(text[s["char_start"]:s["char_end"]], s["text"])

    def test_reference_lines_mechanical_split(self):
        self.assertEqual(
            prec.reference_lines("법 제3조,제4조<br/>민법 제618조"),
            ["법 제3조,제4조", "민법 제618조"],
        )


class PiiTest(unittest.TestCase):
    def test_confirmed_patterns_masked_candidates_counted_only(self):
        result = scan_pii("연락처 010-1234-5678, 원고 홍길동은 주장")
        self.assertEqual(result["confirmed"], {"MOBILE_PHONE": 1})
        self.assertEqual(result["candidate_count"], 1)

        fields, warnings = pii_fields(["원고 홍길동은 주장"])
        self.assertNotIn("홍길동", json.dumps(fields, ensure_ascii=False))
        self.assertEqual(fields["service_use_status"], "BLOCKED_PENDING_PII_REVIEW")
        self.assertIn("PII_CANDIDATE_REVIEW_REQUIRED", warnings)

    def test_anonymized_and_company_not_candidates(self):
        self.assertEqual(scan_pii("원고 1, 피고 주식회사 ○○, 소외 2")["candidate_count"], 0)


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, items, details, total=None):
        write_snapshot(self.root / "src", items, details, total)
        return prec.build(open_source(self.root / "src", legacy=True))

    def test_counts_duplicates_and_rejects(self):
        items = [list_item("100", 1), list_item("200", 2), list_item("100", 3), list_item("300", 4)]
        outputs, rejected, results, stats, _ = self.build(
            items, {"100": detail("100"), "200": detail("999")}
        )
        records = outputs["precedent_records_cleaned.jsonl"]
        counts = results["precedent_count_reconciliation"]["counts"]

        self.assertEqual(counts, {"input": 4, "accepted": 1, "duplicate": 1, "rejected": 2, "out_of_scope": 0})
        self.assertEqual(results["precedent_count_reconciliation"]["status"], "PASS")
        self.assertEqual({r["reason_code"] for r in rejected}, {"MISSING_DETAIL", "DETAIL_ID_MISMATCH"})
        self.assertEqual(records[0]["source_collection_type"], "LEGACY_SNAPSHOT")

    def test_record_fields(self):
        outputs, _, results, _, _ = self.build([list_item("100", 1)], {"100": detail("100")})
        record = outputs["precedent_records_cleaned.jsonl"][0]

        self.assertEqual(record["decision_date"], "2021-03-04")
        self.assertEqual(record["holding_text"], "[1] 대항력 요건\n[2] 우선변제")
        self.assertIn("<br/>", record["holding_html"])
        self.assertIsNone(record["summary_html"])
        self.assertEqual(record["reference_articles_lines"], ["주택임대차보호법 제3조 제1항", "민법 제618조"])
        self.assertNotIn("OC=", record["detail_link_path"])
        self.assertTrue(record["detail_link_secret_param_removed"])
        self.assertEqual(record["court_name_standardization_status"], "NOT_STANDARDIZED_NO_OFFICIAL_MAPPING")
        self.assertEqual(results["section_offsets"]["status"], "PASS")
        labels = [s["section_label"] for s in outputs["precedent_text_sections_cleaned.jsonl"]]
        self.assertEqual(labels, ["원고", "주문", "이유"])

    def test_record_id_independent_of_list_position(self):
        first, *_ = self.build([list_item("100", 1), list_item("200", 2)], {"100": detail("100"), "200": detail("200")})
        self.tmp.cleanup()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        second, *_ = self.build([list_item("200", 1), list_item("100", 2)], {"100": detail("100"), "200": detail("200")})

        ids = lambda o: {r["precedent_serial_number"]: r["record_id"] for r in o["precedent_records_cleaned.jsonl"]}
        self.assertEqual(ids(first), ids(second))
        self.assertEqual(ids(first)["100"], prec.record_id_for("100"))

    def test_total_count_mismatch_fails(self):
        _, _, results, _, _ = self.build([list_item("100", 1)], {"100": detail("100")}, total=5)
        self.assertEqual(results["list_total_count"]["status"], "FAIL")

    def test_confirmed_pii_masked_in_html_and_text(self):
        body = detail("100", 판례내용="【이 유】<br/>연락처 010-1234-5678")
        outputs, *_ = self.build([list_item("100", 1)], {"100": body})
        record = outputs["precedent_records_cleaned.jsonl"][0]
        self.assertNotIn("010-1234-5678", record["full_text"])
        self.assertNotIn("010-1234-5678", record["full_text_html"])
        # 원천 HTML과 정제 텍스트 두 필드에서 각각 탐지·마스킹
        self.assertEqual(record["pii_detected_counts"], {"MOBILE_PHONE": 2})
        self.assertEqual(record["pii_masked_counts"], {"MOBILE_PHONE": 2})
        self.assertEqual(record["pii_residual_count"], 0)
        sections = outputs["precedent_text_sections_cleaned.jsonl"]
        self.assertTrue(all("010-1234-5678" not in s["text"] for s in sections))

    def test_list_detail_mismatch_recorded(self):
        outputs, *_ = self.build([list_item("100", 1, 법원명="서울고법")], {"100": detail("100")})
        record = outputs["precedent_records_cleaned.jsonl"][0]
        self.assertEqual(record["list_detail_mismatch_fields"], ["court_name"])
        self.assertEqual(record["list_values"]["법원명"], "서울고법")


class SourceTest(unittest.TestCase):
    def test_unlabeled_snapshot_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_snapshot(tmp, [list_item("100", 1)], {"100": detail("100")})
            with self.assertRaises(ValueError):
                open_source(tmp)

    def test_zip_cp949_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = write_snapshot(Path(tmp) / "src", [list_item("100", 1)], {"100": detail("100")})
            archive = Path(tmp) / "snap.zip"
            with zipfile.ZipFile(archive, "w") as z:
                for path in src.rglob("*.json"):
                    z.write(path, path.relative_to(src).as_posix())
            bundle = open_source(archive, legacy=True)
            outputs, *_ = prec.build(bundle)
            self.assertEqual(len(outputs["precedent_records_cleaned.jsonl"]), 1)
            self.assertEqual(bundle.info["input_kind"], "ZIP_ARCHIVE")

    def test_collector_manifest_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "precedents"
            run = base / "runs" / "20260101T000000_abcd"
            files = []
            for rel, payload in [
                ("lists/page_001.json", {"PrecSearch": {"totalCnt": "1", "prec": [list_item("100", 1)]}}),
                ("details/100.json", detail("100")),
            ]:
                path = run / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                files.append({"path": path.relative_to(base).as_posix(), "sha256": sha256_bytes(path.read_bytes()),
                              "bytes": path.stat().st_size})
            manifest = {"run_id": run.name, "status": "success", "files": files, "source_id": "law_precedent_housing_lease"}
            (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            publish_latest_success(base, run / "manifest.json", manifest)

            bundle = open_source(base)
            self.assertEqual(bundle.info["source_collection_type"], "COLLECTOR_RUN")
            outputs, *_ = prec.build(bundle)
            self.assertEqual(outputs["precedent_records_cleaned.jsonl"][0]["source_collection_type"], "COLLECTOR_RUN")

            (run / "details" / "100.json").write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                open_source(base)


class FinalizeRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def finalize(self, rows, results=None, **kw):
        return finalize_run(
            self.base, "test_ds", {"a_cleaned.jsonl": rows},
            results=results or {"ok": {"status": "PASS", "records": len(rows), "errors": {}}},
            manifest_extra={}, input_fingerprint="fp", **kw,
        )

    def test_success_publishes_and_second_run_reproducible(self):
        first = self.finalize([{"record_id": "1", "v": 1}])
        self.assertEqual(first["status"], "success")
        manifest = load_latest_success(self.base)
        self.assertEqual(manifest["run_id"], first["run_id"])
        self.assertEqual(verify_files(self.base, manifest["files"]), [])
        self.assertEqual(first["report"]["reproducibility"], "NOT_RUN")

        second = self.finalize([{"record_id": "1", "v": 1}])
        self.assertEqual(second["report"]["reproducibility"], "PASS")
        # 이전 실행 파일 해시는 그대로 유효
        self.assertEqual(verify_files(self.base, read_json(first["run_dir"] / "manifest.json")["files"]), [])

    def test_failed_validation_keeps_previous_pointer(self):
        good = self.finalize([{"record_id": "1"}])
        bad = self.finalize([{"record_id": "1"}], results={"x": {"status": "FAIL", "records": 1, "errors": {"e": 1}}})
        self.assertEqual(bad["status"], "failed")
        self.assertEqual(read_json(self.base / LATEST_SUCCESS)["run_id"], good["run_id"])

    def test_secret_in_output_aborts_without_temp_dir(self):
        good = self.finalize([{"record_id": "1"}])
        with self.assertRaises(ValueError):
            self.finalize([{"record_id": "2", "url": "/x?OC=REMOVED"}])
        with self.assertRaises(ValueError):
            self.finalize([{"record_id": "3", "v": "token-xyz"}], secrets=["token-xyz"])
        self.assertEqual(read_json(self.base / LATEST_SUCCESS)["run_id"], good["run_id"])
        self.assertEqual([p.name for p in (self.base / "runs").iterdir() if p.name.startswith(".")], [])

    def test_rejected_written_separately(self):
        rejected_base = Path(self.tmp.name) / "rejected"
        result = self.finalize([{"record_id": "1"}], rejected=[{"reason_code": "X"}], rejected_base=rejected_base)
        self.assertTrue((rejected_base / "runs" / result["run_id"] / "rejected_records.jsonl").is_file())


class CompletenessTest(unittest.TestCase):
    """GPT 교차 검수 재현 사례: 거부·누락이 있어도 PASS하던 문제."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, items, details):
        write_snapshot(self.root / "src", items, details)
        return prec.build(open_source(self.root / "src", legacy=True))

    def test_missing_detail_fails(self):
        _, rejected, results, _, _ = self.build([list_item("100", 1), list_item("200", 2)], {"100": detail("100")})
        self.assertEqual(len(rejected), 1)
        self.assertEqual(results["precedent_count_reconciliation"]["status"], "PASS")  # 정산은 맞지만
        self.assertEqual(results["precedent_detail_completeness"]["status"], "FAIL")  # 완전성은 FAIL

    def test_detail_id_mismatch_does_not_update_pointer(self):
        base = self.root / "out"
        good = finalize_run(base, "t", {"a.jsonl": [{"record_id": "1"}]},
                            results={"ok": {"status": "PASS", "records": 1, "errors": {}}},
                            manifest_extra={}, input_fingerprint="good")
        outputs, rejected, results, _, _ = self.build([list_item("100", 1)], {"100": detail("999")})
        self.assertEqual(rejected[0]["reason_code"], "DETAIL_ID_MISMATCH")
        bad = finalize_run(base, "t", outputs, results=results, manifest_extra={}, input_fingerprint="bad")
        self.assertEqual(bad["status"], "failed")
        self.assertEqual(read_json(base / LATEST_SUCCESS)["run_id"], good["run_id"])

    def test_conflicting_duplicate_fails_identical_passes(self):
        _, _, results, _, _ = self.build([list_item("100", 1), list_item("100", 1)], {"100": detail("100")})
        self.assertEqual(results["precedent_conflicting_duplicates"]["status"], "PASS")
        self.tmp.cleanup(); self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        _, _, results, _, _ = self.build([list_item("100", 1), list_item("100", 2, 사건명="다른 사건")],
                                         {"100": detail("100")})
        self.assertEqual(results["precedent_conflicting_duplicates"]["status"], "FAIL")

    def test_no_input_fails(self):
        (self.root / "empty").mkdir()
        _, _, results, _, _ = prec.build(open_source(self.root / "empty", legacy=True))
        self.assertEqual(results["precedent_required_input"]["status"], "FAIL")
        self.assertEqual(results["precedent_required_input"]["input_status"], "INPUT_MISSING")

    def test_sections_inherit_restrictions(self):
        outputs, _, results, _, _ = self.build([list_item("100", 1)], {"100": detail("100")})
        record = outputs["precedent_records_cleaned.jsonl"][0]
        for section in outputs["precedent_text_sections_cleaned.jsonl"]:
            self.assertEqual(section["parent_record_id"], record["record_id"])
            self.assertEqual(section["service_use_status"], "BLOCKED_PENDING_PII_REVIEW")
            self.assertEqual(section["pii_review_status"], "HUMAN_REVIEW_PENDING")
        self.assertEqual(results["section_restriction_inherited"]["status"], "PASS")


class PiiDeepMaskTest(unittest.TestCase):
    def test_nested_and_entity_encoded_values_masked(self):
        record = {
            "record_id": "x", "source_locator": "l",
            "text": "메일 user&#64;example.com 문의",
            "nested": {"values": ["연락 010-9876-5432", {"deep": "a@b.co"}]},
        }
        protected, warnings = protect_record(record, ("text",))
        dumped = json.dumps(protected, ensure_ascii=False)
        for raw in ("user&#64;example.com", "user@example.com", "010-9876-5432", "a@b.co"):
            self.assertNotIn(raw, dumped)
        self.assertEqual(protected["pii_residual_count"], 0)
        self.assertEqual(protected["pii_detected_counts"], {"EMAIL": 2, "MOBILE_PHONE": 1})
        self.assertIn("PII_ENTITY_DECODED", warnings)
        self.assertEqual(protected["record_id"], "x")


class PointerAndManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, pointer_name, value):
        return finalize_run(self.base, "t", {"a.jsonl": [{"record_id": "1", "v": value}]},
                            results={"ok": {"status": "PASS", "records": 1, "errors": {}}},
                            manifest_extra={}, input_fingerprint=f"fp-{value}", pointer_name=pointer_name)

    def test_legacy_run_does_not_overwrite_current_pointer(self):
        current = self.run_with(LATEST_SUCCESS, "current")
        legacy = self.run_with(LEGACY_POINTER, "legacy")
        self.assertEqual(read_json(self.base / LATEST_SUCCESS)["run_id"], current["run_id"])
        self.assertEqual(read_json(self.base / LEGACY_POINTER)["run_id"], legacy["run_id"])
        self.assertEqual(load_pointer(self.base)["run_id"], current["run_id"])
        self.assertEqual(load_latest_success(self.base)["run_id"], current["run_id"])  # 공통 모듈 읽기 호환

    def collector(self, files_override=None, source_id="law_precedent_housing_lease"):
        base = Path(self.tmp.name) / "precedents"
        run = base / "runs" / "20260101T000000_abcd"
        path = run / "lists" / "page_001.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"PrecSearch": {"totalCnt": "1", "prec": [list_item("100", 1)]}}), encoding="utf-8")
        detail_path = run / "details" / "100.json"
        detail_path.parent.mkdir(parents=True, exist_ok=True)
        detail_path.write_text(json.dumps(detail("100"), ensure_ascii=False), encoding="utf-8")
        entries = [{"path": p.relative_to(base).as_posix(), "sha256": sha256_bytes(p.read_bytes()),
                    "bytes": p.stat().st_size} for p in (path, detail_path)]
        manifest = {"run_id": run.name, "status": "success", "files": files_override or entries,
                    "source_id": source_id, "target_ids": ["100"]}
        (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return base, run, entries

    def test_run_folder_input_ok_and_source_id_checked(self):
        base, run, _ = self.collector(source_id="other_source")
        bundle = open_source(run)
        _, _, results, _, _ = prec.build(bundle)
        self.assertEqual(results["precedent_source_id"]["status"], "FAIL")
        self.assertEqual(results["precedent_target_ids"]["status"], "PASS")

    def test_duplicate_paths_rejected(self):
        base, run, entries = self.collector()
        self.collector(files_override=entries + [entries[0]])
        with self.assertRaises(ValueError):
            open_source(run)

    def test_escaping_path_rejected(self):
        base, run, entries = self.collector()
        outside = Path(self.tmp.name) / "outside.json"
        outside.write_text("{}", encoding="utf-8")
        bad = entries + [{"path": "../outside.json", "sha256": sha256_bytes(outside.read_bytes()), "bytes": 2}]
        self.collector(files_override=bad)
        with self.assertRaises(ValueError):
            open_source(run)


if __name__ == "__main__":
    unittest.main()
