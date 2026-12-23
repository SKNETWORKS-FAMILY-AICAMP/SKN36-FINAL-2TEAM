import unittest
import pandas as pd
from data.integration.transit_quality.close_subway_transfer_review import apply_closeout

class CloseoutTest(unittest.TestCase):
    def fixture(self):
        ledger=pd.DataFrame([dict(declaration_key="d",source_station_key="a",
            target_station_key=None,source_station_name="서울역",source_line_name="경의중앙선",
            target_line_raw="1호선",review_status="TRANSFER_NEGATIVE",disposition="PENDING_EVIDENCE")])
        master=pd.DataFrame([dict(handled_record_id="a",station_name="서울역",line_name="경의중앙선"),
                             dict(handled_record_id="b",station_name="서울역",line_name="1호선")])
        evidence=pd.DataFrame([dict(declaration_key="d",source_station_key="a",target_station_key="b",
            source_station_name="서울역",source_line_name="경의중앙선",target_line_raw="1호선",
            original_review_status="TRANSFER_NEGATIVE",final_review_decision="CONDITIONAL_OUT_OF_GATE",
            review_pair_id="p",evidence_url="https://example.org",evidence_summary="source reviewed",
            followup_dependency="current conditions",review_date="2026-12-23")])
        return ledger,evidence,master

    def test_reverse_null_target_retains_source_and_gets_evidence(self):
        ledger,evidence,master=self.fixture()
        result,details,pairs=apply_closeout(ledger,evidence,master)
        pd.testing.assert_frame_equal(result[ledger.columns],ledger)
        self.assertEqual(details.iloc[0].reviewed_target_station_key,"b")
        self.assertEqual(details.iloc[0].closeout_evidence_summary,"source reviewed")
        self.assertFalse(result.service_ready.any())

    def test_missing_review_fails(self):
        ledger,evidence,master=self.fixture()
        with self.assertRaises(ValueError):
            apply_closeout(ledger,evidence.iloc[0:0],master)

    def test_missing_station_fails(self):
        ledger,evidence,master=self.fixture()
        with self.assertRaises(ValueError):
            apply_closeout(ledger,evidence,master.iloc[:1])

if __name__=="__main__":
    unittest.main()
