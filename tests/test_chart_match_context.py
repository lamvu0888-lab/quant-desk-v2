from datetime import timedelta
from unittest.mock import Mock

import pytest

from chart_match_context import live, saved
from market_session import ET
from market_warnings import record
from research_journal import Journal
from schwab_futures import SOURCE
from terminal_data import time_or_none
from tests.test_gamma_guide import ladder
from tests.test_openai_postgres import worker_journals
from tests.test_standalone_fill_replay import BASELINE, replay
from tests.test_warning_context import DAY, M, inputs

DAY_ID = str(DAY)
DELAY = timedelta(seconds=3)


@pytest.mark.parametrize("symbol", ["SPY", "QQQ"])
def test_live_signed_factors_only_use_supplied_data(symbol):
    ctx, read, plan = inputs(symbol=symbol)
    for row in read["candles"]:
        row["vwap"] = row["close"]
    assert live(ctx, read, plan) == dict(cvd=1, profile=1, gamma=1, vwap=1, flow=-.7)
    read["candles"][0]["vwap"] = 105
    # The screen can provide just the validated 5m feed without building a decision.
    assert live(ctx, read, {}) == dict(cvd=1, profile=1, gamma=1, flow=-.6)
    read["gamma_feed"] = ladder(ctx, 103, age=421)
    read["flow"].snapshot.meta["symbol"] = "SPX"
    plan["movement_v3"]["at"] -= M
    assert live(ctx, read, plan) == dict(cvd=1, profile=1)
    assert not ctx.webull_store.mock_calls


@pytest.mark.parametrize("fault", ["preview", "paused", "future", "demo", "stale"])
def test_rejects_unavailable_cash(fault):
    ctx, read, plan = inputs()
    if fault in ("paused", "preview"):
        setattr(ctx, fault, True)
    elif fault == "future":
        ctx.now -= DELAY
    elif fault == "demo":
        plan["demo"] = True
    elif fault == "stale":
        ctx.now += M
    assert live(ctx, read, plan) == {}


def test_spx_no_index_volume_or_vwap():
    ctx, read, _ = inputs(symbol="SPX")
    ctx.journal = None
    for row in read["candles"]:
        row["vwap"] = row["close"]
    assert live(ctx, read, {}) == dict(gamma=1, flow=-.6)
    proxy = dict(source=SOURCE, shadow=True, at=ctx.now, primary="ES",
                 legs={"ES": dict(contract="ESZ26", time=ctx.now, imbalance=-.4)})
    assert live(ctx, read, {"futures_cvd":proxy}) == dict(gamma=1, flow=-.6, cvd=-.4)
    proxy["at"] -= M
    assert "cvd" not in live(ctx, read, {"futures_cvd":proxy})
    assert not ctx.webull_store.mock_calls


def event(symbol="SPY"):
    ctx, read, plan = inputs(symbol=symbol)
    ctx.scope += " · " + DAY_ID
    for row in read["candles"]:
        row["vwap"] = row["close"]
    now = ctx.now.isoformat()
    warning = record(ctx, read, plan, None, lambda: ctx.now+DELAY)
    data = dict(phase="evaluated", source=ctx.price_provider, market_warning=warning,
                gamma_review=dict(scope=ctx.scope, regime="Positive", at=ctx.now.astimezone(ET).strftime("%H:%M:%S")),
                dealer=dict(state="Verified", model_at=now, received_at=now))
    return ctx, read, data


def exercise(journal):
    ctx, _, data = event()
    seen = ctx.now+DELAY
    data["profile_shadow"] = dict(symbol=ctx.ticker, source=ctx.price_provider, at=ctx.now.isoformat(),
                                  decided_at=seen.isoformat(), through=ctx.now.isoformat(),
                                  instrument="SPY", available=True, developing=dict(
                                      through=(ctx.now-2*M).isoformat(), poc=100, val=99, vah=101, volume=100))
    journal.insert("first", "SPY", "paper_scan_event", DAY_ID, ctx.now, data)
    assert not saved(journal, "SPY", (DAY_ID,), seen-timedelta(microseconds=1))
    assert not saved(journal, "QQQ", (DAY_ID,), seen)
    assert not saved(journal, "SPY", ("2026-11-27",), seen)
    # A later observation cannot alter a minute that was already measured.
    data["market_warning"]["points"]["pressure"] = -6
    journal.insert("second", "SPY", "paper_scan_event", DAY_ID, ctx.now+DELAY, data)
    base = dict(cvd=1, profile=1, vwap=1)
    for scope in ("1 DTE · 2026-12-15", "All DTE", "Waiting for listed expiry"):
        assert saved(journal, "SPY", (DAY_ID,), seen, scope=scope) == {DAY_ID:{45:base}}
    result = saved(journal, "SPY", (DAY_ID,), seen, scope="0 DTE · 2026-12-14")
    assert result == {DAY_ID:{45:dict(base, gamma=1, flow=-.7)}}
    # Before warning snapshots, V3 recorded the same 1m premium pressure and total GEX.
    stamp = ctx.now.isoformat()
    signal = dict(symbol="QQQ", source="Webull", session=DAY_ID, at=stamp, processed=seen.isoformat(),
                  preview=False, version="3.0-shadow.3", price=100,
                  freshness=dict(price=stamp, netflow=stamp, gamma=stamp),
                  quality=dict(price="observed completed 1m", netflow="observed", gamma="modeled"),
                  features=dict(net_pressure=.25, gex=-1e9, footprint_pressure=.6))
    payload = dict(ohlcv=dict(open=100, high=101, low=99, close=100), signal=signal, received=stamp,
                   context=dict(gex=-1e9), scope=ctx.scope)
    for fault in ("simulated", "wrong-expiry", "late", "wrong-symbol", "mismatch", "valid"):
        bad = dict(payload, signal=dict(signal))
        if fault == "simulated":
            bad["signal"]["preview"] = True
        elif fault == "wrong-expiry":
            bad["scope"] = "0 DTE · 2026-11-27"
        elif fault == "late":
            bad["received"] = (ctx.now+M).isoformat()
        elif fault == "wrong-symbol":
            bad["signal"]["symbol"] = "SPY"
        elif fault == "mismatch":
            bad.update(context=dict(gex=2e9))
            bad["signal"]["freshness"] = dict(price=stamp, netflow=None, gamma=stamp)
        journal.insert(fault, "QQQ", "v3_scan", DAY_ID, seen, bad)
        expected = {DAY_ID:{45:dict(flow=.25, gamma=-1)}} if fault == "valid" else {}
        assert saved(journal, "QQQ", (DAY_ID,), seen, scope="0 DTE") == expected
    assert not saved(journal, "QQQ", (DAY_ID,), seen, scope="All DTE")
    assert not saved(journal, "QQQ", (DAY_ID,), ctx.now, scope="0 DTE")
    # Poison adjacent minutes to verify filtering precedes JSON parsing. The
    # second date exercises independent indexed ranges across an early close.
    days = (DAY_ID, "2026-11-27")
    for symbol, kind, values in (("SPY", "paper_scan_event", result), ("QQQ", "v3_scan", expected)):
        assert not saved(journal, symbol, days, seen, "0 DTE", window=(20, 45))
        assert not saved(journal, symbol, days, seen+2*M, "0 DTE", window=(46, 50))
        assert not saved(journal, symbol, days, seen, "0 DTE", window=(45, 45))
        with journal.connection() as db:
            for i in (-1, 1):
                at = (ctx.now+i*M).isoformat(timespec="microseconds")
                db.execute(journal.sql("""INSERT INTO qd25_observation(id,symbol,kind,scope,origin,payload)
                                         VALUES(?,?,?,?,?,?)"""), (symbol+str(i), symbol, kind, DAY_ID, at, "{"))
        assert saved(journal, symbol, days, seen+2*M, "0 DTE", window=(45, 46)) == values


def test_saved_scans(tmp_path):
    exercise(Journal(tmp_path/"matches.sqlite", dsn=""))


def test_postgres_saved_scans(worker_journals):
    exercise(worker_journals[0])


@pytest.mark.parametrize("fault", ["symbol", "source", "late", "preview", "missing", "phase"])
def test_rejects_invalid_scan(tmp_path, fault):
    ctx, _, data = event()
    w = data["market_warning"]
    if fault == "symbol":
        w["symbol"] = "QQQ"
    elif fault == "source":
        w["source"] = "Webull"
    elif fault == "late":
        w["observed"] = (ctx.now+M).isoformat()
    elif fault == "preview":
        data["preview"] = True
    elif fault == "missing":
        w["through"] = None
    elif fault == "phase":
        data["phase"] = "failed"
    j = Journal(tmp_path/"matches.sqlite", dsn="")
    j.insert("bad", "SPY", "paper_scan_event", DAY_ID, ctx.now, data)
    assert not saved(j, "SPY", (DAY_ID,), ctx.now+2*M)


def test_drops_invalid_factors_and_keeps_real_zero(tmp_path):
    ctx, _, data = event()
    data["market_warning"].update(points=dict(flow=0, pressure=8), match=dict(vwap=True, profile=0))
    data["dealer"]["received_at"] = (ctx.now+M).isoformat()
    journal = Journal(tmp_path/"matches.sqlite", dsn="")
    journal.insert("bad", "SPY", "paper_scan_event", DAY_ID, ctx.now, data)
    assert saved(journal, "SPY", (DAY_ID,), ctx.now+M) == {DAY_ID:{45:dict(flow=0, profile=0)}}


def test_spx_health_requires_same_minute_and_is_optional(tmp_path):
    ctx, read, data = event("SPX")
    ctx.journal = Journal(tmp_path/"matches.sqlite", dsn="")
    data["market_warning"].update(points=dict(pressure=3), match=dict(profile=-1, vwap=1))
    ctx.journal.insert("paper_scan_health:SPX", "SPX", "paper_scan_health", "latest", ctx.now, data)
    assert live(ctx, read, {}) == dict(gamma=1, flow=-.6)
    ctx.now += DELAY
    assert live(ctx, read, {}) == dict(gamma=1, flow=-.6, cvd=.5, profile=-1)
    later, fresh, _ = inputs(46, "SPX")
    later.journal = ctx.journal
    assert "cvd" not in live(later, fresh, {})
    ctx.journal = Mock()
    ctx.journal.connection.side_effect = RuntimeError("disconnected")
    assert live(ctx, read, {}) == dict(gamma=1, flow=-.6)


def test_real_worker_preserves_paper_entry_and_freezes_context(tmp_path, monkeypatch):
    trades, _, journal = replay(tmp_path, monkeypatch, "SPY", BASELINE, gamma_factory=ladder)
    assert len(trades) == 1 and trades[0]["state"] == "OPEN"
    scan, = journal.records("SPY", "paper_scan_event")
    w = scan["payload"]["market_warning"]
    day = scan["scope"]
    assert w["match"] == dict(vwap=1, profile=1)
    result = saved(journal, "SPY", (day,), time_or_none(w["observed"]), scope="0 DTE")
    assert result[day][120] == pytest.approx(dict(profile=1, vwap=1, gamma=1, flow=1, cvd=.095))


def test_match_failure_cannot_suppress_original_warning(monkeypatch):
    monkeypatch.setattr("chart_match_context.extras", Mock(side_effect=RuntimeError()))
    _, _, data = event()
    assert not data["market_warning"]["match"]
    assert data["market_warning"]["points"]["flow"] == -3.5
