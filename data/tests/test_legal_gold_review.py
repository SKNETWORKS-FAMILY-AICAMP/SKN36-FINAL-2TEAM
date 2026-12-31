import csv
import json
import tempfile
import unittest
from pathlib import Path

from data.validation.legal_rag.export_gold_review import build_packet, safe_cell, write_packet
from data.validation.legal_rag.map_gold_sources import Mapper, build_report


class TestGoldReview(unittest.TestCase):
    def setUp(self):
        self.corpus = [dict(handled_record_id='a', record_type='article', law_name='주택임대차보호법', law_mst='276291', effective_from='2026-01-02', article_code='000400', original_text='합성 원문 예시')]
        self.gold = [dict(question_id='q', split='DEV', question='합성 질문', expected_status='ANSWERED', required_evidence=[dict(source_key='H', locator='제4조', document_name='주택임대차보호법', document_version='법률 제21065호', document_effective_date='2026-01-02')], optional_evidence=[], diagnostic_evidence=[], fixture_excluded_evidence=[])]
        self.report = build_report(self.gold, Mapper(self.corpus), 'DEV')

    def test_packet(self):
        row = build_packet(self.gold, self.corpus, self.report)[0]
        self.assertEqual(row['candidates'][0]['excerpt'], '합성 원문 예시')
        self.assertEqual(row['review_status'], 'PENDING')
        self.assertFalse(row['gold_verified'])

    def test_wrong_split(self):
        with self.assertRaises(ValueError):
            build_packet(self.gold, self.corpus, {**self.report, 'split': 'HOLDOUT'})

    def test_tamper(self):
        self.report['questions'][0]['evidence'][0]['candidates'][0]['source_span']['end'] = 1
        with self.assertRaises(ValueError):
            build_packet(self.gold, self.corpus, self.report)

    def test_approval_rejected(self):
        with self.assertRaises(ValueError):
            build_packet(self.gold, self.corpus, {**self.report, 'gold_verified': True})

    def test_changed_corpus(self):
        self.corpus[0]['original_text'] = '다른 원문'
        with self.assertRaises(ValueError):
            build_packet(self.gold, self.corpus, self.report)

    def test_csv_formula(self):
        for value in ('=1+1', ' +1', '-1', '@SUM(1)', '\ttext'):
            self.assertEqual(safe_cell(value), "'" + value)

    def test_export(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / 'review'
            write_packet(out, build_packet(self.gold, self.corpus, self.report))
            with (out / 'review_decisions.csv').open(encoding='utf-8-sig') as file:
                self.assertEqual(next(csv.DictReader(file))['review_status'], 'PENDING')
            with (out / 'review_candidates.csv').open(encoding='utf-8-sig') as file:
                self.assertEqual(next(csv.DictReader(file))['excerpt'], '합성 원문 예시')
            self.assertEqual(json.loads((out / 'review_evidence.jsonl').read_text(encoding='utf-8'))['review_id'], 'q:required_evidence:0')
            with self.assertRaises(FileExistsError):
                write_packet(out, [])
