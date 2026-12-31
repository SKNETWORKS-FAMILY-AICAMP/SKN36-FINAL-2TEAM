"""Offline extraction regression tests: synthetic corpus only."""
import argparse
from dataclasses import dataclass
from importlib.util import find_spec
import json
from pathlib import Path
import re
import tempfile
import unittest

from data.handling.legal.dictionary import extract_kiwi_terms as kiwi
from data.handling.legal.dictionary import extract_seed_terms as seed
from data.handling.legal.dictionary.extraction_common import (
    CONFIG, compact, inputs, load_corpus, read_config, sha256, write_result,
)


@dataclass(frozen=True)
class Token:
    form: str
    tag: str
    start: int
    len: int


class FakeTokenizer:
    def tokenize(self, text):
        return [Token(m.group(), "NNG", m.start(), len(m.group()))
                for m in re.finditer(r"[가-힣]+", text)]


def row(rid, kind="article", text="", law="민법", **extra):
    return {"handled_record_id": rid, "record_type": kind, "original_text": text,
            "law_name": law, **extra}


class TestExtraction(unittest.TestCase):
    def setUp(self):
        self.config, self.stop, self.hashes = read_config()
        self.tokenizer = FakeTokenizer()

    def terms(self, text):
        return kiwi.extract_candidates(text, self.tokenizer, self.config, self.stop)

    def test_config_seed_count(self):
        self.assertEqual(len(self.config["seed_terms"]), 40)
        self.assertEqual(len(self.hashes), 2)

    def test_config_bad_encoding(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            config = dict(self.config, seed_terms=["??"])
            (folder / "extraction_config.yaml").write_text(json.dumps(config), encoding="utf-8")
            (folder / "stopwords.yaml").write_bytes((CONFIG / "stopwords.yaml").read_bytes())
            with self.assertRaises(ValueError):
                read_config(folder)

    def test_nfc(self):
        self.assertEqual(compact("임 대인"), "임대인")

    def test_seed_article_only(self):
        result = seed.extract([row("a", text="임대인 임대인"),
                               row("b", "paragraph", "보증금", article_id="a")], self.config)
        counts = {r["term"]: r["article_count"] for r in result["term_candidates"]}
        self.assertEqual(counts["임대인"], 1)
        self.assertEqual(counts["보증금"], 0)
        self.assertEqual(result["article_count"], 1)

    def test_seed_title(self):
        result = seed.extract([row("a", article_title="대항력")], self.config)
        self.assertEqual(result["matched"], 1)

    def test_seed_no_article(self):
        with self.assertRaises(ValueError):
            seed.extract([], self.config)

    def test_compound(self):
        self.assertIn("임대차보증금반환", self.terms("임대차 보증금 반환"))

    def test_single_noun(self):
        self.assertIn("임대차", self.terms("임대차 계약"))

    def test_ngram_max(self):
        self.assertNotIn("임대차보증금반환청구소송", self.terms("임대차 보증금 반환 청구 소송"))
        self.assertIn("임대차보증금반환청구", self.terms("임대차 보증금 반환 청구 소송"))

    def test_stopword(self):
        self.assertNotIn("경우", self.terms("경우"))

    def test_punctuation_boundary(self):
        self.assertNotIn("임대차보증금", self.terms("임대차, 보증금"))

    def test_newline_boundary(self):
        self.assertNotIn("임대차보증금", self.terms("임대차\n보증금"))

    def test_non_noun_boundary(self):
        class PosTokenizer:
            def tokenize(self, text):
                return [Token("임대차", "NNG", 0, 3), Token("및", "MAJ", 4, 1), Token("보증금", "NNG", 6, 3)]
        result = kiwi.extract_candidates("임대차 및 보증금", PosTokenizer(), self.config, self.stop)
        self.assertNotIn("임대차및보증금", result)

    def test_domain_filter_and_child_selection(self):
        rows = [row("a", text="소유권"), row("b", text="입양"),
                row("c", "paragraph", "임대차", article_id="a"),
                row("d", text="신고", law="주택임대차보호법")]
        result = kiwi.extract(rows, self.config, self.stop, self.tokenizer)
        self.assertEqual(result["selected_articles"], 2)
        self.assertEqual(result["processed_records"], 3)
        self.assertNotIn("입양", {r["term"] for r in result["candidates"]})

    def test_document_frequency_dedup(self):
        rows = [row("a", text="임대차 보증금 보증금"),
                row("b", "paragraph", "보증금", article_id="a"),
                row("c", text="임대차 보증금")]
        result = kiwi.extract(rows, self.config, self.stop, self.tokenizer)
        deposit = next(r for r in result["candidates"] if r["term"] == "보증금")
        self.assertEqual(deposit["document_frequency"], 2)
        self.assertEqual(deposit["source_article_ids"], ["a", "c"])

    def test_orphan_report(self):
        rows = [row("a", text="임대차"), row("b", "item", "보증금", article_id="missing")]
        result = kiwi.extract(rows, self.config, self.stop, self.tokenizer)
        self.assertEqual(result["orphan_records_skipped"], 1)

    def test_deterministic(self):
        rows = [row("a", text="임대차 반환"), row("b", text="임대차 보증금")]
        self.assertEqual(kiwi.extract(rows, self.config, self.stop, self.tokenizer),
                         kiwi.extract(list(reversed(rows)), self.config, self.stop, self.tokenizer))

    def test_no_domain(self):
        with self.assertRaises(ValueError):
            kiwi.extract([row("a", text="입양")], self.config, self.stop, self.tokenizer)

    def test_corpus_hash_and_output_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "corpus.jsonl"
            raw = (json.dumps(row("a")) + "\n").encode()
            path.write_bytes(raw)
            rows, digest = load_corpus(path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(digest, sha256(raw))
            out = Path(tmp) / "result.json"
            write_result(out, {"production_enabled": False})
            with self.assertRaises(FileExistsError):
                write_result(out, {})
            self.assertEqual(path.read_bytes(), raw)

    def test_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "corpus.jsonl"
            path.write_text("not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_corpus(path)

    def test_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "corpus.jsonl"
            path.write_text((json.dumps(row("a")) + "\n") * 2, encoding="utf-8")
            with self.assertRaises(ValueError):
                load_corpus(path)

    def test_run_id_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            args = argparse.Namespace(run_id="other", corpus=folder / "legal_rag_corpus.jsonl",
                                      out=folder / "out.json", config=CONFIG)
            with self.assertRaises(ValueError):
                inputs(args)

    @unittest.skipUnless(find_spec("kiwipiepy") is not None, "Kiwi not installed")
    def test_real_kiwi_smoke(self):
        from kiwipiepy import Kiwi
        result = kiwi.extract_candidates("임대차 보증금 반환", Kiwi(num_workers=1), self.config, self.stop)
        self.assertTrue(result)
        self.assertTrue({"임대차", "보증금", "반환"} & result)


if __name__ == "__main__":
    unittest.main()
