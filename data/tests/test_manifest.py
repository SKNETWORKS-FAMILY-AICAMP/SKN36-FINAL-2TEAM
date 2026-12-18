"""data/common/manifest.py 단위 테스트."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from data.common.manifest import (
    decide_status,
    file_entry,
    load_latest_success,
    publish_latest_success,
    verify_files,
    write_json_atomic,
    write_manifest,
)

FAKE_OC = "FAKEOC9876"


class DecideStatusTest(unittest.TestCase):
    def test_status_rules(self):
        self.assertEqual(decide_status(3, 3, 0), "success")
        self.assertEqual(decide_status(3, 2, 1), "partial")
        self.assertEqual(decide_status(3, 2, 0), "partial")   # 실패 기록 없이 부족해도 성공 아님
        self.assertEqual(decide_status(3, 0, 3), "failed")
        self.assertEqual(decide_status(None, 5, 0), "partial")  # 예상 건수 모르면 성공 아님
        self.assertEqual(decide_status(0, 0, 0), "success")   # 정상 0건
        self.assertEqual(decide_status(3, 3, 0, aborted=True), "failed")
        self.assertEqual(decide_status(0, 0, 0, aborted=True), "failed")


class AtomicWriteTest(unittest.TestCase):
    def test_failed_write_keeps_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.json"
            write_json_atomic(path, {"ok": True})
            before = path.read_bytes()

            with self.assertRaises(TypeError):
                write_json_atomic(path, {"bad": object()})

            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["data.json"])

    def test_file_entry_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_json_atomic(Path(tmp) / "a" / "b.json", {"x": 1})
            entry = file_entry(path, Path(tmp))

            self.assertEqual(entry["path"], "a/b.json")
            self.assertEqual(entry["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(entry["bytes"], path.stat().st_size)


class WriteManifestTest(unittest.TestCase):
    def test_manifest_is_redacted_and_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = {
                "run_id": "r1",
                "request": {"url": f"https://www.law.go.kr/DRF/lawSearch.do?OC={FAKE_OC}"},
                "failures": [{"id": "1", "reason": f"error {FAKE_OC}"}],
            }
            path = write_manifest(Path(tmp) / "runs" / "r1" / "manifest.json", manifest, [FAKE_OC])
            text = path.read_text(encoding="utf-8")
            saved = json.loads(text)

            self.assertNotIn(FAKE_OC, text)
            self.assertTrue(saved["redaction"]["applied"])
            self.assertTrue(saved["redaction"]["verified"])


class LatestSuccessTest(unittest.TestCase):
    def make_run(self, base, run_id, status="success"):
        data = write_json_atomic(base / "runs" / run_id / "data.json", {"v": run_id})
        manifest = {
            "run_id": run_id,
            "status": status,
            "files": [file_entry(data, base)],
        }
        path = write_manifest(base / "runs" / run_id / "manifest.json", manifest)
        return path, json.loads(path.read_text(encoding="utf-8"))

    def test_publish_and_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            path, manifest = self.make_run(base, "r1")

            publish_latest_success(base, path, manifest)

            self.assertEqual(load_latest_success(base)["run_id"], "r1")

    def test_publish_rejects_non_success_and_changed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            path, manifest = self.make_run(base, "r1")
            publish_latest_success(base, path, manifest)
            pointer_before = (base / "latest_success.json").read_bytes()

            partial_path, partial = self.make_run(base, "r2", status="partial")
            with self.assertRaises(ValueError):
                publish_latest_success(base, partial_path, partial)

            path3, manifest3 = self.make_run(base, "r3")
            (base / "runs" / "r3" / "data.json").write_text("changed", encoding="utf-8")
            with self.assertRaises(ValueError):
                publish_latest_success(base, path3, manifest3)

            self.assertEqual((base / "latest_success.json").read_bytes(), pointer_before)
            self.assertEqual(verify_files(base, manifest["files"]), [])
            self.assertEqual(len(verify_files(base, manifest3["files"])), 1)

    def test_load_returns_none_when_pointer_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertIsNone(load_latest_success(base))

            path, manifest = self.make_run(base, "r1")
            publish_latest_success(base, path, manifest)
            path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")

            self.assertIsNone(load_latest_success(base))


if __name__ == "__main__":
    unittest.main()
