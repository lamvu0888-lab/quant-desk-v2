import unittest
from exit_performance import replay_premium_baseline, summarize


class ExitResearchRegression(unittest.TestCase):
    def trade(self, tp2=None, qty=1):
        return {
            "id": "fixture-option", "state": "CLOSED", "symbol": "SPX",
            "track": "SPY–QQQ relative strength", "qty": qty,
            "opened": "2026-12-23T15:00:00+00:00",
            "deadline": "2026-12-23T15:02:00+00:00",
            "entry_ask": 2.0, "multiplier": 100,
            "plan": {"direction": 1, "stop": 99, "tp1": 101, "tp2": tp2,
                     "setup": "SPY–QQQ relative strength", "structural_risk": {"buffer": 0.1}},
            "fills": [{"at": "2026-12-23T15:00:30+00:00", "qty": qty,
                       "bid": 1.4, "pnl": -61.3 * qty, "reason": "30% PREMIUM STOP"}],
        }

    @staticmethod
    def point(second, spot, bid, size=2):
        at = f"2026-12-23T15:00:{second:02d}+00:00"
        return {"at": at, "spot_at": at, "spot": spot, "bid": bid, "size": size}

    def test_single_target_optional_tp2(self):
        result = replay_premium_baseline(self.trade(), [
            self.point(15, 100.5, 2.1), self.point(30, 101.1, 2.4)])
        self.assertEqual(result["fills"][0]["reason"], "TP1")
        self.assertAlmostEqual(result["fills"][0]["pnl"], 38.7)

    def test_two_targets_unchanged(self):
        result = replay_premium_baseline(self.trade(102, 2), [
            self.point(15, 101.1, 2.4), self.point(30, 102.1, 2.8)])
        self.assertEqual([f["reason"] for f in result["fills"]], ["TP1", "TP2"])

    def test_legacy_twenty_percent_replay_unchanged(self):
        result = replay_premium_baseline(self.trade(), [self.point(15, 100.5, 1.6)])
        self.assertEqual(result["fills"][0]["reason"], "20% PREMIUM STOP")

    def test_thirty_percent_counted_in_exit_summary(self):
        row = summarize([self.trade()], slippage=0)[0]
        self.assertEqual(row["Stop before TP1"], 1)
        self.assertAlmostEqual(row["Net $"], -61.3)

    def test_no_replay_if_missing_coverage(self):
        self.assertIsNone(replay_premium_baseline(self.trade(), [{
            "at": "2026-12-23T15:01:31+00:00",
            "spot_at": "2026-12-23T15:01:31+00:00", "spot": 101.5,
            "bid": 2.8, "size": 2}]))


if __name__ == "__main__":
    unittest.main()
