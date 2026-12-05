import os
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from recorder_archive import backup, restore, export, verify
from recorder_history import History, ET, open_db, trading_date
from recorder_schedule import active


def stamp(day, clock):
    return datetime.fromisoformat(day + "T" + clock).replace(tzinfo=ET).timestamp()


def event(t, volume, size=1, price=100.25, contract="/ESZ26"):
    return {
        "service": "LEVELONE_FUTURES",
        "timestamp": t * 1000,
        "content": [
            {
                "key": "/ES",
                "1": 100,
                "2": 100.25,
                "3": price,
                "8": volume,
                "9": size,
                "10": t * 1000,
                "11": t * 1000,
                "34": contract,
            }
        ],
    }


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "market-history.sqlite3"
        self.hist = History(self.path)
        self.t = stamp("2026-12-04", "10:00:00")

    def record(self, msg, received=None):
        with closing(open_db(self.path)) as db, db:
            self.hist.record(db, received or msg["timestamp"] / 1000, msg)

    def view(self, t=None, mode="full"):
        return self.hist.view(
            "SPX", "/ES", day="2026-12-04", mode=mode, now=t or self.t + 10
        )

    def test_restore_duplicate_gap_rollover(self):
        t = self.t
        for i, vol in enumerate([10000, 12450]):
            self.record(event(t + i, vol, 2450))
        self.assertEqual(self.view()["value"], 2450)
        self.hist = History(self.path)
        self.assertEqual(self.view()["value"], 2450)
        self.assertFalse(self.view()["available"])
        self.record(event(t + 1, 12450, 2450))
        self.record(event(t + 2, 12470, 20))
        self.record(event(t + 3, 12473, 3, 100))
        v = self.view()
        self.assertEqual((v["value"], v["unclassified"]), (2447, 20))
        self.record(event(t + 4, 200, contract="/ESH27"))
        self.record(event(t + 5, 202, 2, contract="/ESH27"))
        self.assertEqual((self.view()["value"], self.view()["contract"]), (2, "/ESH27"))

    def test_scope_rolling_conflation(self):
        t = self.t
        for i in range(6):
            for j in (0, 1):
                self.record(event(t + 60 * i + j, 1000 + 100 * i + j))
        v = self.view(t + 305, "3m")
        self.assertEqual(v["value"], 3)
        self.assertGreater(v["unclassified"], 0)
        self.assertIsNone(self.view(mode="overnight")["value"])
        self.assertEqual(
            self.hist.profile("/ES", "/ESZ26", "2026-12-04")["poc"], 100.25
        )

    def test_archives(self):
        t = self.t
        self.record(event(t, 100))
        self.record(event(t + 1, 105, 5))
        root = self.path.parent
        dest = backup(root, root / "nas")
        restore(dest, root / "restored")
        verify(root / "restored" / self.path.name)
        with self.assertRaises(ValueError):
            restore(dest, root / "restored")
        try:
            import pyarrow.parquet as pq
        except ImportError:
            self.skipTest("optional pyarrow")
        out = export(root, root / "exports", "2026-12-04")
        rows = pq.ParquetFile(
            next(out.glob("session=full/type=raw/**/part.parquet"))
        ).read()
        self.assertEqual(rows.num_rows, 2)

    def test_calendar(self):
        self.assertFalse(active(stamp("2026-12-05", "10:00"), "full"))
        self.assertTrue(active(stamp("2026-12-06", "18:05"), "full"))
        self.assertFalse(active(stamp("2026-11-27", "14:00"), "premarket"))
        self.assertFalse(active(stamp("2026-12-25", "11:00"), "full"))
        self.assertTrue(
            active(stamp("2026-07-06", "09:45"), "custom", "09:40", "10:00")
        )
        self.assertEqual(trading_date(stamp("2026-12-06", "18:05")), "2026-12-07")

    def test_delayed(self):
        t = self.t
        self.record(event(t, 101))
        msg = event(t + 1, 150)
        msg["delayed"] = True
        self.record(msg)
        self.record(event(t + 2, 160))
        self.assertIsNone(self.view()["value"])
        self.assertEqual(self.view()["unclassified"], 59)


class PortabilityTests(unittest.TestCase):
    def test_setup_ignores_original_token_location(self):
        from schwab_dom_auth import SchwabTokens, TOKEN_PATH

        env = {
            "SCHWAB_CLIENT_ID": "example",
            "SCHWAB_CLIENT_SECRET": "example",
            "QD_TOKEN_STORE": "local",
            "SCHWAB_TOKEN_PATH": "X:/originalPC/path.db",
            "SCHWAB_TOKEN_DSN": "postgresql://original.invalid",
        }
        obj = SchwabTokens.from_config(lambda k: env.get(k, ""))
        self.assertEqual(obj._path, TOKEN_PATH)
        self.assertFalse(obj._dsn)

    def test_historical_cash_map_uses_captured_basis(self):
        from schwab_es_map import ESMap
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "quotes.sqlite3"
            es = ESMap(Mock(), path)
            with closing(open_db(path)) as db, db:
                db.execute("insert into basis_samples values(1000,999,'ESZ2026',10)")
                db.execute("insert into basis_samples values(1020,1019,'ESZ2026',12)")
                db.execute(
                    "insert into liquidity values('s','ESZ2026','L1','bids',7350,50,990,1100,1100,'removed')"
                )
            with patch.object(es, "current_basis", return_value=None):
                rows = es.cash_view(900, 1150)["segments"]
            self.assertEqual(
                [(r["price"], r["start"], r["end"]) for r in rows],
                [(7338, 1020, 1064), (7340, 1000, 1020)],
            )

    def test_archived_raw_retention_checks_content(self):
        try:
            import pyarrow
        except ImportError:
            self.skipTest("optional pyarrow")
        from recorder_archive import thin_archived_raw

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            h = History(root / "market-history.sqlite3")
            t = stamp("2026-12-04", "10:00")
            with closing(open_db(h.path)) as db, db:
                h.record(db, t, event(t, 100))
            archive = root / "archive"
            export(root, archive, "2026-12-04")
            with closing(open_db(h.path)) as db, db:
                db.execute("update raw set data='changed'")
            with self.assertRaises(ValueError):
                thin_archived_raw(root, archive, "2026-12-04")
            with closing(open_db(h.path)) as db:
                self.assertEqual(
                    db.execute("select count(*) from raw").fetchone()[0], 1
                )
