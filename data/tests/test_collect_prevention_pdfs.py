"""collect_prevention_pdfs.py 단위 테스트.

네트워크 없이 가짜 세션과 가짜 PDF 바이트로 실행한다.
실제 PDF 원천 파일은 사용하지 않는다.
"""

import json
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

import requests

from data.collection import collect_prevention_pdfs as collector
from data.common.manifest import LATEST_SUCCESS, load_latest_success, read_json, sha256_file, verify_files

URL_A = "https://example.test/download?file=a"
URL_B = "https://example.test/download?file=b"


def pdf_bytes(label):
    return b"%PDF-1.7\n" + label.encode() * 200 + b"\n%%EOF\n"


PDF_A1 = pdf_bytes("A-first-edition")
PDF_A2 = pdf_bytes("A-second-edition")
PDF_B = pdf_bytes("B")
HTML_ERROR = "<html><body>요청하신 파일을 찾을 수 없습니다</body></html>".encode("utf-8")


class FakeResponse:
    def __init__(self, body=b"", status=200, headers=None, chunk=1000):
        self.body = body
        self.status_code = status
        self.headers = {"Content-Type": "application/pdf", "Content-Length": str(len(body))}
        self.headers.update(headers or {})
        self.chunk = chunk
        self.closed = False

    def iter_content(self, chunk_size=1):
        for start in range(0, len(self.body), self.chunk):
            yield self.body[start:start + self.chunk]

    def close(self):
        self.closed = True


class FakeSession:
    """URL별로 준비한 응답(또는 예외)을 순서대로 돌려준다."""

    def __init__(self, responses):
        self.responses = {url: list(items) for url, items in responses.items()}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        item = self.responses[url].pop(0)

        if isinstance(item, Exception):
            raise item

        return item


CONFIG = textwrap.dedent(
    f"""
    version: 1
    sources:
      - source_id: prevention_official_pdfs
        params:
          request_interval_sec: 0
          max_bytes: 1000000
          documents:
            - doc_id: doc_a
              title: 문서 A
              provider: 기관 A
              edition: "2025"
              published_date: "2025-09-24"
              posted_date: "2025-10-13"
              post_url: https://example.test/post/a
              download_url: {URL_A}
              filename: doc_a.pdf
              original_filename: 문서 A_저용량.pdf
              license: 확인 필요
            - doc_id: doc_b
              title: 문서 B
              provider: 기관 B
              edition: "2025"
              published_date: 확인 필요
              posted_date: "2026-01-05"
              post_url: https://example.test/post/b
              download_url: {URL_B}
              filename: doc_b.pdf
              license: 확인 필요
    """
)


class PdfCollectorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "sources.yaml"
        self.config.write_text(CONFIG, encoding="utf-8")
        self.output = self.root / "out"
        self.base = self.output / collector.PDF_SUBDIR

        for patcher in (mock.patch.object(collector.time, "sleep"), mock.patch("builtins.print")):
            patcher.start()
            self.addCleanup(patcher.stop)

        # 실행마다 run_id가 달라야 하므로 순번으로 고정
        self.run_ids = iter(f"20261218T00000{i}_test" for i in range(10))
        patcher = mock.patch.object(collector, "new_run_id", lambda: next(self.run_ids))
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_collector(self, responses):
        session = FakeSession(responses)
        status = collector.run(session, self.output, self.config)
        return status, session

    def latest(self):
        return load_latest_success(self.base)

    def doc(self, manifest, doc_id):
        return next(entry for entry in manifest["documents"] if entry["doc_id"] == doc_id)

    def stored_files(self, doc_id):
        folder = self.base / "files" / doc_id
        return sorted(path.name for path in folder.iterdir()) if folder.exists() else []

    def leftover_temp_files(self):
        return list(self.base.rglob("*.tmp"))


class SaveTests(PdfCollectorTestCase):
    def test_valid_pdf_saved(self):
        status, session = self.run_collector({URL_A: [FakeResponse(PDF_A1)], URL_B: [FakeResponse(PDF_B)]})

        self.assertEqual(status, "success")
        manifest = self.latest()
        entry = self.doc(manifest, "doc_a")
        path = self.base / entry["path"]

        self.assertEqual(path.read_bytes(), PDF_A1)
        self.assertEqual(entry["result"], "new")
        self.assertTrue(entry["file_written"])
        self.assertEqual(entry["sha256"], sha256_file(path))
        self.assertTrue(path.name.startswith(entry["sha256"][:12] + "_"))
        self.assertEqual(self.leftover_temp_files(), [])

        # 팀 PDF 수집 코드와 같은 요청 방식 (스트리밍, User-Agent, 제한 시간)
        _, kwargs = session.calls[0]
        self.assertTrue(kwargs["stream"])
        self.assertEqual(kwargs["headers"], collector.HEADERS)
        self.assertEqual(kwargs["timeout"], collector.TIMEOUT)

    def test_html_error_page_rejected(self):
        # Content-Type이 text/html인 오류 화면
        status, _ = self.run_collector(
            {
                URL_A: [FakeResponse(HTML_ERROR, headers={"Content-Type": "text/html; charset=UTF-8"})],
                URL_B: [FakeResponse(PDF_B)],
            }
        )

        self.assertEqual(status, "partial")
        self.assertEqual(self.stored_files("doc_a"), [])
        self.assertIsNone(self.latest())
        self.assertEqual(self.leftover_temp_files(), [])

    def test_html_body_with_pdf_content_type_rejected(self):
        # 서버가 Content-Type을 잘못 주더라도 %PDF- 서명이 없으면 거부
        status, _ = self.run_collector(
            {URL_A: [FakeResponse(HTML_ERROR)], URL_B: [FakeResponse(HTML_ERROR)]}
        )

        self.assertEqual(status, "failed")
        manifest = read_json(next(self.base.glob("runs/*/manifest.json")))
        self.assertIn("%PDF-", self.doc(manifest, "doc_a")["error"])
        self.assertEqual(manifest["files"], [])

    def test_http_error_status_rejected(self):
        status, _ = self.run_collector({URL_A: [FakeResponse(b"", status=404)], URL_B: [FakeResponse(PDF_B)]})

        self.assertEqual(status, "partial")
        manifest = read_json(next(self.base.glob("runs/*/manifest.json")))
        self.assertIn("HTTP 404", self.doc(manifest, "doc_a")["error"])

    def test_truncated_pdf_rejected(self):
        truncated = PDF_A1[:-10]
        status, _ = self.run_collector(
            {
                URL_A: [FakeResponse(truncated)],
                URL_B: [FakeResponse(PDF_B, headers={"Content-Length": str(len(PDF_B) + 5)})],
            }
        )

        self.assertEqual(status, "failed")
        manifest = read_json(next(self.base.glob("runs/*/manifest.json")))
        self.assertIn("%%EOF", self.doc(manifest, "doc_a")["error"])
        self.assertIn("Content-Length", self.doc(manifest, "doc_b")["error"])
        self.assertEqual(self.leftover_temp_files(), [])

    def test_size_limit(self):
        self.config.write_text(CONFIG.replace("max_bytes: 1000000", "max_bytes: 100"), encoding="utf-8")
        status, _ = self.run_collector({URL_A: [FakeResponse(PDF_A1)], URL_B: [FakeResponse(PDF_B)]})

        self.assertEqual(status, "failed")
        self.assertEqual(self.leftover_temp_files(), [])

    def test_transient_error_retried(self):
        status, session = self.run_collector(
            {
                URL_A: [requests.ConnectionError("reset"), FakeResponse(b"", status=503), FakeResponse(PDF_A1)],
                URL_B: [FakeResponse(PDF_B)],
            }
        )

        self.assertEqual(status, "success")
        self.assertEqual(len([call for call in session.calls if call[0] == URL_A]), 3)
        self.assertEqual(self.latest()["request_count"], 4)


class ExistingFileTests(PdfCollectorTestCase):
    def setUp(self):
        super().setUp()
        status, _ = self.run_collector({URL_A: [FakeResponse(PDF_A1)], URL_B: [FakeResponse(PDF_B)]})
        self.assertEqual(status, "success")
        self.first = self.latest()
        self.first_path = self.base / self.doc(self.first, "doc_a")["path"]

    def test_failed_download_keeps_existing_file(self):
        before_mtime = self.first_path.stat().st_mtime_ns
        status, _ = self.run_collector(
            {
                URL_A: [FakeResponse(HTML_ERROR, headers={"Content-Type": "text/html"})],
                URL_B: [requests.Timeout("timeout")] * collector.MAX_RETRIES,
            }
        )

        self.assertEqual(status, "failed")
        self.assertEqual(self.first_path.read_bytes(), PDF_A1)
        self.assertEqual(self.first_path.stat().st_mtime_ns, before_mtime)
        # 포인터는 이전 성공 실행을 그대로 가리킨다
        self.assertEqual(self.latest()["run_id"], self.first["run_id"])
        self.assertEqual(verify_files(self.base, self.first["files"]), [])
        self.assertEqual(self.leftover_temp_files(), [])

    def test_same_pdf_not_stored_twice(self):
        before_mtime = self.first_path.stat().st_mtime_ns
        status, _ = self.run_collector({URL_A: [FakeResponse(PDF_A1)], URL_B: [FakeResponse(PDF_B)]})

        self.assertEqual(status, "success")
        second = self.latest()
        entry = self.doc(second, "doc_a")

        self.assertNotEqual(second["run_id"], self.first["run_id"])
        self.assertEqual(entry["result"], "unchanged")
        self.assertFalse(entry["file_written"])
        self.assertEqual(entry["path"], self.doc(self.first, "doc_a")["path"])
        self.assertEqual(entry["first_collected_at"], self.doc(self.first, "doc_a")["collected_at"])
        self.assertEqual(len(self.stored_files("doc_a")), 1)
        self.assertEqual(self.first_path.stat().st_mtime_ns, before_mtime)

    def test_changed_edition_preserves_previous_file(self):
        status, _ = self.run_collector({URL_A: [FakeResponse(PDF_A2)], URL_B: [FakeResponse(PDF_B)]})

        self.assertEqual(status, "success")
        second = self.latest()
        entry = self.doc(second, "doc_a")
        new_path = self.base / entry["path"]

        self.assertEqual(entry["result"], "new_edition")
        self.assertEqual(entry["previous_sha256"], self.doc(self.first, "doc_a")["sha256"])
        self.assertNotEqual(new_path, self.first_path)
        self.assertEqual(new_path.read_bytes(), PDF_A2)
        self.assertEqual(self.first_path.read_bytes(), PDF_A1)
        self.assertEqual(len(self.stored_files("doc_a")), 2)

        # 이전 실행 manifest도 여전히 검증을 통과한다
        old_manifest = read_json(self.base / "runs" / self.first["run_id"] / "manifest.json")
        self.assertEqual(verify_files(self.base, old_manifest["files"]), [])

    def test_existing_file_with_wrong_content_not_overwritten(self):
        # 같은 SHA 접두어 이름의 파일이 손상된 경우 덮어쓰지 않고 실패 처리
        self.first_path.write_bytes(b"corrupted")
        status, _ = self.run_collector({URL_A: [FakeResponse(PDF_A1)], URL_B: [FakeResponse(PDF_B)]})

        self.assertEqual(status, "partial")
        self.assertEqual(self.first_path.read_bytes(), b"corrupted")


class ManifestTests(PdfCollectorTestCase):
    def test_manifest_contents(self):
        self.run_collector({URL_A: [FakeResponse(PDF_A1)], URL_B: [FakeResponse(PDF_B)]})

        pointer = read_json(self.base / LATEST_SUCCESS)
        manifest_path = self.base / pointer["manifest"]
        manifest = read_json(manifest_path)

        self.assertEqual(pointer["manifest_sha256"], sha256_file(manifest_path))
        self.assertEqual(manifest["source_id"], collector.SOURCE_ID)
        self.assertEqual(manifest["collector"], collector.COLLECTOR)
        self.assertEqual(manifest["status"], "success")
        self.assertEqual(
            (manifest["expected_count"], manifest["collected_count"], manifest["failed_count"]),
            (2, 2, 0),
        )
        self.assertEqual(verify_files(self.base, manifest["files"]), [])
        self.assertTrue(manifest["redaction"]["verified"])

        entry = self.doc(manifest, "doc_a")
        # 발행일·게시일·수집일은 별도 필드
        self.assertEqual(entry["published_date"], "2025-09-24")
        self.assertEqual(entry["posted_date"], "2025-10-13")
        self.assertRegex(entry["collected_at"], r"^\d{4}-\d{2}-\d{2}T.*\+09:00$")
        self.assertEqual(entry["download_url"], URL_A)
        self.assertEqual(entry["post_url"], "https://example.test/post/a")
        self.assertEqual(entry["license"], "확인 필요")
        self.assertEqual(entry["original_filename"], "문서 A_저용량.pdf")
        self.assertEqual(entry["http_status"], 200)
        self.assertEqual(entry["bytes"], len(PDF_A1))
        self.assertEqual(self.doc(manifest, "doc_b")["published_date"], "확인 필요")

        # manifest는 JSON 직렬화 가능한 값만 가진다 (Path 등 없음)
        json.dumps(manifest, ensure_ascii=False)

    def test_publish_failure_recorded_as_failed(self):
        with mock.patch.object(collector, "publish_latest_success", side_effect=ValueError("검증 실패")):
            status, _ = self.run_collector({URL_A: [FakeResponse(PDF_A1)], URL_B: [FakeResponse(PDF_B)]})

        self.assertEqual(status, "failed")
        self.assertFalse((self.base / LATEST_SUCCESS).exists())
        manifest = read_json(next(self.base.glob("runs/*/manifest.json")))
        self.assertEqual(manifest["status"], "failed")
        self.assertIn("검증 실패", manifest["publish_error"])


class ConfigTests(unittest.TestCase):
    def write(self, text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "sources.yaml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_repo_config(self):
        documents, _ = collector.load_documents()
        ids = [doc["doc_id"] for doc in documents]

        self.assertEqual(ids, ["seoul_jeonse_atoz_2025", "hug_jeonse_casebook_2025"])
        self.assertTrue(all(doc["license"] == "확인 필요" for doc in documents))
        self.assertFalse(any("가입요건" in doc["title"] for doc in documents))

    def test_unsafe_filename_rejected(self):
        path = self.write(CONFIG.replace("filename: doc_a.pdf", "filename: ../doc_a.pdf"))
        with self.assertRaises(ValueError):
            collector.load_documents(path)

    def test_unquoted_date_rejected(self):
        # 따옴표 없는 날짜는 YAML에서 date 객체가 되므로 문자열로 적도록 강제
        path = self.write(CONFIG.replace('posted_date: "2025-10-13"', "posted_date: 2025-10-13"))
        with self.assertRaises(ValueError):
            collector.load_documents(path)

    def test_duplicate_doc_id_rejected(self):
        path = self.write(CONFIG.replace("doc_id: doc_b", "doc_id: doc_a"))
        with self.assertRaises(ValueError):
            collector.load_documents(path)


if __name__ == "__main__":
    unittest.main()
