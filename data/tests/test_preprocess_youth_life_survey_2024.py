"""청년 삶 실태조사 2024 전처리 테스트 (합성 CSV만 사용, 실제 MDIS 자료 미사용)."""

import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import load_latest_success
from data.preprocessing import preprocess_youth_life_survey_2024 as survey
from data.preprocessing.prevention_living_common import REPO_ROOT

CONFIG = survey.load_config()
HEADER = ",".join(c["header"] for c in CONFIG["columns"])

# 연령,지역,가구원수,가구주,경제활동,총,식,월세,관리비,교육,통신,교통,오락,개인WT,가구WT
ROWS = [
    "1,11,1,1,1,150,50,40,10,0,5,10,20,123.4567890123,456.7890123456",
    "2,21,3,2,8,0,0,0,0,0,0,0,0,10.5,20.25",              # 총생활비 0 (지출 없음)
    "3,39,2,1,7,100,60,30,10,0,5,0,99,1.0,2.0",           # 세부 합계 > 총생활비, 99는 정상 값
    "3,39,2,1,7,100,60,30,10,0,5,0,99,1.0,2.0",           # 완전 동일 행
    "1,99,1,1,1,100,10,10,10,10,10,10,10,1.0,1.0",        # 잘못된 지역 코드
]


def write_csv(path, rows=ROWS):
    Path(path).write_bytes(("\r\n".join([HEADER, *rows]) + "\r\n").encode("cp949"))
    return Path(path)


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.csv = write_csv(Path(self.tmp.name) / "survey.csv")
        self.rows, self.rejected, self.results, self.stats, self.sha = survey.build(
            self.csv.read_bytes(), self.csv.name, CONFIG
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_counts_and_rejects_without_values(self):
        self.assertEqual(self.results["survey_count_reconciliation"]["counts"],
                         {"input": 5, "accepted": 4, "duplicate": 0, "rejected": 1, "out_of_scope": 0})
        self.assertEqual(self.rejected[0]["reason_codes"], ["INVALID_CODE:survey_region_code"])
        self.assertNotIn("99", json.dumps(self.rejected[0]["reason_codes"]))
        self.assertEqual(self.rejected[0]["source_row_number"], 5)

    def test_amount_conversion_zero_and_99(self):
        first, zero, exceed = self.rows[0], self.rows[1], self.rows[2]
        self.assertEqual(first["total_living_expense_manwon"], 150)
        self.assertEqual(first["total_living_expense_krw"], 1_500_000)
        self.assertEqual(first["total_living_expense_raw"], "150")
        self.assertEqual(zero["total_living_expense_manwon"], 0)
        self.assertEqual(zero["total_living_expense_krw"], 0)
        self.assertEqual(exceed["culture_recreation_expense_manwon"], 99)

    def test_items_not_forced_to_total(self):
        exceed = self.rows[2]
        self.assertTrue(exceed["items_exceed_total"])
        self.assertIn("ITEMS_SUM_EXCEEDS_TOTAL", exceed["quality_warnings"])
        self.assertEqual(exceed["total_living_expense_manwon"], 100)  # 총생활비를 다시 만들지 않음
        self.assertEqual(self.stats["items_sum_exceeds_total_rows"], 2)

    def test_duplicates_kept_and_ids_by_position(self):
        a, b = self.rows[2], self.rows[3]
        self.assertEqual(a["duplicate_row_group_id"], b["duplicate_row_group_id"])
        self.assertEqual(a["duplicate_row_group_size"], 2)
        self.assertNotEqual(a["record_id"], b["record_id"])
        self.assertEqual(len(self.rows), 4)

        again = survey.build(self.csv.read_bytes(), self.csv.name, CONFIG)[0]
        self.assertEqual([r["record_id"] for r in again], [r["record_id"] for r in self.rows])

    def test_codes_and_weights(self):
        first = self.rows[0]
        self.assertEqual(first["survey_region_code"], "11")
        self.assertEqual(first["survey_region_label"], "서울")
        self.assertNotIn("sido_cd", first)
        self.assertEqual(first["person_weight_raw"], "123.4567890123")
        self.assertEqual(first["person_weight"], 123.4567890123)
        self.assertEqual(first["household_weight"], 456.7890123456)
        self.assertEqual(first["survey_year"], 2024)
        self.assertEqual(first["reference_year"], 2023)
        self.assertEqual(first["expense_scope"], "household_consumption_expenditure")

    def test_header_mismatch_refused(self):
        bad = Path(self.tmp.name) / "bad.csv"
        bad.write_bytes("a,b\r\n1,2\r\n".encode("cp949"))
        with self.assertRaises(ValueError):
            survey.build(bad.read_bytes(), bad.name, CONFIG)


class RunTest(unittest.TestCase):
    def test_repo_output_refused(self):
        with self.assertRaises(ValueError):
            survey.ensure_restricted_output(REPO_ROOT / "data" / "storage" / "interim" / "living")

    def test_end_to_end_parquet(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = write_csv(Path(tmp) / "survey.csv", ROWS[:4])
            out = Path(tmp) / "restricted"
            args = Namespace(input=str(csv_path), output_dir=str(out), config=str(survey.CONFIG_PATH), run_id=None)

            self.assertEqual(survey.run(args), 0)
            base = out / "youth_life_survey_2024"
            manifest = load_latest_success(base)
            table = pq.read_table(base / manifest["files"][0]["path"])

            self.assertEqual(table.num_rows, 4)
            self.assertEqual(str(table.schema.field("total_living_expense_krw").type), "int64")
            self.assertEqual(manifest["amount_unit"]["multiplier"], 10000)
            self.assertEqual(manifest["input"]["file_name"], "survey.csv")
            self.assertNotIn(str(tmp), json.dumps(manifest, ensure_ascii=False))

            self.assertEqual(survey.run(Namespace(**{**vars(args), "run_id": None})), 0)
            report = json.loads((base / f"runs/{load_latest_success(base)['run_id']}/validation_report.json")
                                .read_text(encoding="utf-8"))
            self.assertEqual(report["reproducibility"], "PASS")


class PromotionPolicyTest(unittest.TestCase):
    def run_survey(self, tmp, rows):
        csv_path = write_csv(Path(tmp) / "survey.csv", rows)
        args = Namespace(input=str(csv_path), output_dir=str(Path(tmp) / "restricted"),
                         config=str(survey.CONFIG_PATH), run_id=None)
        return survey.run(args), Path(tmp) / "restricted" / "youth_life_survey_2024"

    def test_rejected_row_fails_and_keeps_previous_pointer(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, base = self.run_survey(tmp, ROWS[:4])
            self.assertEqual(code, 0)
            good = load_latest_success(base)["run_id"]
            code, _ = self.run_survey(tmp, ROWS)  # 5번째 행 거부
            self.assertEqual(code, 1)
            self.assertEqual(load_latest_success(base)["run_id"], good)

    def test_empty_source_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, base = self.run_survey(tmp, [])
            self.assertEqual(code, 1)
            self.assertIsNone(load_latest_success(base))

    def test_parquet_verification_detects_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = write_csv(Path(tmp) / "s.csv", ROWS[:4])
            rows = survey.build(csv_path.read_bytes(), csv_path.name, CONFIG)[0]
            schema = survey.arrow_schema(CONFIG)
            path = Path(tmp) / "x.parquet"
            pq.write_table(pa.Table.from_pylist(rows, schema=schema), path)
            self.assertTrue(survey.verify_parquet(path, rows, schema))
            for field, value in (("total_living_expense_krw", 1), ("record_id", "x"), ("person_weight", 0.5)):
                changed = [dict(r) for r in rows]
                changed[0][field] = value
                with self.assertRaises(ValueError):
                    survey.verify_parquet(path, changed, schema)


if __name__ == "__main__":
    unittest.main()
