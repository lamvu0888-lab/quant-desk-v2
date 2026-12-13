"""Frozen, offline Market Overview browser payloads."""
import json
from copy import deepcopy
from dataclasses import replace

import pytest

from desk_analytics import MINUTE
from market_session import rth_bounds
from terminal_demo import DEMO_AT, DemoStore
from terminal_views import Desk, read_workspace
from tradytics_feed import Feed, FeedError, Snapshot
from workspace_data import workspace_payload


@pytest.mark.parametrize("ticker", ["SPX", "SPY", "QQQ"])
def test_preview_reuses_read_and_preserves_its_inputs(ticker, monkeypatch):
    ctx = Desk(ticker, DEMO_AT, DemoStore(ticker), True, False, 0, False)
    read = read_workspace(ctx)
    ctx.quote()  # Already loaded by the dashboard.
    tape, feed = ctx.tape(min_premium=250_000)
    monkeypatch.setattr(ctx.store, "get", lambda *a, **k: pytest.fail("unexpected provider read"))
    decision = {"status": "WAIT", "score": 0, "blocks": ["No setup"], "missing": ["No signal"]}
    initial = deepcopy((read, decision, tape))
    p = workspace_payload(ctx, read, decision, tape, feed, premium=250_000, order_type="Calls & puts")
    assert (read, decision, tape) == initial
    assert json.loads(json.dumps(p, allow_nan=False)) == p
    assert p["ticker"] == ticker and p["mode"] == "Preview"
    assert p["decision"]["reason"] == "No setup" and p["decision"]["score"] == 0
    assert p["spot"] == ctx.store.spot and p["quoteAge"] == 20 and p["changePct"] == .64
    assert p["ivRank"] == .24 and p["iv30"] == .164
    assert len(p["candles"]) == 166 and len(p["flow"]) == 33 and len(p["gamma"]) == 49
    assert p["candles"][0]["time"] == "09:30" and p["candles"][-1]["time"] == "12:15"
    assert p["flow"][0]["time"] == "09:35" and p["flow"][-1]["time"] == "12:15"
    assert (p["candles"][-1]["volume"] is None) == (ticker == "SPX")
    assert p["callWall"] > p["flip"] > p["putWall"]
    assert p["prints"] and all(row["expiry"] == p["session"] for row in p["prints"])
    assert all(row["state"] == "Preview" for row in p["health"].values())


def frozen(at=None):
    opened, closed = rth_bounds("2026-11-27")  # Short session
    now = at or opened + 5 * MINUTE
    ctx = Desk("SPX", now, None, False, False, 0, True, "Schwab")
    meta = dict(source="Schwab", symbol="SPX")
    ctx.schwab_quote = Feed(Snapshot(dict(price=7100, realtime=True, symbol="SPX",
                                          price_at=now.isoformat(), previous_close=7050), meta, now))
    bars = [dict(time_utc=(min(now, closed) - i * MINUTE).isoformat(),
                 open=7100, high=7101, low=7099, close=7100, closed=True) for i in range(5, 0, -1)]
    model = dict(symbol="SPX", time=now.isoformat(), unit="usd_per_1pct_move", greek="gamma",
                 date=str(ctx.session), total=0, rows=[dict(strike=7100, net=0, call=500, put=-500)])
    flow = [dict(time=opened.isoformat(), net_premium_usd=-200, put_premium_usd=200, call_premium_usd=0)]
    tape = [dict(symbol="SPX", stamp=opened + MINUTE, type="call", expiry=str(ctx.session), strike=7100,
                 premium_usd=300000, side_label="Bought", side_checked=True, contract="SPXW261127C07100000")]
    read = dict(candles=bars, bars=Feed(Snapshot({"candles": bars}, meta, now)), bars_usable=True,
                flow=Feed(Snapshot(flow, {"interval": "5m"}, now)),
                vol=Feed(Snapshot(dict(symbol="SPX", date=str(ctx.session), iv_rank=0), {}, now)),
                gamma_feed=Feed(Snapshot(model, {}, now)))
    return ctx, read, {}, tape, Feed(Snapshot(tape, {}, now))


def test_print_checks_and_no_fabricated_spot_or_volume():
    ctx, read, decision, tape, feed = frozen()
    tape.extend([{**tape[0], **changes} for changes in [
        {"type": "put"}, {"contract": "SPY261127C07100000"}, {"symbol": "QQQ"},
        {"premium_usd": 100}, {"stamp": ctx.now + MINUTE}, {"expiry": "2026-11-30"},
        {"stamp": ctx.now, "side_checked": False}]])
    p = workspace_payload(ctx, read, decision, tape[::-1], feed, premium=250_000, order_type="Calls")
    assert [row["side"] for row in p["prints"]] == ["Buy", "Unknown"]
    assert p["prints"][0]["spot"] is None and p["prints"][0]["price"] is None
    assert p["gex"] == 0 and p["ivRank"] == 0 and p["flow"][0]["call"] == 0
    assert p["health"]["bars"]["state"] == p["health"]["quote"]["state"] == "Live"


@pytest.mark.parametrize("fault", [{"stale": True}, {"delayed": True}, {"sandbox": True},
                                   {"synthetic": True}, {"symbol": "QQQ"}, {"delay_minutes": 15}])
def test_bad_feed_provenance_cannot_cross_panels(fault):
    ctx, read, decision, tape, feed = frozen()
    def corrupt(old):
        return Feed(replace(old.snapshot, meta={**old.snapshot.meta, **fault}))
    ctx.schwab_quote = corrupt(ctx.schwab_quote)
    for source in ("gamma_feed", "bars", "flow", "vol"):
        read[source] = corrupt(read[source])
    p = workspace_payload(ctx, read, decision, tape, corrupt(feed))
    assert all(not p[k] for k in ("candles", "gamma", "flow", "prints"))
    assert p["spot"] is p["ivRank"] is p["gex"] is None
    assert all(v["state"] != "Live" for v in p["health"].values())


def test_decision_cutoff_and_empty_tape():
    ctx, read, decision, tape, feed = frozen()
    read["candles"].extend([dict(read["candles"][0], time_utc=ctx.now.isoformat()),
                            dict(read["candles"][1], symbol="SPY"), read["candles"][2]])
    read["flow"].snapshot.data.append(dict(time=ctx.now.isoformat(), net_premium_usd=100))
    read["gamma_feed"] = Feed(replace(read["gamma_feed"].snapshot, received_at=ctx.now + MINUTE))
    ctx.schwab_quote = Feed(replace(ctx.schwab_quote.snapshot, received_at=ctx.now + MINUTE))
    p = workspace_payload(ctx, read, decision, [], Feed())
    assert not p["gamma"] and not p["prints"] and p["spot"] is None
    assert len(p["flow"]) == 1 and len(p["candles"]) == 4
    assert p["health"]["bars"]["time"] == "09:35:00" and "1 missing" in p["health"]["bars"]["detail"]


def test_after_early_close_preserves_regular_session_and_never_promotes_a_cached_quote():
    _, closed = rth_bounds("2026-11-27")
    ctx, read, decision, tape, feed = frozen(closed + 20 * MINUTE)
    ctx.schwab_quote.snapshot.data["price"] = 7250
    p = workspace_payload(ctx, read, decision, tape, feed)
    assert p["status"] == "CLOSED" and p["closed"] == "13:00"
    assert p["spot"] == 7100 and p["quoteTime"] == "13:00:00" and p["quoteAge"] == 1200
    assert p["priceBasis"] == "Last bar close" and p["health"]["quote"]["state"] == "Historical"


def test_errors_dont_serialize_provider_messages_or_disable_unaffected_panels():
    ctx, read, decision, tape, feed = frozen()
    read["flow"] = replace(read["flow"], error=FeedError("COOLDOWN", "internal diagnostics"))
    p = workspace_payload(ctx, read, decision, tape, feed)
    assert "internal diagnostics" not in json.dumps(p)
    assert not p["flow"] and p["candles"] and p["gamma"] and p["prints"]
    ctx.paused = True
    p = workspace_payload(ctx, read, decision, tape, feed)
    assert p["mode"] == "Paused" and all(v["state"] == "Paused" for v in p["health"].values())


def test_rare_large_print_is_distinct_from_delayed_tape():
    ctx, read, decision, tape, feed = frozen()
    result = workspace_payload(ctx, read, decision, tape, feed)
    status = result["health"]["prints"]
    assert status["time"] == "09:31:00" and status["state"] == "Live"
    assert "received 09:35:00" in status["detail"]
    cached = Feed(replace(feed.snapshot, received_at=ctx.now - 3 * MINUTE))
    result = workspace_payload(ctx, read, decision, tape, cached)
    assert result["health"]["prints"]["state"] == "Delayed"
    assert result["prints"][0]["time"] == "09:31:00"
