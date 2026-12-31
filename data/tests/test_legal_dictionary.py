import unittest
from pathlib import Path
import tempfile
import json
import shutil

from data.handling.legal.dictionary.query_dictionary import LegalDictionary, CONFIG
from data.handling.legal.dictionary.audit_variants import audit_variants
from data.handling.legal.dictionary.audit_dictionary import load_config


class TestDictionary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = LegalDictionary()

    def test_all_canonical(self):
        for tid, word in self.d.terms.items():
            with self.subTest(word=word):
                result = self.d.expand(word)
                self.assertIn(tid, {r['term_id'] for r in result['matched_terms']})
                self.assertEqual(result['original_query'], word)

    def test_all_aliases(self):
        aliases = json.loads((CONFIG / "aliases.yaml").read_text(encoding="utf-8"))
        for row in aliases:
            with self.subTest(alias=row["alias_id"]):
                result = self.d.expand(row["text"])
                self.assertIn(row["term_id"], {r["term_id"] for r in result["matched_terms"]})

    def test_patterns(self):
        samples = {"보일러가 고장나서 걱정입니다": "REPAIR", "전세금이 아직 안돌려져요": "DEPOSIT_RETURN", "집세가 갑자기 올라요": "RENT_INCREASE"}
        for query, issue in samples.items():
            with self.subTest(query=query):
                result = self.d.expand(query)
                if issue:
                    self.assertIn(issue, {r["issue_id"] for r in result["issue_candidates"]})
                self.assertEqual(query, result["original_query"])

    def test_primary_issue_hints(self):
        for iid, ids in self.d.primary.items():
            with self.subTest(issue=iid):
                result = self.d.expand(self.d.terms[ids[0]])
                self.assertIn(iid, {r['issue_id'] for r in result['issue_candidates']})

    def test_no_general_deposit_issue(self):
        self.assertEqual(self.d.expand('보증금')['issue_candidates'], [])

    def test_nested_term(self):
        result = self.d.expand('임차권등기명령')
        self.assertEqual([r['canonical'] for r in result['matched_terms']], ['임차권등기명령'])

    def test_alias(self):
        self.assertIn('임대인', self.d.expand('집 주인')['search_keywords'])

    def test_no_hit(self):
        r = self.d.expand('오늘 저녁 메뉴')
        self.assertEqual(r['matched_terms'], [])
        self.assertEqual(r['issue_candidates'], [])
        self.assertEqual(r['search_queries'], ['오늘 저녁 메뉴'])

    def test_original_and_disabled(self):
        q = '  계약 만기 전 이사 고민  '
        r = self.d.expand(q)
        self.assertEqual(r['search_queries'][0], q)
        self.assertFalse(r['production_enabled'])
        self.assertFalse(r['coverage_gate_enabled'])

    def test_invalid(self):
        for q in (None, '', '  ', '가'*2001):
            with self.subTest(q=str(q)[:10]):
                with self.assertRaises(ValueError):
                    self.d.expand(q)

    def test_source_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'fixture.jsonl'
            p.write_text(json.dumps({'original_text':'보증금의 반환', 'handled_record_id':'fixture-1'}, ensure_ascii=False)+'\n', encoding='utf-8')
            r = audit_variants(CONFIG, p)
            row = next(x for x in r['results'] if x['canonical']=='임대차보증금 반환')
            self.assertEqual(row['phrase_count'], 1)
            self.assertEqual(row['sample_record_ids'], ['fixture-1'])
            self.assertFalse(r['production_enabled'])


    def test_config_file_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            copied = Path(tmp) / 'config'
            shutil.copytree(CONFIG, copied)
            for filename in ('terms.yaml', 'aliases.yaml', 'issues.yaml', 'issue_evidence.yaml', 'routing_hints.json', 'source_variants.json'):
                with self.subTest(filename=filename):
                    file = copied / filename
                    original = file.read_bytes()
                    try:
                        file.write_bytes(original + b' ')
                        with self.assertRaisesRegex(ValueError, 'Hash mismatch'):
                            LegalDictionary(copied)
                    finally:
                        file.write_bytes(original)

    def test_production_switch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            copied = Path(tmp) / 'config'
            shutil.copytree(CONFIG, copied)
            file = copied / 'manifest.json'
            manifest = json.loads(file.read_text(encoding='utf-8'))
            manifest['production_enabled'] = True
            file.write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Draft must be disabled'):
                LegalDictionary(copied)

    def test_empty_evidence_disabled(self):
        _, data = load_config(CONFIG)
        for item in data['issue_evidence']:
            self.assertFalse(item['coverage_gate_enabled'])
            self.assertEqual(item['required_evidence'], [])
            self.assertEqual(item['optional_evidence'], [])

    def test_repeat_is_deterministic(self):
        q = '임대인과 임차인이 계약에 대해 이야기합니다'
        self.assertEqual(self.d.expand(q), self.d.expand(q))

    def test_no_duplicate_query_strings(self):
        result = self.d.expand('임대인 임대인 집주인')
        self.assertEqual(len(result['search_queries']), len(set(result['search_queries'])))

    def test_query_length_limit(self):
        q = '가' * 2000
        self.assertEqual(self.d.expand(q)['original_query'], q)


    def issue_ids(self, query):
        return {item['issue_id'] for item in self.d.expand(query)['issue_candidates']}

    def test_early_termination_remaining_period(self):
        self.assertIn('EARLY_TERMINATION', self.issue_ids('계약기간이 남았는데 이사를 가고 싶어요'))

    def test_early_termination_before_expiry(self):
        self.assertIn('EARLY_TERMINATION', self.issue_ids('임대차기간이 끝나기 전에 퇴거하고 싶어요'))

    def test_no_early_termination_general_period(self):
        self.assertNotIn('EARLY_TERMINATION', self.issue_ids('계약기간은 얼마나 되나요'))

    def test_no_early_termination_expired(self):
        self.assertNotIn('EARLY_TERMINATION', self.issue_ids('계약기간이 끝났는데 이사를 가요'))

    def test_monthly_rent_alias(self):
        self.assertIn('차임', self.d.expand('집주인이 월세를 갑자기 올리겠대요')['search_keywords'])

    def test_monthly_rent_general_no_increase(self):
        self.assertNotIn('RENT_INCREASE', self.issue_ids('월세가 얼마인가요'))

    def test_repair_cost_alias(self):
        self.assertIn('수선', self.d.expand('보일러가 고장났는데 수리비를 제가 내야 하나요')['search_keywords'])

    def test_repair_cost_issue(self):
        self.assertIn('REPAIR', self.issue_ids('보일러가 고장났는데 수리비를 제가 내야 하나요'))

    def test_registration_fixed_date_combined(self):
        self.assertTrue({'FIXED_DATE', 'OPPOSABILITY', 'PREFERENTIAL_PAYMENT'} <= self.issue_ids('전입신고랑 확정일자는 언제 해야 하나요'))

    def test_registration_fixed_date_reverse(self):
        self.assertTrue({'FIXED_DATE', 'OPPOSABILITY', 'PREFERENTIAL_PAYMENT'} <= self.issue_ids('확정일자와 전입신고 순서가 궁금해요'))

    def test_fixed_date_alone_no_combination(self):
        self.assertNotIn('PREFERENTIAL_PAYMENT', self.issue_ids('확정일자는 어디서 받나요'))

    def test_renewal_refusal_combined(self):
        self.assertTrue({'RENEWAL_REQUEST', 'RENEWAL_REFUSAL'} <= self.issue_ids('계약갱신을 요구했는데 집주인이 거절했어요'))

    def test_renewal_request_no_refusal(self):
        self.assertNotIn('RENEWAL_REFUSAL', self.issue_ids('계약갱신을 요구하고 싶어요'))

    def test_auction_deposit_combined(self):
        self.assertTrue({'AUCTION_DISTRIBUTION', 'DEPOSIT_RETURN'} <= self.issue_ids('집주인이 보증금을 안 돌려주고 집이 경매에 넘어갔어요'))

    def test_title_mortgage_combined(self):
        self.assertTrue({'TITLE_CHECK', 'MORTGAGE_RISK'} <= self.issue_ids('등기부등본에 근저당권이 있어요'))

    def test_brokerage_fee(self):
        self.assertIn('BROKERAGE', self.issue_ids('부동산에서 중개수수료를 너무 많이 요구해요'))

    def test_draft_version_and_counts(self):
        manifest, data = load_config(CONFIG)
        self.assertEqual(manifest['dictionary_version'], '0.1.2-draft')
        self.assertEqual(manifest['counts'], {'terms': 100, 'aliases': 502, 'issues': 30})
        self.assertEqual(len(data['aliases']), 502)
        self.assertFalse(manifest['production_enabled'])

if __name__ == '__main__':
    unittest.main()
