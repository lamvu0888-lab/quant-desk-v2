"""The shadow has no ability to create paper intents or fetch option quotes."""
from datetime import timedelta
import json

import pytest

from paper_engine import PaperLedger
from paper_evidence import EVENT, session_report
from paper_scan_health import KIND, TRACKS, save, summary
from profile_review import _stats, review
from profile_shadow import chart_study, observe
from research_journal import Journal
from terminal_data import time_or_none
from tests.test_profile_context import M, OPEN, candles, feed, workspace
from tests.test_profile_option_replay import DAY, SIGNAL, START, path


def snapshot():
    ctx, read = workspace()
    through = OPEN+12*M
    ctx.now = through+timedelta(seconds=4)
    ctx.expiry, ctx.expiry_waiting = str(ctx.session), False
    prices = [(99.4, 99.8, 99.1, 99.5)]*10 + [(99.5,101.2,99.4,101.1), (100,101.6,99.5,101.5)]
    rows = candles(n=12)
    for row, price in zip(rows, prices):
        row.update(zip(("open","high","low","close"), price))
    read.update(bars=feed([], at=through), minute_close=through, candles=rows,
                flow_state="Aligned", flow=feed([dict(time=(OPEN+5*M).isoformat(), net_premium_usd=-500)], at=through))
    gate = dict(source="Schwab", reasons=[], quote_state="READY", candle_state="READY",
                quote_received_at=ctx.now.isoformat(), quote_at=through.isoformat(),
                minute_close=through.isoformat(), bar_received_at=through.isoformat())
    plan = dict(symbol="SPY", price=101.5, quote_at=gate["quote_at"], status="WAIT",
                cvd_proxy=dict(delta=15, close=gate["minute_close"], symbol="SPY", quality="estimated"))
    return ctx, read, plan, gate


def test_passive_unflagged_breakout_and_separate_context():
    ctx, read, plan, gate = snapshot()
    observe_once = lambda: observe(ctx, read, plan, gate, clock=lambda:ctx.now)
    result = observe_once()
    signal, = result["signals"]
    assert signal["setup"] == "Breakout retest" and signal["flow"] == "opposing" and signal["cvd"] == "supportive"
    assert result["developing"]["through"] == (OPEN+10*M).isoformat()
    assert result["books"] == [] and "bins" not in result["developing"]
    assert result["cvd_quality"] == "estimated" and plan["status"] == "WAIT"
    read["flow_state"] = "Flow late"
    plan["cvd_proxy"].update(close=OPEN.isoformat())
    assert observe_once()["signals"] == [dict(signal, flow="unavailable", cvd="unavailable")]
    gate["quote_state"] = "STALE"
    assert not observe_once()["signals"]
    ctx.preview = True
    assert observe_once() is None


@pytest.mark.parametrize("corruption", [{"forming": True}, {"received_at":OPEN+20*M}, {"symbol":"QQQ"}])
def test_ineligible_terminal_bar(corruption):
    ctx, read, plan, gate = snapshot()
    read["candles"][-1].update(corruption)
    assert not observe(ctx, read, plan, gate, clock=lambda:ctx.now)["signals"]


def test_closed_marker_uses_preceding_slot_and_skips_missing_candle(monkeypatch):
    ctx, read, _, _ = snapshot()
    events = [{"kind":"BOS","at": (OPEN + i*M).isoformat(),"side":1,"price":100} for i in (5,6,11)]
    monkeypatch.setattr("profile_shadow.evaluate", lambda *args:dict(events=events,trend="Up",regime="Range",structure_3m="Up"))
    bars = [read["candles"][i] for i in (0,5)]
    data = chart_study(ctx, read, dict(bars=bars), "5m", dict(data=[dict(x=[901,902])]))
    assert [e["x"] for e in data["events"]] == [901,902]
    assert data["startX"] == 901 and "signals" not in data
    json.dumps(data, allow_nan=False)


def scans():
    rows = []
    for i, obs in enumerate(path()):
        obs.update(symbol="SPY", available=True, reason="confirmed", regime="Range", instrument="SPY",
                   signals=[dict(SIGNAL, flow="supportive", cvd="supportive")] if i < 2 else [])
        scan = dict(phase="evaluated", scan_grants=["monitor","paper"], profile_shadow=obs,
                    stages={key:dict(direction=1,status="WAIT") for key in TRACKS},
                    families={key:"setup rejected" for key in TRACKS})
        rows.append((time_or_none(obs["at"]),scan))
    return rows


def test_deduplicate_same_trigger_no_other_flags_and_ledger_isolation(tmp_path):
    journal = Journal(tmp_path/"book",dsn="")
    PaperLedger(journal).start(START)
    events = []
    for at, scan in scans():
        obs = scan.pop("profile_shadow")
        events.append(("SPY", at, dict(scan, _profile_shadow=obs)))
    # Stale or history-only permissions cannot persist shadow events.
    for change in (dict(scan_grants=["monitor","history"]), dict(phase="stale_watchlist")):
        save(journal,[("SPY", START, dict(events[0][-1], **change))])
    assert not journal.records("SPY", EVENT)
    save(journal, events + events)
    assert len(journal.records("SPY", EVENT)) == len(events)
    assert "profile_shadow" not in json.dumps(journal.records("SPY", KIND))
    with journal.connection() as db:
        report = session_report(db, journal.sql, "SPY", DAY)
        assert db.execute("SELECT count(*) FROM qd_paper_trade").fetchone()[0] == 0
    assert report["intents"] == [] and "profile_shadow" not in report["latest_scan"]
    data = report["profile_research"]
    row, = data["signals"]
    assert row["same_scan"] == "no same-side flag" and row["state"] == "priced"
    assert row["net_pnl"] == pytest.approx(80-row["fees"]-row["slippage"])
    assert row["setup_to_entry_s"] == 26 and row["hour_et"] == "09:00"
    assert [b["stage"] for b in data["books"]] == ["decision","entry","exit"]
    assert [c["priced"] for c in data["comparisons"]] == [1,0,0,0]
    assert any(group["group"] == "confirmation" for group in data["breakdown"])
    json.dumps(data, allow_nan=False)


@pytest.mark.parametrize("gap", [{}, {"symbol":"QQQ"}, {"at": START.isoformat()}])
def test_missing_history_cannot_be_skipped_or_counted_as_a_loss(gap):
    events = scans()
    events[0][1]["stages"]["kli"].update(status="GET READY", direction=1)
    events[2][1]["profile_shadow"] = gap
    data = review("SPY", DAY, events, [])
    assert data["recorded"] == 4
    row, = data["signals"]
    assert row["state"] == "unverified" and row["same_scan"] == "Key Level Intelligence"
    assert data["comparisons"][0]["net"] is None


def test_drawdown_exit_order_and_unobserved_prices():
    rows = [dict(exit_et=(START+i*M).isoformat(),net_pnl=value) for i,value in enumerate([10,-4,-2,3,None])]
    stats = _stats(rows[::-1])
    assert stats["priced"] == 4 and stats["net"] == 7 and stats["mean_net"] == 1.75
    assert stats["win_pct"] == 50 and stats["max_drawdown"] == 6
    rows[0]["exit_et"] = None
    assert _stats(rows)["max_drawdown"] is None


@pytest.mark.parametrize("case", ["unflagged", "broken", "revoked"])
def test_worker_calls_shadow_after_primary_tracks_without_reservations(tmp_path, monkeypatch, case):
    import paper_abc_scheduler as worker
    import profile_shadow
    from tests.test_paper_abc_scheduler import fresh_watch
    ctx, read, plan, gate = snapshot()
    journal = Journal(tmp_path/"worker", dsn="")
    ctx.journal = journal
    watch = fresh_watch(monitor=("SPY",), paper=("SPY",), ai=())
    order = []
    monkeypatch.setattr(worker, "monitor_dte", lambda *a: 0)
    monkeypatch.setattr(worker, "Desk", lambda *a, **kw: ctx)
    monkeypatch.setattr(worker, "_pick_pair", lambda *a: (ctx, read, [gate]))
    monkeypatch.setattr(worker, "read_workspace", lambda *a, **kw: read)
    monkeypatch.setattr(worker, "build_decision", lambda *a, **kw: (plan,))
    monkeypatch.setattr("monitor_engine.process_paper_scan", lambda *a, **kw: order.append("baseline"))
    monkeypatch.setattr("kli_worker.record_scan", lambda *a, **kw: order.append("kli"))

    def check(*args, **kwargs):
        order.append("shadow")
        if case == "broken":
            raise RuntimeError("research only")
        if case == "revoked":
            watch.snapshot = None
        return observe(*args, **kwargs)

    monkeypatch.setattr(profile_shadow, "observe", check)
    worker.scan_plans(None, None, None, None, now_fn=lambda: ctx.now, review_journal=journal, watchlist=watch)
    assert order == ["baseline", "kli", "shadow"]
    assert not journal.records("SPY","candidate")
    if case == "revoked":
        assert not journal.records("SPY", EVENT)
        return
    event, = journal.records("SPY", EVENT)
    assert not event["payload"]["refs"]
    shadow = event["payload"]["profile_shadow"]
    if case == "broken":
        assert shadow["coverage"] == "Research capture unavailable" and "signals" not in shadow
    else:
        assert shadow["signals"][0]["setup"] == "Breakout retest"

def test_live_review_discards_synthetic_inputs_and_malformed_records():
    events = scans()
    events[0][1]["profile_shadow"].update(simulated=True)
    events[1][1]["profile_shadow"].update(signals="invalid")
    report = review("SPY", DAY, events, [])
    assert report["signals"] == [] and report["recorded"] == 3
