"""Frozen session-selector checks using a disposable journal; no provider calls."""
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from futures_lab.evidence import review
from futures_lab.worker import KIND, blank
from research_journal import Journal


AT = datetime(2026, 12, 21, 22, tzinfo=timezone.utc)


class TracedJournal(Journal):
    def records(self, symbol, kind, **kwargs):
        result = super().records(symbol, kind, **kwargs)
        self.payload_reads.append((symbol, kind, kwargs.get("scope"), len(result)))
        return result


class ReviewUI:
    """Minimal UI boundary: execute the real review() and real SQL."""
    def __init__(self, symbol, day=None, topic="Data Health"):
        self.symbol, self.day, self.topic = symbol, day, topic
        self.dates, self.messages, self.infos = [], [], []

    def selectbox(self, label, options, **kwargs):
        if label == "Review evidence":
            return self.topic
        self.dates = list(options)
        return self.day or self.dates[0]

    def radio(self, *args, **kwargs):
        return self.symbol

    def write(self, *args, **kwargs):
        self.messages.append(args)

    def info(self, message):
        self.infos.append(message)

    def caption(self, *args, **kwargs):
        pass


class LearningReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.j = TracedJournal(Path(self.tmp.name) / "frozen.sqlite", dsn="")
        self.j.payload_reads = []

    def show(self, symbol, day=None, topic="Data Health", journal=None):
        ui = ReviewUI(symbol, day, topic)
        with patch.dict(sys.modules, {"streamlit": ui}):
            review(self.j if journal is None else journal)
        return ui

    def test_options_only_load_selected_latest_revision(self):
        kind = "paper_learning_review"
        # A late correction can make a historical scope the latest row.
        for i in range(13):
            day = f"2026-12-{i+1:02}"
            self.j.insert(f"spy-{i}", "SPY", kind, day, AT+timedelta(minutes=i),
                          {"scan_count": i, "backfill": {"label": day}, "evidence": "x"*100_000})
        chosen = "2026-12-04"
        self.j.insert("spy-revised", "SPY", kind, chosen, AT+timedelta(hours=1),
                      {"scan_count": 999, "backfill": {"label": "corrected"}})
        self.j.insert("qqq-other", "QQQ", kind, chosen, AT, {"scan_count": 123})
        ui = self.show("SPY", chosen)
        self.assertEqual(ui.dates, [f"2026-12-{i:02}" for i in range(13, 0, -1)])
        self.assertIn(("Saved scans", 999), ui.messages)
        self.assertIn(("Coverage", {"label": "corrected"}), ui.messages)
        self.assertEqual(self.j.payload_reads, [("SPY", kind, chosen, 1)])

    def test_futures_only_load_selected_session(self):
        for i, day in enumerate(("2026-12-18", "2026-12-21")):
            state = blank(day)
            state.update(status=f"saved {day}", bars=[{"time": AT.isoformat()}],
                         quote_count=i+25, quote={"source": "Schwab"}, evidence="x"*200_000)
            self.j.insert(f"mes-{day}", "MES", KIND, day, AT+timedelta(minutes=i), state)
        ui = self.show("MES", "2026-12-18")
        self.assertEqual(ui.dates, ["2026-12-21", "2026-12-18"])
        self.assertIn(("saved 2026-12-18",), ui.messages)
        self.assertIn(("Accepted quote samples", 25), ui.messages)
        self.assertEqual(self.j.payload_reads, [("MES", KIND, "2026-12-18", 1)])

    def test_original_limit_and_duplicate_scope_order_are_preserved(self):
        kind = "paper_learning_review"
        self.j.insert("old", "SPX", kind, "2026-12-17", AT,
                      {"scan_count": 1})
        for i in range(30):
            self.j.insert(f"new-{i:02}", "SPX", kind, "2026-12-21",
                          AT+timedelta(minutes=i+1), {"scan_count": i})
        ui = self.show("SPX")
        self.assertEqual(ui.dates, ["2026-12-21"])
        self.assertIn(("Saved scans", 29), ui.messages)
        self.assertEqual(self.j.payload_reads, [("SPX", kind, "2026-12-21", 1)])

    def test_empty_history_does_not_read_payloads(self):
        ui = self.show("MNQ")
        self.assertTrue(ui.infos)
        self.assertEqual(self.j.payload_reads, [])

    def test_selected_snapshot_disappears_between_reads(self):
        kind = "paper_learning_review"
        day = "2026-12-21"
        self.j.insert("spx-selected", "SPX", kind, day, AT, {"scan_count": 10})
        with patch.object(self.j, "records", return_value=[]) as fetch:
            ui = self.show("SPX", day)
        fetch.assert_called_once_with("SPX", kind, scope=day, limit=1)
        self.assertEqual(ui.dates, [day])
        self.assertIn(day, ui.infos[0])
        self.assertEqual(ui.messages, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
