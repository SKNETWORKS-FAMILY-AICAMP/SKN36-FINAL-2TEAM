import unittest
import pandas as pd
from data.integration.transit_quality.review_subway_transfers import review, line_name, station_name


def fixture(flag_a="O", flag_b="가능", target_a="2호선", delta=0.0001):
    stations = pd.DataFrame({
        "handled_record_id": ["a", "b"],
        "line_key": ["l1", "l2"],
        "line_name": ["1호선", "2호선"],
        "operator": ["operator", "operator"],
        "source_version": ["version", "version"],
        "source_record_id": ["s1", "s2"],
        "station_name": ["테스트역", "테스트(부역명)"],
        "lat": [37.5, 37.5+delta],
        "lon": [127., 127.],
        "transfer_available_raw": [flag_a, flag_b],
    })
    lines = pd.DataFrame({
        "handled_record_id": ["l1", "l2"], "operator": ["operator", "operator"],
        "line_name": ["1호선", "2호선"], "source_version": ["version", "version"],
        "station_record_count": [1, 1],
    })
    declarations = pd.DataFrame({
        "handled_record_id": ["d1", "d2"], "station_key": ["a", "b"],
        "source_record_id": ["s1", "s2"], "target_line_raw": [target_a, "1호선"],
        "transfer_available_raw": [flag_a, flag_b],
        "connection_status": ["DECLARED_NOT_LINKED"]*2,
    })
    spatial = stations[["handled_record_id","lat","lon"]].copy()
    spatial["assignment_status"] = "ASSIGNED"
    spatial["effective_lat"] = spatial.lat
    spatial["effective_lon"] = spatial.lon
    return stations, lines, declarations, spatial


class TestSubwayTransfer(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(station_name("테스트역(별칭)"), "테스트")
        self.assertEqual(line_name("공항철도"), "공항철도선")
        self.assertEqual(line_name("GTX"), "GTX") # do not silently infer line

    def test_reciprocal(self):
        relation, audit, stats = review(*fixture())
        self.assertEqual(len(relation), 2)
        self.assertEqual(stats["undirected_candidate_pairs"], 1)
        self.assertFalse(relation.routing_eligible.any())
        self.assertEqual(len(audit), 2)

    def test_distance_outlier(self):
        args = fixture(delta=0.01)
        relation, audit, _ = review(*args)
        self.assertTrue(relation.empty)
        self.assertEqual(set(audit.review_status), {"COORDINATE_DISTANCE_REVIEW"})

    def test_negative_conflict(self):
        relation, audit, _ = review(*fixture(flag_b="불가능"))
        self.assertTrue(relation.empty)
        self.assertEqual(set(audit.review_status), {"RECIPROCAL_FLAG_CONFLICT","TRANSFER_NEGATIVE"})

    def test_one_sided(self):
        s,l,d,a = fixture()
        relation, audit, _ = review(s,l,d.iloc[:1],a)
        self.assertTrue(relation.empty)
        self.assertEqual(audit.iloc[0].review_status, "ONE_SIDED_DECLARATION")

    def test_same_line(self):
        relation, audit, _ = review(*fixture(target_a="1호선"))
        self.assertTrue(relation.empty)
        self.assertEqual(audit.loc[audit.declaration_key.eq("d1"),"review_status"].item(),"SAME_LINE_OR_BRANCH")

    def test_outside(self):
        s,l,d,a = fixture()
        a.loc[0,"assignment_status"] = "UNASSIGNED"
        relation, audit, _ = review(s,l,d,a)
        self.assertTrue(relation.empty)
        self.assertEqual(set(audit.review_status), {"SOURCE_OUT_OF_SCOPE","TARGET_NOT_FOUND"})

    def test_mismatched_spatial(self):
        s,l,d,a = fixture()
        a.loc[0,"lat"] = 37.6
        with self.assertRaises(AssertionError):
            review(s,l,d,a)

    def test_bad_line_fk(self):
        s,l,d,a = fixture()
        s.loc[0,"line_key"] = "unknown"
        with self.assertRaisesRegex(ValueError,"line_key"):
            review(s,l,d,a)

    def test_bad_declaration_fk(self):
        s,l,d,a = fixture()
        d.loc[0,"station_key"] = "unknown"
        with self.assertRaisesRegex(ValueError,"station_key"):
            review(s,l,d,a)
