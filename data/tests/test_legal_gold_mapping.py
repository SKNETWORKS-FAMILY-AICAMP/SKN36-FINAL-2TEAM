import unittest
from data.validation.legal_rag.map_gold_sources import Mapper, parse_locator, node_number, build_report, CONTRACT_FILE, CONTRACT_VERSION


def law_record(rid='a', **kwargs):
    return dict(handled_record_id=rid, record_type='article', law_name='주택임대차보호법', law_mst='276291', effective_from='2026-01-02', article_code='000302', original_text='예시 본문', **kwargs)


def evidence(locator='제3조의2', **kwargs):
    row = dict(source_key='H', locator=locator, document_name='주택임대차보호법', document_version='법률 제21065호', document_effective_date='2026-01-02')
    row.update(kwargs)
    return row


class TestMapping(unittest.TestCase):
    def setUp(self):
        self.article = law_record()
        self.paragraph = {**law_record('p'), 'record_type': 'paragraph', 'node_number': '②', 'parent_id': 'a', 'original_text': '항 본문'}
        self.item = {**law_record('i'), 'record_type': 'item', 'node_number': '1.', 'parent_id': 'p', 'original_text': '호 본문'}
        self.mapper = Mapper([self.article, self.paragraph, self.item])

    def test_parse(self):
        self.assertEqual(parse_locator('제3조의2 제2항 제1호'), ('000302', '2', '1'))
        self.assertEqual(parse_locator('제640조'), ('064000', None, None))
        self.assertIsNone(parse_locator('부칙'))

    def test_node_number(self):
        for value in ['②', '제2항', '2.', '2)', 2]:
            with self.subTest(value=value): self.assertEqual(node_number(value), 2)

    def test_article_subtree(self):
        status, candidates = self.mapper.map(evidence())
        self.assertEqual(status, 'LOCATOR_CANDIDATE')
        self.assertEqual({r['corpus_record_id'] for r in candidates}, {'a', 'p', 'i'})

    def test_paragraph_and_item(self):
        status, candidates = self.mapper.map(evidence('제3조의2제2항제1호'))
        self.assertEqual(status, 'LOCATOR_CANDIDATE')
        self.assertEqual([r['corpus_record_id'] for r in candidates], ['i'])
        self.assertEqual(candidates[0]['source_span']['end'], len('호 본문'))

    def test_no_node_no_parent_fallback(self):
        self.assertEqual(self.mapper.map(evidence('제3조의2제5항')), ('NO_NODE', []))

    def test_wrong_version(self):
        self.assertEqual(self.mapper.map(evidence(document_version='wrong')), ('VERSION_MISMATCH', []))

    def test_wrong_edition(self):
        mapper = Mapper([{**self.article, 'law_mst': 'wrong'}])
        self.assertEqual(mapper.map(evidence()), ('NO_ARTICLE', []))

    def test_ambiguous(self):
        mapper = Mapper([self.article, law_record('a2')])
        self.assertEqual(mapper.map(evidence())[0], 'AMBIGUOUS_ARTICLE')

    def test_contract_page_only(self):
        row = dict(handled_record_id='t', authority_type='CONTRACT_TEMPLATE', source_file_name=CONTRACT_FILE, document_version=CONTRACT_VERSION, record_type='blocks', page_number=2, original_text='계약 예시')
        mapper = Mapper([row, {**row, 'handled_record_id': 'old', 'document_version': 'old'}])
        status, candidates = mapper.map(evidence('제4조(2쪽)', source_key='T', document_version='2023년 수정본(공식 PDF)'))
        self.assertEqual(status, 'PAGE_REVIEW_REQUIRED')
        self.assertEqual([r['corpus_record_id'] for r in candidates], ['t'])

    def test_wrong_split(self):
        with self.assertRaises(ValueError): build_report([{'question_id': 'q', 'split': 'HOLDOUT'}], self.mapper, 'DEV')

    def test_report_unverified(self):
        row = dict(question_id='q', split='DEV', required_evidence=[evidence()], optional_evidence=[], diagnostic_evidence=[], fixture_excluded_evidence=[])
        report = build_report([row], self.mapper, 'DEV')
        self.assertFalse(report['gold_verified'])
        self.assertFalse(report['service_approved'])
        self.assertEqual(report['questions'][0]['evidence'][0]['verification_status'], 'PENDING_HUMAN_REVIEW')

    def test_duplicate_id(self):
        with self.assertRaises(ValueError): Mapper([self.article, self.article])

    def test_missing_parent(self):
        with self.assertRaises(ValueError): Mapper([self.paragraph])


if __name__ == '__main__':
    unittest.main()
