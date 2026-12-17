"""Frozen December 17 receipt/approval-boundary evidence; no trading decisions."""
import copy
from datetime import datetime, timedelta, timezone
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from paper_entry_audit import remember_book, save_entry_events
from research_journal import Journal

NOW = datetime(2026,12,17,17,31,36,66000,tzinfo=timezone.utc)
CODE = "QQQ261217C00664000"

def fixture(receipt):
    trade = dict(entry_audit=True,id="frozen-qqq",symbol="QQQ",session="2026-12-17",
        track="Volatility compression breakout",origin="2026-12-17T17:31:21.569868+00:00",
        state="PENDING",plan={"contract_recommendation":{"expires_at":NOW.isoformat(),
            "selected":{"contract":CODE}}})
    row = dict(at=datetime(2026,12,17,17,31,35,281000,tzinfo=timezone.utc),
        received_at=receipt,source="Webull",bid=1.52,ask=1.53,bid_size=21,ask_size=102)
    return trade,row,datetime.fromisoformat(trade["origin"])

class ApprovalAuditTests(unittest.TestCase):
    def test_frozen_late_receipt_keeps_book_without_qualified_event(self):
        trade,row,earliest=fixture(datetime(2026,12,17,17,31,36,480916,tzinfo=timezone.utc))
        remember_book(trade,CODE,row,earliest,"passed")
        self.assertIn("first_book",trade["_entry_observations"])
        self.assertNotIn("qualified_book",trade["_entry_observations"])
        self.assertFalse(trade["_entry_observations"]["first_book"]["rank_valid_at_receipt"])
        self.assertEqual(trade["state"],"PENDING")

    def test_fresh_receipt_retains_qualification(self):
        trade,row,earliest=fixture(NOW-timedelta(milliseconds=100))
        original=copy.deepcopy(row)
        remember_book(trade,CODE,row,earliest,"passed")
        self.assertTrue(trade["_entry_observations"]["qualified_book"]["rank_valid_at_receipt"])
        self.assertEqual(row,original)
        self.assertNotIn("fills",trade)

    def test_equal_boundary_is_expired(self):
        trade,row,earliest=fixture(NOW)
        remember_book(trade,CODE,row,earliest,"passed")
        self.assertNotIn("qualified_book",trade["_entry_observations"])

    def test_missing_receipt_cannot_qualify_known_expiry(self):
        trade,row,earliest=fixture(None)
        remember_book(trade,CODE,row,earliest,"passed")
        self.assertNotIn("qualified_book",trade["_entry_observations"])

    def test_sqlite_retains_first_observation_without_backfill(self):
        trade,row,earliest=fixture(NOW+timedelta(milliseconds=400))
        with TemporaryDirectory() as folder:
            journal=Journal(path=Path(folder)/"audit.sqlite3",dsn="")
            remember_book(trade,CODE,row,earliest,"passed")
            with journal.connection() as db:
                save_entry_events(journal,db,trade,NOW+timedelta(seconds=1))
            saved=journal.records("QQQ","paper_entry_event",scope="2026-12-17")
        self.assertEqual([r["payload"]["stage"] for r in saved],["first_book"])
        self.assertEqual(saved[0]["payload"]["book"]["quote_at"],row["at"].isoformat())
        self.assertNotIn("_entry_observations",trade)

    def test_failed_quote_gate_does_not_qualify(self):
        trade,row,earliest=fixture(NOW-timedelta(milliseconds=100))
        remember_book(trade,CODE,row,earliest,"missing_size")
        self.assertNotIn("qualified_book",trade["_entry_observations"])

