"""Display-only regression for the frozen December 16 Chart Match rejection."""
import unittest
from datetime import datetime, timezone

from paper_evidence import safe_rank_counts, stages


REASON = "The modeled gain is within Monte Carlo sampling noise."
NOW = datetime(2026, 12, 16, 17, 10, 15, 23171, tzinfo=timezone.utc)


class RankNoiseLabelTests(unittest.TestCase):
    def test_saved_rejection_keeps_exact_engine_reason(self):
        plan = {"setup": "Chart Match Breakout", "status": "WAIT", "direction": -1,
                "contract_recommendation": {"status": "unavailable", "reason": REASON}}
        row = stages(plan, "QQQ", NOW)
        self.assertEqual(row["rank_gate"], REASON)
        self.assertEqual(row["rank"], "unavailable")
        self.assertFalse(row["selected"])
        self.assertIsNone(row["contract"])
        self.assertEqual(plan["status"], "WAIT")

    def test_twenty_rejections_keep_their_known_label(self):
        self.assertEqual(safe_rank_counts({REASON: 20}), {REASON: 20})

    def test_unknown_text_remains_redacted(self):
        self.assertEqual(safe_rank_counts({"private provider response": 2}),
                         {"Other contract check": 2})

    def test_known_label_requires_exact_match(self):
        unsafe = REASON + " private provider response"
        self.assertEqual(safe_rank_counts({unsafe: 1}), {"Other contract check": 1})
        row = stages({"contract_recommendation": {"status": "unavailable", "reason": unsafe}}, "QQQ", NOW)
        self.assertEqual(row["rank_gate"], "Strategy gate unclassified")

    def test_existing_stale_label_and_invalid_counts_are_unchanged(self):
        self.assertEqual(safe_rank_counts({"Stale quote": 3, REASON: True,
                                          "Delayed quote": -1, "Wide spread": 0}),
                         {"Stale quote": 3})
