import json
from datetime import timedelta
from unittest.mock import Mock

import pytest

from tests.test_profile_context import DAY, OPEN, M, candles, feed, workspace
from tests.test_gamma_guide import ladder
from warning_context import evidence


def inputs(minutes=45, symbol="SPY"):
    ctx, read = workspace(symbol)
    at = OPEN+minutes*M
    ctx.now, ctx.expiry, ctx.scope, ctx.expiry_waiting = at, str(DAY), "0 DTE", False
    ctx.webull_store = ctx.journal = Mock()
    rows = candles(symbol, minutes)
    for row in rows:
        row.update(close=100.1)
    for row in rows[-2:]:
        row.update(close=103, open=102, high=104, low=101)
    options = [dict(time=at-i*5*M, call_premium_usd=2, put_premium_usd=8, net_premium_usd=-6)
               for i in (3,2,1)]
    vol = dict(date=str(DAY), time=at, term=[dict(expiry=str(DAY), atm_iv=.23)])
    read.update(candles=rows, bars=feed([],symbol,at), minute_close=at, bars_ready=True, price_stamp=at,
                flow_state="Aligned", flow=feed(options,symbol,at,interval="5m"), vol=feed(vol,symbol,at),
                gamma_feed=ladder(ctx,103))
    sig = dict(symbol=symbol, source=ctx.price_provider, preview=False, at=at,
               features={"net_pressure":-.8, "net_change":-20})
    diag = dict(symbol=symbol, status="fresh", available=3, received_at=at, latest_close=at)
    decision = dict(symbol=symbol, session=str(DAY), expiry=ctx.expiry, source=ctx.price_provider,
                    movement_v3=sig, flow_diagnostics={"1m":diag})
    return ctx, read, decision


def by_name(*args):
    out = evidence(*args)
    json.dumps(out,allow_nan=False)
    return {r["name"]:r["value"] for r in out}


def test_synced_inputs_no_provider_calls():
    ctx, read, plan = inputs()
    results = by_name(ctx,read,plan)
    assert results["Tradytics 1m"] == -.8 and results["Tradytics 5m"] == -.6
    assert results["Implied volatility"] == results["Gamma ladder"] == 0
    assert results["CVD"] == results["Two closes outside value"] == 1
    assert not ctx.webull_store.mock_calls


@pytest.mark.parametrize("fault",["preview","late","closed","paused","future","wrong_symbol"])
def test_rejects_unusable_cash(fault):
    ctx, read, plan = inputs()
    if fault == "preview":
        plan["demo"] = True
    elif fault == "closed":
        ctx.now += timedelta(hours=8)
    elif fault == "paused":
        ctx.paused = True
    elif fault == "late":
        ctx.now += M
    else:
        read["bars"] = feed([], "QQQ" if fault=="wrong_symbol" else "SPY", ctx.now+(M if fault=="future" else 0*M))
    assert not any(r["value"] is not None for r in evidence(ctx,read,plan))


def test_missing_or_foreign_signals_are_not_counted():
    ctx, read, plan = inputs()
    read["flow"].snapshot.meta.update(symbol="QQQ")
    read["gamma_feed"] = ladder(ctx,103,age=421)
    plan["movement_v3"]["at"] -= M
    read["vol"].obj["time"] -= 8*M
    results = by_name(ctx,read,plan)
    assert all(results[key] is None for key in ("Tradytics 1m","Tradytics 5m","Gamma ladder","Implied volatility"))
    assert results["CVD"] == 1


@pytest.mark.parametrize("minutes",[25,30])
def test_opening_bins_excluded(minutes):
    context = by_name(*inputs(minutes))
    assert context["Tradytics 1m"] is context["Tradytics 5m"] is None
    assert context["CVD"] == 1
    if minutes == 25:
        assert context["Implied volatility"] is context["Gamma ladder"] is None


def test_spx_cannot_use_cash_volume_and_can_reuse_shadow(monkeypatch):
    from schwab_futures import SOURCE
    ctx, read, plan = inputs(symbol="SPX")
    assert by_name(ctx, read, plan)["CVD"] is None
    plan["futures_cvd"] = dict(source=SOURCE, shadow=True, at=ctx.now, primary="ES",
                               legs={"ES":dict(contract="ESZ26", time=ctx.now, imbalance=-.4)})
    obs = dict(symbol="SPX",source=ctx.price_provider,at=ctx.now,through=ctx.now, regime="Range", trend="Up",
               structure_3m="Up",instrument="ESZ26",developing=dict(val=101,vah=102,poc=101.5))
    monkeypatch.setattr("warning_context.build",lambda *args, **kwargs: pytest.fail("unexpected second profile"))
    rows = by_name(ctx,read,plan,obs)
    assert rows["CVD"] == -.4 and rows["Market structure"] == rows["Two closes outside value"] == 1


def test_webull_available_even_before_tradytics_window():
    ctx, read, plan = inputs(25)
    plan.update(iv_source="Webull ATM estimate", iv_at=ctx.now, atm_iv=.2)
    assert by_name(ctx, read, plan)["Implied volatility"] == 0
    plan.update(iv_at=ctx.now-2*M)
    assert by_name(ctx, read, plan)["Implied volatility"] is None


def test_spx_supplied_futures_only():
    ctx, read, plan = inputs(symbol="SPX")
    points = [{**r, "time":r["time_utc"]+M} for r in candles("MESZ26",45,bump=15)]
    read["paper_futures_bars"] = {"MES":feed(dict(contract="MESZ26", points=points), "MESZ26", ctx.now)}
    row = next(x for x in evidence(ctx,read,plan) if x["name"] == "Two closes outside value")
    assert "MESZ26" in row["detail"]
    assert row["value"] is not None
    assert not ctx.webull_store.mock_calls
