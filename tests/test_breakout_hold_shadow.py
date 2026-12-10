import json
from datetime import timedelta
from types import SimpleNamespace

import paper_engine as engine
from tests.test_standalone_fill_replay import replay
from terminal_data import time_or_none


def test_breakout_durations_share_actual_entry_and_require_sized_exit(tmp_path, monkeypatch):
    positions, _, journal = replay(tmp_path, monkeypatch, "SPY", engine.BASELINE)
    parent, = positions
    with journal.connection() as db:
        arms = [json.loads(row[0]) for row in db.execute("SELECT body FROM qd_hold_trial ORDER BY minutes")]
        engine.start_hold_trials(engine.PaperLedger(journal), db, parent)
        assert db.execute("SELECT count(*) FROM qd_hold_trial").fetchone()[0] == 3
    assert [a["hold_minutes"] for a in arms] == [15, 20, 30]
    assert arms[0]["deadline"] == parent["deadline"]
    monkeypatch.setattr(engine, "read_price", lambda ctx: {"bars_usable": False})
    for arm in arms:
        assert (arm["entry_ask"], arm["qty"], arm["contract"], arm["plan"]) == (
            parent["entry_ask"], parent["qty"], parent["contract"], parent["plan"])
        deadline = time_or_none(arm["deadline"])
        assert deadline == time_or_none(parent["deadline"]) + timedelta(minutes=arm["hold_minutes"]-15)
        # Keep spot between the original stop and TP1 and replay a sized bid every minute.
        now = time_or_none(parent["opened"])
        while now < deadline:
            ctx = SimpleNamespace(ticker="SPY", now=now, chart_quote={"price": arm["spot"], "at": now})
            quote = dict(at=now, received_at=now, ask=arm["entry_ask"], bid=arm["mark_bid"],
                         bid_size=2, ask_size=2)
            engine.update_hold_trial(arm, ctx, quote, False)
            now += timedelta(minutes=1)
        ctx = SimpleNamespace(ticker="SPY", now=deadline, chart_quote={"price": arm["spot"], "at": deadline})
        quote.update(at=deadline, received_at=deadline, bid_size=None)
        engine.update_hold_trial(arm, ctx, quote, False)
        assert arm["state"] == "OPEN" and arm["exit_reason"] == "TIME LIMIT"
        quote.update(bid_size=2)
        engine.update_hold_trial(arm, ctx, quote, False)
        assert arm["state"] == "CLOSED" and not arm["coverage_gap"]
        assert arm["fills"][-1]["bid_size"] == 2
        assert engine.realized(arm) == engine.option_pnl(parent, quote["bid"], parent["qty"])
    assert parent["state"] == "OPEN" and not parent["fills"]


def test_bounce_excluded_and_missing_exit_censored(tmp_path, monkeypatch):
    positions, _, journal = replay(tmp_path, monkeypatch, "SPY", engine.KLI)
    with journal.connection() as db:
        assert db.execute("SELECT count(*) FROM qd_hold_trial").fetchone()[0] == 0
    trade, = positions
    trial = dict(trade, last_covered=trade["opened"], coverage_gap=False)
    now = time_or_none(trial["deadline"]) + timedelta(minutes=2)
    engine.update_hold_trial(trial, SimpleNamespace(now=now), None, False)
    assert trial["state"] == "UNRESOLVED" and trial["coverage_gap"] and not trial["fills"]
