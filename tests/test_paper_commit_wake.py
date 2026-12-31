"""Offline, no provider or worker startup. Run with python -B tests/test_paper_commit_wake.py."""
import ast
import hashlib
import json
import sqlite3
import sys
import time
import types
import unittest
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import paper_scan_timing as timing


def pick(module, names):
    tree = ast.parse((ROOT / (module + ".py")).read_bytes())
    selected = [n for n in tree.body if getattr(n, "name", None) in names or
                isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) in names]
    assert len(selected) == len(names)
    exec(compile(ast.Module(selected, []), module, "exec"), globals())


# Isolate the actual scanner, journal transactions and scheduler dispatch from
# global service imports. Market inputs and contract selection are inert.
pick("research_journal", {"Journal", "SCHEMA", "plan_scope"})
pick("trade_validation", {"settle_candidates", "settle_hedges"})
pick("decision_flow", {"apply_model_gate"})
pick("monitor_engine", {"event_id", "semantic_key", "notification", "strategy_record",
                        "tracked_entry", "check_entry_evidence", "process_paper_scan", "_process_scan"})
tree = ast.parse((ROOT / "paper_abc_scheduler.py").read_bytes())
dispatch = next(t for t in ast.walk(tree) if isinstance(t, ast.Try) and
                any(isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                    and getattr(n.value.func, "id", "") == "process_paper_scan" for n in t.body))
body = [n for n in dispatch.body if not isinstance(n, ast.ImportFrom)]
call_scan = compile(ast.Module(body, []), "scheduler", "exec")
ENTRY_STATES = {"ENTER SHORT", "ENTER LONG"}
ENTRY_COOLDOWN = timedelta(minutes=10)
MIN_ENTRY_SCORE = 80
EARLY = "early"
NOW = datetime(2026, 12, 31, 15, 43, tzinfo=timezone.utc)


def utc(value):
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def session_state(now):
    return {"status": "OPEN"}


def disabled(*args):
    return False


display_plan = simulated_context = feed_has_delay = disabled


def finalize_contract(ctx, plan, read, **kwargs):
    return plan


def paper_records(*args, **kwargs):
    return []


def performance(rows):
    return {}


class Cancel(Exception):
    sqlstate = "57014"


class Memory(Journal):
    def __init__(self, fault):
        self.db = sqlite3.connect(":memory:")
        self.dsn = None
        self.fault = fault
        self.initialize()

    @contextmanager
    def connection(self):
        with self.db:
            yield self.db
            if self.fault == "rollback" and self.db.in_transaction:
                raise Cancel("PRIVATE")

    def records(self, symbol, kind, **kwargs):
        if kind == self.fault:
            raise Cancel("PRIVATE")
        return super().records(symbol, kind, **kwargs)

    def insert(self, *args):
        if self.fault == "late_write":
            raise Cancel("PRIVATE")
        return super().insert(*args)


class Checks(unittest.TestCase):
    def setUp(self):
        for key in ("_recent", "_committed"):
            manager = patch.dict(getattr(timing, key), clear=True)
            manager.start()
            self.addCleanup(manager.stop)

    def test_dispatch(self):
        for early in (True, False):
            for fault in (None, "veto", "candidate", "hedge", "rollback",
                          "decision" if early else "late_write", "cooldown"):
                with self.subTest(early=early, fault=fault):
                    self.case(early, fault)

    def case(self, early, fault):
        j = Memory(fault)
        self.addCleanup(j.db.close)
        if fault == "cooldown":
            with j.connection() as db:
                j._claim_entry_window(db, "QQQ", ("early-paper:" if early else "") + "fixture",
                                      NOW, ENTRY_COOLDOWN)
        ctx = types.SimpleNamespace(ticker="QQQ", session="2026-12-31", price_provider="source",
                                    now=NOW, monitor_features=("paper", "monitor"))
        plan = dict(symbol="QQQ", session=ctx.session, source="source", detected=NOW.isoformat(),
                    setup="fixture", hold=1, direction=-1, blocks=[], missing=[], rank_contracts=True,
                    movement={"price_confirmed": True}, score=95, bar="bar", entry_bar="bar",
                    flow_confirmation={"confirmed": True}, data_reasons=[], price_context_ready=False,
                    confirmation_modes={"status": "EARLY PAPER CANDIDATE" if early else "WAIT"},
                    status="WAIT" if early else "ENTER SHORT")
        read = dict(bars=types.SimpleNamespace(error=False, snapshot=None), candles=[1])
        observed = []

        def reservations():
            rows = j.db.execute("SELECT kind,payload FROM qd25_observation")
            return sum(kind == "early_paper_entry" or bool(json.loads(raw).get("entry_alert_id"))
                       for kind, raw in rows)

        class Wake:
            def set(self):
                observed.append((j.db.in_transaction, reservations()))

        def model_summary(*args):
            ci = (-1, -.1 if fault == "veto" else .1)
            return dict(p_tp1=.65, baseline_p_tp1=.65, stress_p_tp1=.65, ev_ci=ci, baseline_ev_ci=ci)

        mock = types.SimpleNamespace(enabled=disabled)
        env = dict(globals(), ctx=ctx, review_journal=j, plan=plan, read=read,
                   still_allowed=lambda: True, entry_ready=Wake())
        with patch.dict(sys.modules, v3_movement=mock), patch.dict(globals(), model_summary=model_summary):
            if fault in (None, "veto", "cooldown"):
                exec(call_scan, env)
            else:
                with self.assertRaises(Cancel):
                    exec(call_scan, env)
        expected = fault in (None, "decision", "late_write")
        self.assertEqual(observed, [(False, 1)] if expected else [])
        self.assertEqual(reservations(), int(expected))
        if fault == "rollback":
            self.assertEqual(j.db.execute("SELECT count(*) FROM qd26_entry_cooldown").fetchone()[0], 0)

    def test_cancellation(self):
        def fail():
            raise Cancel("PRIVATE")

        with patch("builtins.print") as output:
            for stage in sorted(timing._STAGES):
                for _ in range(2):
                    with self.assertRaises(Cancel):
                        timing.timed("SPX", stage, fail)
            for symbol, stage in [("PRIVATE", "ingest"), ("SPX", "PRIVATE")]:
                with self.assertRaises(Cancel):
                    timing.timed(symbol, stage, fail)
            self.assertEqual(output.call_count, len(timing._STAGES))
            for c in output.call_args_list:
                self.assertNotIn("PRIVATE", c.args[0])
                self.assertEqual(json.loads(c.args[0])["sqlstate"], "57014")
        with patch("builtins.print", side_effect=OSError):
            with self.assertRaises(Cancel):
                timing.timed("QQQ", "ingest", fail)

    def test_poll(self):
        tree = ast.parse((ROOT / "paper_engine.py").read_bytes())
        worker = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "PaperWorker")
        poll = next(n for n in worker.body if isinstance(n, ast.FunctionDef) and n.name == "poll")
        journal = Memory(None)
        self.addCleanup(journal.db.close)
        journal.db.execute("CREATE TABLE qd_hold_trial (body TEXT, state TEXT)")
        trade = dict(id="PRIVATE", state="PENDING", symbol="QQQ", track="early", entry_audit=True,
                     origin=(NOW - timedelta(seconds=2)).isoformat(), plan={})
        risk = types.SimpleNamespace(remaining=lambda *_: (1, None), buying_power=lambda *_: (1, 1),
                                     include=lambda *_: None)
        checked = []
        book = types.SimpleNamespace(
            journal=journal, advisor=None, comparison_advisor=None, ingest=lambda db: None,
            rows=lambda db, where, *a, **kw: [trade] if "PENDING" in where else [],
            save=lambda *_: None, set_meta=lambda *_: None)
        owner = types.SimpleNamespace(ledger=book, get_now=lambda: NOW, webull=None, tradytics=None,
                                      schwab=None, _qd8=None, push=None, permits_entry=lambda t: True)
        env = dict(globals(), BASELINE="original", SHADOW="shadow", KLI="kli", CHART_MATCH="chart",
                   ACTIVE_BOOKS=("original", "early"), PROFILE_BOOKS=(), ROTATION_BOOKS=(),
                   INDEPENDENT_BOOKS=(), ET=timezone.utc, stamp=lambda t: t.isoformat(),
                   ledger_risk=lambda *_: risk, Desk=lambda *a, **kw: types.SimpleNamespace(),
                   attempt_entry=lambda *a, **kw: checked.append(trade["first_fill_check"]),
                   approved_series=lambda *_: (None, "unavailable"), begin_exit_trial=lambda *a, **kw: None,
                   save_entry_events=lambda *_: None)
        exec(compile(ast.Module([poll], []), "poll", "exec"), env)
        with patch.object(timing, "monotonic_ns", return_value=1_000_000):
            timing.committed(Event(), trade["id"])
        with patch.object(time, "monotonic_ns", return_value=24_000_000), patch("builtins.print") as out:
            env["poll"](owner)
            env["poll"](owner)
            self.assertEqual(len(checked), 2)
            self.assertEqual(out.call_count, 1)
            data = json.loads(out.call_args.args[0])
            self.assertEqual((data["commit_return_to_check_ms"], data["origin_to_check_ms"]), (23, 2000))
        self.assertEqual(trade["state"], "PENDING")
        self.assertNotIn("commit_return_to_check_ms", trade)

    def test_first(self):
        ready = Event()
        trade = dict(id="PRIVATE", symbol="SPY", origin=NOW.isoformat(),
                     first_fill_check=(NOW + timedelta(seconds=13)).isoformat())
        before = deepcopy(trade)
        with patch.object(timing, "monotonic_ns", return_value=1_000_000), patch("builtins.print") as out:
            timing.committed(ready, trade["id"])
            self.assertTrue(ready.is_set())
            timing.report_first(trade, "original", 23_000_000)
            timing.report_first(trade, "early", 24_000_000)
            self.assertEqual(out.call_count, 2)
            a, b = [json.loads(c.args[0]) for c in out.call_args_list]
            self.assertEqual((a["commit_return_to_check_ms"], a["origin_to_check_ms"]), (22, 13000))
            self.assertIsNone(b["commit_return_to_check_ms"])
            self.assertNotIn("PRIVATE", str(out.call_args_list))
        self.assertEqual(before, trade)
        for i in range(300):
            timing.committed(ready, str(i))
        self.assertEqual(len(timing._committed), 256)


if __name__ == "__main__":
    unittest.main()
