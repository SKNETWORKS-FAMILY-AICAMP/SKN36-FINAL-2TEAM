import pandas as pd
import unittest

from data.integration.transit_quality.review_bus_route_sequence import review, verify_source


def sample(seq=(1, 4, 5)):
    n = len(seq)
    return pd.DataFrame({
        "handled_record_id": [f"h{i}" for i in range(n)],
        "route_key": ["key"] * n, "route_id": ["100"] * n,
        "stop_sequence": list(seq), "node_id": [str(i + 10) for i in range(n)],
        "stop_name": ["stop"] * n, "source_version": ["sha256:abc"] * n,
    })


class TestBusRouteSequence(unittest.TestCase):
    def test_internal_gap_and_preserved_input(self):
        src = sample()
        out, audit, stats = review(src)
        pd.testing.assert_frame_equal(src, out[src.columns])
        self.assertEqual(out.observed_sequence.tolist(), [1, 2, 3])
        self.assertEqual(out.sequence_edge_eligible.tolist(), [False, False, True])
        self.assertEqual(out.sequence_gap_before.tolist(), [False, True, False])
        self.assertEqual(audit.missing_source_sequence.tolist(), [2, 3])
        self.assertEqual(stats["internal_gap_intervals"], 1)
        self.assertEqual(stats["internal_missing_sequence_slots"], 2)

    def test_consecutive_and_unsorted(self):
        src = sample((3, 1, 2))
        out, audit, stats = review(src)
        self.assertEqual(out.observed_sequence.tolist(), [3, 1, 2])
        self.assertTrue(audit.empty)
        self.assertEqual(stats["internal_gap_routes"], 0)
        self.assertEqual(out.sequence_edge_eligible.tolist(), [True, False, True])

    def test_non_one_start_is_separate(self):
        out, audit, stats = review(sample((2, 3, 4)))
        self.assertEqual(len(audit), 0)
        self.assertEqual(stats["non_one_start_routes"], 1)
        self.assertEqual(out.iloc[0].adjacency_status, "FIRST_OBSERVED_NODE")
        self.assertFalse(out.iloc[0].sequence_edge_eligible)

    def test_duplicate_sequence_rejected(self):
        with self.assertRaisesRegex(ValueError, "Duplicate source sequence"):
            review(sample((1, 1, 3)))

    def test_invalid_sequence(self):
        for bad in [0, -1, 2.5, None]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "positive integers"):
                review(sample((1, bad, 4)))

    def test_separate_routes(self):
        second = sample((1, 2, 3)).assign(route_key="other", route_id="200",
                                          handled_record_id=["other1", "other2", "other3"])
        out, audit, stats = review(pd.concat([sample(), second], ignore_index=True))
        self.assertEqual(stats["routes"], 2)
        self.assertEqual(stats["internal_gap_routes"], 1)
        self.assertEqual(out.observed_sequence.tolist(), [1, 2, 3, 1, 2, 3])

    def test_source_validation(self):
        src = sample()
        raw = src.rename(columns={"route_id": "ROUTE_ID", "stop_sequence": "순번", "node_id": "NODE_ID"})
        verify_source(src, raw, "abc")
        with self.assertRaisesRegex(ValueError, "hash"):
            verify_source(src, raw, "def")
        with self.assertRaisesRegex(ValueError, "multiset"):
            verify_source(src, raw.iloc[:-1], "abc")

    def test_duplicate_record_id(self):
        src = sample()
        src.loc[1, "handled_record_id"] = src.loc[0, "handled_record_id"]
        with self.assertRaisesRegex(ValueError, "Duplicate handled_record_id"):
            review(src)

    def test_inconsistent_route_keys(self):
        src = sample()
        src.loc[1, "route_id"] = "different"
        with self.assertRaisesRegex(ValueError, "one-to-one"):
            review(src)

    def test_already_reviewed_input(self):
        out, _, _ = review(sample())
        with self.assertRaisesRegex(ValueError, "already contains"):
            review(out)
