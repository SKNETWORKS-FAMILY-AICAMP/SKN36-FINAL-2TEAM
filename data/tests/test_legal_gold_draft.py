import copy
import hashlib
import unittest

from data.validation.legal_rag.map_gold_sources import Mapper, build_report
from data.validation.legal_rag.export_gold_review import build_packet
from data.validation.legal_rag.validate_gold_draft import audit_split, validate_selection, SPAN_KEYS
from data.validation.legal_rag.retrieval_metrics import score, evaluate_dev


def span(rid='a', start=0, end=10, digest=None):
    return {'corpus_record_id': rid, 'original_text_sha256': digest or hashlib.sha256(rid.encode()).hexdigest(),
            'source_span': {'field': 'original_text', 'unit': 'unicode_codepoint', 'start': start, 'end': end}}


def chunk(cid, *spans):
    return {'chunk_id': cid, 'source_spans': list(spans)}


class TestDraft(unittest.TestCase):
    def setUp(self):
        self.dev = [dict(question_id='q', split='DEV', scenario_group='deposit', question='합성 질문', expected_status='ANSWERED', evaluate_retrieval=True,
                         required_evidence=[dict(source_key='H', locator='제4조', document_name='주택임대차보호법', document_version='법률 제21065호', document_effective_date='2026-01-02')],
                         optional_evidence=[], diagnostic_evidence=[], fixture_excluded_evidence=[])]
        self.hold = [dict(question_id='h', split='HOLDOUT', scenario_group='other', question='다른 합성 질문')]
        corpus = [dict(handled_record_id='a', record_type='article', law_name='주택임대차보호법', law_mst='276291', effective_from='2026-01-02', article_code='000400', original_text='합성 원문 예시')]
        self.packet = build_packet(self.dev, corpus, build_report(self.dev, Mapper(corpus), 'DEV'))
        orig = self.packet[0]
        self.draft = [{**orig, 'source_key': orig['evidence']['source_key'], 'locator': orig['evidence']['locator'],
                       'candidate_count': len(orig['candidates']), 'assessment': 'TEXT_CANDIDATE_SUPPORTED',
                       'selected_spans': [{k: c[k] for k in SPAN_KEYS} for c in orig['candidates']]}]

    def test_split(self):
        self.assertEqual(audit_split(self.dev, self.hold)['scenario_group_overlap'], 0)

    def test_split_leakage(self):
        for key, value in [('scenario_group', 'deposit'), ('question_id', 'q'), ('question', '합성 질문!')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit_split(self.dev, [{**self.hold[0], key: value}])

    def test_valid(self):
        report = validate_selection(self.packet, self.draft)
        self.assertEqual(report['selected_spans'], 1)
        self.assertFalse(report['gold_verified'])

    def test_tamper(self):
        for key, value in [('original_text_sha256', '0'*64), ('source_span', {'start': 0, 'end': 1}), ('law_mst', 'other')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                draft = copy.deepcopy(self.draft)
                draft[0]['selected_spans'][0][key] = value
                validate_selection(self.packet, draft)

    def test_duplicate(self):
        with self.assertRaises(ValueError):
            validate_selection(self.packet, self.draft * 2)

    def test_missing(self):
        with self.assertRaises(ValueError):
            validate_selection(self.packet, [])

    def test_approval(self):
        with self.assertRaises(ValueError):
            validate_selection(self.packet, [{**self.draft[0], 'gold_verified': True}])

    def test_dev_eval(self):
        report = validate_selection(self.packet, self.draft)
        s = report['items'][0]['selected_spans'][0]
        result = evaluate_dev(self.dev, report, {'q': [chunk('1', s)]})
        self.assertEqual(result['macro_metrics']['5']['required_recall'], 1)
        self.assertFalse(result['gold_verified'])
        with self.assertRaises(ValueError):
            evaluate_dev(self.dev, report, {})


class TestMetrics(unittest.TestCase):
    def test_split_span_union(self):
        s = score([[span()]], [], [chunk('1', span(end=5)), chunk('2', span(start=5))], 2)
        self.assertEqual(s['required_recall'], 1)
        self.assertEqual(s['all_hit'], 1)

    def test_gap(self):
        s = score([[span()]], [], [chunk('1', span(end=4)), chunk('2', span(start=5))], 2)
        self.assertEqual(s['required_recall'], 0)

    def test_multiple_required_items(self):
        s = score([[span()], [span('b')]], [], [chunk('1', span())], 5)
        self.assertEqual(s['required_recall'], .5)
        self.assertEqual(s['known_positive_precision'], .2)
        self.assertEqual(s['all_hit'], 0)

    def test_multiple_spans_in_item(self):
        s = score([[span(), span('b')]], [], [chunk('1', span())], 1)
        self.assertEqual(s['required_recall'], 0)

    def test_optional_not_required(self):
        s = score([[span()]], [[span('b')]], [chunk('1', span('b'))], 1)
        self.assertEqual(s['required_recall'], 0)
        self.assertEqual(s['known_positive_precision'], 1)

    def test_wrong_hash(self):
        s = score([[span()]], [], [chunk('1', span(digest='0'*64))], 1)
        self.assertEqual(s['required_recall'], 0)

    def test_mrr_and_cutoff(self):
        ranked = [chunk('1', span('z')), chunk('2', span())]
        self.assertEqual(score([[span()]], [], ranked, 1)['known_positive_mrr'], 0)
        self.assertEqual(score([[span()]], [], ranked, 2)['known_positive_mrr'], .5)

    def test_no_hits(self):
        self.assertEqual(score([[span()]], [], [], 5)['observed_binary_ndcg'], 0)

    def test_duplicate_chunk_id(self):
        with self.assertRaises(ValueError):
            score([[span()]], [], [chunk('1', span()), chunk('1', span())], 1)
