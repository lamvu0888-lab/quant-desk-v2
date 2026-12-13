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
from workspace_data import futures_delta, price_minutes, spy_delta, workspace_payload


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
    assert p["ordersEnabled"] and any(row["bubblePrice"] is not None for row in p["prints"])
    assert all(row["bubblePrice"] == row["spot"] and row["bubbleBasis"] == "Underlying at print"
               for row in p["prints"] if row["bubblePrice"] is not None)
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
    assert not price_minutes(ctx, read) and p["priceFigure"] is None and p["gammaFigure"] is None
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


def test_nearest_model_independent_of_scope_must_match_session_expiry_and_ticker():
    ctx, read, decision, tape, feed = frozen()
    model = {**read["gamma_feed"].obj, "expiry": "2026-11-30", "levels": {"flip": 7102},
             "rows": [dict(strike=7105, net=100), dict(strike=7090, net=-50)]}
    nearest = Feed(Snapshot(model, {}, ctx.now))

    def project():
        return workspace_payload(ctx, read, decision, tape, feed, nearest=(3, "2026-11-30", nearest))

    payload = project()
    assert payload["gamma"][0]["net"] == 0
    assert payload["nearestGamma"] == dict(dte=3, expiry="2026-11-30", time="09:35:00", flip=7102,
                                           rows=[dict(strike=7090, net=-50), dict(strike=7105, net=100)])
    exposure, = payload["gammaFigure"]["data"]
    assert exposure["x"] == [7090, 7105] and exposure["y"] == [-50, 100]
    assert {line["x0"] for line in payload["gammaFigure"]["layout"]["shapes"]} == {7100, 7102}
    for fault in (dict(expiry="2026-11-27"), dict(symbol="SPY"), dict(synthetic=True),
                  dict(time=(ctx.now + MINUTE).isoformat())):
        nearest = Feed(Snapshot({**model, **fault}, {}, ctx.now))
        rejected = project()
        assert rejected["nearestGamma"]["rows"] == [] and rejected["gammaFigure"] is None
        assert rejected["gamma"]


def test_share_cvd_uses_only_valid_completed_minutes_and_keeps_gaps():
    ctx = Desk("SPY", DEMO_AT, DemoStore("SPY"), True, False, 0, False)
    read = read_workspace(ctx)
    opened, _ = rth_bounds(ctx.session)
    read["candles"] = [dict(time_utc=opened + i * MINUTE, open=600, close=601, high=602, low=599, volume=10)
                       for i in [0, 1, 2, 3, 3, 4, 166]]
    read["candles"][1]["delayed"] = True
    payload = workspace_payload(ctx, read, {}, [], Feed())
    delta = payload["delta"]
    assert delta["symbol"] == "SPY" and delta["unit"] == "shares"
    assert delta["points"] == [dict(time="09:31", value=10), dict(time="09:33", value=20),
                               dict(time="09:35", value=30)]
    read["bars_usable"] = False
    assert not workspace_payload(ctx, read, {}, [], Feed())["delta"]["points"]


def test_index_comparison_keeps_its_own_symbol_and_rejects_wrong_feed():
    ctx, read, decision, tape, feed = frozen()
    assert not workspace_payload(ctx, read, decision, tape, feed)["delta"]["points"]
    bars = [dict(read["candles"][0], volume=75, close=7101)]
    assert not spy_delta(ctx, bars, read["bars"], "Schwab")["points"]
    proxy = Feed(Snapshot({"candles": bars}, dict(symbol="SPY", source="Schwab"), ctx.now))
    delta = spy_delta(ctx, bars, proxy, "Schwab")
    assert delta["symbol"] == "SPY" and delta["points"] == [dict(time="09:31", value=75)]


def test_index_delta_requires_its_own_completed_sample_or_footprint():
    ctx, *_ = frozen()
    points = [dict(time=ctx.now - 3 * MINUTE, cvd=120, volume=500),
              dict(time=ctx.now - 2 * MINUTE, cvd=None, volume=300),
              dict(time=ctx.now - MINUTE, cvd=0, volume=100),
              dict(time=ctx.now, cvd=30, volume=200),
              dict(time=ctx.now + MINUTE, cvd=1000, volume=5000)]
    exact = dict(contract="MESZ26", points=points, footprint_received_at=ctx.now - MINUTE)
    meta = dict(symbol="MESZ26", delay_minutes=0)

    def render(data, metadata):
        feed = Feed(Snapshot(data, metadata, ctx.now))
        return futures_delta(ctx, "MES", feed=feed, source="Webull")

    assert render(exact, meta)["points"] == [dict(time="09:32", value=120), dict(time="09:34", value=0)]
    assert not render({**exact, "footprint_received_at": None}, meta)["points"]
    assert not render(exact, {**meta, "symbol": "ESZ26"})["points"]
    assert not render(exact, {**meta, "delay_minutes": 15})["points"]
    assert not render(exact, {**meta, "sandbox": True})["points"]
    sampled = futures_delta(ctx, "ES", leg={"contract": "/ESZ26", "history": points}, source="Schwab")
    assert sampled["symbol"] == "ES" and sampled["unit"] == "sampled contracts"
    assert sampled["points"][-1] == dict(time="09:35", value=30)
    ctx.paused = True
    assert not render(exact, meta)["points"]


def test_bubble_basis_uses_only_recorded_spot_or_adjacent_prior_close():
    ctx, read, decision, tape, feed = frozen()
    first, _ = rth_bounds(ctx.session)
    read["candles"][0]["close"] = 7099
    read["candles"][1]["close"] = 7101
    read["candles"][2]["forming"] = True
    common = dict(tape[0], stamp=first + 1.5 * MINUTE)
    tape[:] = [
        dict(common, stamp=first),  # No prior close.
        dict(common, spot=7100.25, premium_usd=600000, bid="3.05", ask="3.15"),
        dict(common, spot=None, bid=5, ask=4),  # Same stamp, prior known close.
        dict(common, stamp=first + 2 * MINUTE, spot=7099),  # This minute was rejected.
        dict(common, stamp=first + 3 * MINUTE),  # Previous minute was rejected.
        dict(common, stamp=ctx.now, spot=7100),  # This minute is still in progress.
    ]
    p = workspace_payload(ctx, read, decision, tape, feed)
    assert [(row["spot"], row["bubblePrice"], row["bubbleBasis"]) for row in p["prints"]] == [
        (None, None, None),
        (7100.25, 7100.25, "Underlying at print"),
        (None, 7099, "Prior completed minute close"),
        (7099, None, None),
        (None, None, None),
        (7100, None, None),
    ]
    regular, crossed = p["prints"][1:3]
    assert (regular["bid"], regular["ask"]) == (3.05, 3.15)
    assert crossed["bid"] is crossed["ask"] is None
    assert p["priceFigure"] is None and all(r["printX"] is None for r in p["prints"])
    one = workspace_payload(ctx, read, decision, tape, feed, interval="1m")
    assert [i for i, r in enumerate(one["prints"]) if r["printX"] is not None] == [1, 2]
    trace, = [t for t in one["priceFigure"]["data"] if t.get("meta") == "large-orders"]
    assert trace["x"][0] == trace["x"][1] and trace["y"] == [7100.25, 7099]
    assert [(row[11], row[7]) for row in trace["customdata"]] == [
        (1, "Underlying at print"), (2, "Prior completed minute close")]


def test_price_figure_preserves_the_full_verified_tape_before_display_filters():
    ctx, read, decision, tape, feed = frozen()
    opened, _ = rth_bounds(ctx.session)
    tape[:] = [dict(tape[0], stamp=opened + MINUTE * (i / 60), spot=7100, premium_usd=300000+i,
                    side_label="Bought" if i % 2 else "Sold") for i in range(251)]
    payload = workspace_payload(ctx, read, decision, tape, feed, interval="5m", order_labels=True)
    table, fig = payload["prints"], payload["priceFigure"]
    x0 = fig["layout"]["meta"]["bars"][0]
    assert payload["orderLabels"] and len(table) == 250
    assert table[0]["time"] == "09:30:01"
    seen = []
    for trace in fig["data"]:
        if trace.get("meta") != "large-orders":
            continue
        for x, detail in zip(trace["x"], trace["customdata"]):
            index = detail[11]
            seen.append(index)
            assert x == table[index]["printX"] == pytest.approx(x0 + .8 * (index+1)/300 - .4, abs=1e-8)
            assert detail[2] == table[index]["premium"]
    assert sorted(seen) == list(range(250))


def test_disabled_tape_and_missing_candles_never_emit_bubbles():
    ctx, read, decision, tape, feed = frozen()
    tape[0].update(spot=7100, bid=float("nan"), ask=-1, side_checked=False)
    read["bars_usable"] = False
    p = workspace_payload(ctx, read, decision, tape, feed)
    row, = p["prints"]
    assert row["spot"] == 7100 and row["side"] == "Unknown"
    assert row["bubblePrice"] is row["bubbleBasis"] is row["bid"] is row["ask"] is None
    off = workspace_payload(ctx, read, decision, tape, feed, orders_enabled=False)
    assert not off["ordersEnabled"] and off["prints"] == []
    assert off["health"]["prints"]["state"] == "Disabled"
