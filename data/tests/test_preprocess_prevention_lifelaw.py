"""생활법령 전처리 테스트 (합성 데이터만 사용)."""

import json
import tempfile
import unittest
from pathlib import Path

from data.preprocessing import preprocess_prevention_lifelaw as lifelaw
from data.preprocessing.prevention_living_common import open_source


def envelope(items, total=None):
    return {"response": {"header": {"resultCode": "00"}, "body": {
        "numOfRows": 100, "pageNo": 1, "totalCount": len(items) if total is None else total,
        "items": {"item": items},
    }}}


def node(seq, up, cls, ccf="0", cci="0", cnp="0", csm="900", nm=None):
    return {"seq": seq, "upseq": up, "cls": cls, "ccfNo": ccf, "cciNo": cci, "cnpClsNo": cnp,
            "csmSeq": csm, "nm": nm or f"노드{seq}", "linkUrl": "", "srvYn": "Y"}


TREE = [
    node("1", "0", "CSM"),
    node("2", "1", "CCF", ccf="1"),
    node("3", "2", "CCI", ccf="1", cci="1"),
    node("4", "3", "CNPCLS", ccf="1", cci="1", cnp="1"),
]


def summary(ccf, cci, cnp, csm="900"):
    return {"csmSeq": csm, "ccfNo": ccf, "cciNo": cci, "cnpClsNo": cnp, "title": "제목",
            "tree": "노드2>노드3>", "ov": "<p>개요</p><p>둘째 &lt;줄&gt;</p>", "cnpClsNmLink": "https://example/x"}


def link(prec_no, csm="900", dp="대법원 2022.2.11. 선고 2021다283834 판결"):
    return {"csmSeq": csm, "ccfNo": "1", "cciNo": "1", "cnpClsNo": "1", "precNo": prec_no, "precDp": dp,
            "precGst": "요지\r\n둘째", "judItm": "[1] 쟁점", "precSrc": "https://www.law.go.kr/x",
            "cciNm": "분류", "cnpClsNm": "세부", "title": "", "tree": ""}


def write_area(root, folder, rule_items, summaries, links, rule_total=None, link_total=None):
    area = Path(root) / "생활법령" / folder
    area.mkdir(parents=True, exist_ok=True)
    (area / "rule_class.json").write_text(json.dumps(envelope(rule_items, rule_total), ensure_ascii=False), encoding="utf-8")
    (area / "summary_p1.json").write_text(json.dumps(envelope(summaries), ensure_ascii=False), encoding="utf-8")
    outer = [{"LifeSuperMePrecedentPrecListItem": links, "lifeSuperMePrecedentPrecListCount": len(links)},
             {"LifeSuperMePrecedentPrecLkListItem": [], "lifeSuperMePrecedentPrecLkListCount": 0}]
    payload = envelope(outer, total=len(links) if link_total is None else link_total)
    (area / "prec_list.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


class LifelawTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, scope=("900",)):
        return lifelaw.build(open_source(self.root, legacy=True), scope=scope)

    def test_valid_tree_summary_links(self):
        write_area(self.root, "900_설명", TREE, [summary("1", "1", "1")], [link("1"), link("2")])
        outputs, rejected, results, stats, _ = self.build()

        self.assertEqual(rejected, [])
        self.assertTrue(all(r["status"] == "PASS" for r in results.values()), results)
        nodes = outputs["lifelaw_rule_nodes_cleaned.jsonl"]
        leaf = next(n for n in nodes if n["node_level"] == "CNPCLS")
        self.assertEqual(leaf["path_names"], ["노드1", "노드2", "노드3", "노드4"])
        self.assertIsNone(next(n for n in nodes if n["node_level"] == "CSM")["parent_seq"])

        s = outputs["lifelaw_rule_summaries_cleaned.jsonl"][0]
        self.assertEqual(s["overview_text"], "개요\n둘째 <줄>")
        self.assertEqual(s["rule_node_record_id"], leaf["record_id"])
        self.assertEqual(s["tree_path"], ["노드2", "노드3"])

        links = outputs["lifelaw_precedent_links_cleaned.jsonl"]
        self.assertEqual(len(links), 2)
        self.assertEqual(links[0]["parsed_case_number"], "2021다283834")
        self.assertEqual(links[0]["parsed_decision_date"], "2022-02-11")
        self.assertEqual(stats["per_area"]["900"]["prec_list_other_keys"]["LifeSuperMePrecedentPrecLkListItem"], 0)

    def test_tree_errors_detected(self):
        bad = TREE + [
            node("5", "77", "CCI", ccf="1", cci="2"),          # 부모 없음
            node("6", "1", "CNPCLS", ccf="1", cci="1", cnp="2"),  # 단계 건너뜀
        ]
        write_area(self.root, "900", bad, [summary("1", "1", "1")], [])
        outputs, _, results, _, _ = self.build()
        status = {n["node_seq"]: n["tree_status"] for n in outputs["lifelaw_rule_nodes_cleaned.jsonl"]}

        self.assertEqual(status["5"], "ORPHAN")
        self.assertEqual(status["6"], "PARENT_LEVEL_MISMATCH")
        self.assertEqual(results["rule_tree_integrity"]["status"], "FAIL")

        cycle_nodes = TREE + [node("7", "8", "CCF", ccf="7"), node("8", "7", "CCF", ccf="8")]
        write_area(self.root, "900", cycle_nodes, [], [])
        outputs, _, results, _, _ = self.build()
        cycles = [n for n in outputs["lifelaw_rule_nodes_cleaned.jsonl"] if n["tree_status"] == "CYCLE"]
        self.assertTrue(cycles)
        self.assertTrue(all(n["quality_status"] == "FAIL" for n in cycles))

    def test_summary_candidate_key_duplicate_kept_and_flagged(self):
        write_area(self.root, "900", TREE, [summary("1", "1", "1"), summary("1", "1", "1")], [])
        outputs, _, results, _, _ = self.build()
        summaries = outputs["lifelaw_rule_summaries_cleaned.jsonl"]
        self.assertEqual(len(summaries), 2)
        self.assertEqual(len({s["record_id"] for s in summaries}), 2)
        self.assertEqual(results["summary_candidate_key_unique"]["status"], "FAIL")
        self.assertIn("CANDIDATE_KEY_NOT_UNIQUE", summaries[1]["quality_warnings"])

    def test_total_count_mismatch_and_scope(self):
        write_area(self.root, "900", TREE, [], [link("1")], link_total=3)
        write_area(self.root, "901", [node("1", "0", "CSM", csm="901")], [], [])
        outputs, _, results, _, _ = self.build(scope=["900"])
        self.assertEqual(results["source_total_count"]["status"], "FAIL")
        counts = results["lifelaw_nodes_count_reconciliation"]["counts"]
        self.assertEqual(counts["out_of_scope"], 1)
        self.assertEqual(results["lifelaw_nodes_count_reconciliation"]["status"], "PASS")

    def test_parse_prec_dp_variants(self):
        self.assertEqual(lifelaw.parse_prec_dp("대법원 2012도12363")["parse_status"], "PARSED_WITHOUT_DATE")
        self.assertEqual(lifelaw.parse_prec_dp("")["parse_status"], "EMPTY")
        parsed = lifelaw.parse_prec_dp("대법원 2023.12.7. 자 2023마6507 결정")
        self.assertEqual((parsed["case_number_raw"], parsed["decision_type_raw"]), ("2023마6507", "결정"))


class LifelawCompletenessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_no_input_files_fail(self):
        (self.root / "x.txt").write_text("not lifelaw", encoding="utf-8")
        _, _, results, _, _ = lifelaw.build(open_source(self.root, legacy=True))  # 필수 분야: sources.yaml
        self.assertEqual(results["lifelaw_required_responses"]["status"], "FAIL")
        self.assertEqual(results["scope_coverage"]["status"], "FAIL")
        self.assertEqual(lifelaw.required_scope(), ["1171", "1406", "1972", "566", "666"])

    def test_required_area_missing_fails(self):
        write_area(self.root, "900", TREE, [summary("1", "1", "1")], [link("1")])
        _, _, results, _, _ = lifelaw.build(open_source(self.root, legacy=True), scope=["900", "901"])
        self.assertEqual(results["lifelaw_required_responses"]["status"], "FAIL")
        self.assertEqual(results["lifelaw_required_responses"]["response_status"]["901"]["rule_class"], "INPUT_MISSING")

    def test_official_zero_links_allowed_but_empty_summary_fails(self):
        write_area(self.root, "900", TREE, [summary("1", "1", "1")], [])
        _, _, results, _, _ = lifelaw.build(open_source(self.root, legacy=True), scope=["900"])
        self.assertEqual(results["lifelaw_required_responses"]["status"], "PASS")
        self.assertEqual(results["lifelaw_required_responses"]["response_status"]["900"]["prec_list"], "OFFICIAL_ZERO")

        write_area(self.root, "900", TREE, [], [])
        _, _, results, _, _ = lifelaw.build(open_source(self.root, legacy=True), scope=["900"])
        self.assertEqual(results["lifelaw_required_responses"]["status"], "FAIL")

    def test_pii_masked_in_html_and_text(self):
        item = summary("1", "1", "1")
        item["ov"] = "<p>문의 tester@example.com / 010-1111-2222</p>"
        bad_link = link("1", dp="대법원 2022.2.11. 선고 2021다283834 판결")
        bad_link["precGst"] = "담당 a&#64;b.kr"
        write_area(self.root, "900", TREE, [item], [bad_link])
        outputs, _, results, _, _ = lifelaw.build(open_source(self.root, legacy=True), scope=["900"])
        dumped = json.dumps(outputs, ensure_ascii=False)
        for raw in ("tester@example.com", "010-1111-2222", "a@b.kr", "a&#64;b.kr"):
            self.assertNotIn(raw, dumped)
        s = outputs["lifelaw_rule_summaries_cleaned.jsonl"][0]
        self.assertEqual(s["pii_masked_counts"], {"EMAIL": 2, "MOBILE_PHONE": 2})
        self.assertEqual(results["lifelaw_residual_pii"]["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
