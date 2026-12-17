from datetime import timedelta
from types import SimpleNamespace
import json

import pytest
import paper_engine as pe
from structural_risk import buffered, discretionary, pivots
from exit_performance import replay_premium_baseline
from tests.test_paper_dashboard import START


def position(side=1):
    return dict(id="test",symbol="SPY",session=str(START.date()),expiry=str(START.date()),opened=pe.stamp(START),
                next_bar=pe.stamp(START),deadline=pe.stamp(START+timedelta(minutes=15)),plan=dict(direction=side,
                entry=100.,stop=100.-side,tp1=100+2*side,tp2=100+4*side,invalidation=100-.5*side,
                hold=15,source="Webull",regime="Normal",structural_risk={"buffer":.1}),
                spot=100.,current_stop=100.-side,risk_limit=100,exit_status="HOLD",fills=[],qty=2,
                remaining=2,entry_ask=2.,mark_at=pe.stamp(START),state="OPEN")


@pytest.mark.parametrize("label,accel,k",[("Compressing",False,.10),("Normal",True,.20),
                                          ("Expanding",False,.30),("Expanding",True,.50)])
def test_atr_buffers_are_directional(label,accel,k):
    for side in (-1,1):
        obj = buffered(100,side,2,label,accel)
        assert obj["stop"] == pytest.approx(100-side*k*2)


@pytest.mark.parametrize("side",[-1,1])
def test_swing_trails_persist_and_gap_requires_an_executable_bid(monkeypatch, side):
    t=position(side)
    bars=[]
    for i,(lo,hi,cl) in enumerate([(100,101.3,101.15),(99.92,101.25,101.1),(100.2,101.6,101.42)]):
        low,high=sorted((100+side*(lo-100),100+side*(hi-100)))
        bars.append(dict(time_utc=pe.stamp(START+pe.MINUTE*i),open=100+side*.5,low=low,high=high,close=100+side*(cl-100)))
    assert not list(pivots(bars[:2],side,1))
    assert not list(pivots([*bars[:2],dict(bars[2],forming=True)],side,1))
    monkeypatch.setattr(pe,"read_price",lambda c:dict(bars_usable=True,candles=bars))
    ctx=SimpleNamespace(now=START+3*pe.MINUTE,chart_quote=None)
    pe.update_trade(t,ctx,None,False)
    assert t["exit_status"]=="TRAIL STOP" and side*(t["current_stop"]-t["plan"]["stop"])>0
    assert len(t["stop_history"])==1
    t=json.loads(json.dumps(t))
    pe.update_trade(t,ctx,None,False)
    assert len(t["stop_history"])==1
    ctx.now+=timedelta(seconds=1)
    ctx.chart_quote=dict(at=ctx.now,price=100-3*side)
    pe.update_trade(t,ctx,dict(at=START,bid=1.8,bid_size=1),False)
    assert t["exit_status"]=="STRUCTURAL STOP HIT" and not t["fills"]
    quote=dict(at=ctx.now,bid=.7,bid_size=1)
    pe.update_trade(t,ctx,quote,False)
    pe.update_trade(t,ctx,quote,False)
    assert t["remaining"]==1 and len(t["fills"])==1
    ctx.now+=timedelta(seconds=2)
    pe.update_trade(t,ctx,dict(quote,at=ctx.now),False)
    assert t["state"]=="CLOSED" and pe.realized(t)<-t["risk_limit"]


def test_stop_by_premium_not_fixed_dollars(monkeypatch):
    monkeypatch.setattr(pe,"read_price",lambda c:dict(bars_usable=False))
    ctx=SimpleNamespace(now=START+timedelta(seconds=5),chart_quote=None)
    t=position()
    pe.update_trade(t,ctx,dict(at=ctx.now,bid=1.55,bid_size=2),False)
    assert not t["fills"] and t["state"]=="OPEN"
    ctx.now+=timedelta(seconds=1)
    pe.update_trade(t,ctx,dict(at=ctx.now,bid=1.40,bid_size=2),False)
    assert t["state"]=="CLOSED" and t["exit_status"]==pe.PREMIUM_STOP


def test_pressure_windows_must_be_distinct_and_price_must_weaken():
    t=position()
    end=START+6*pe.MINUTE
    s=dict(at=pe.stamp(end),source="Webull",net_pressure=-1.,footprint_pressure=-.8,velocity=-1,vwap_distance=-1)
    assert discretionary(t,[s,s],end)=="WATCH EXIT"
    prev=dict(s,at=pe.stamp(end-3*pe.MINUTE))
    assert discretionary(t,[s,prev],end)=="EARLY EXIT"
    assert discretionary(t,[dict(s,velocity=1),prev],end)=="WATCH EXIT"
    assert discretionary(t,[s,prev],end+2*pe.MINUTE) is None


def test_research_baseline_censors_gaps_and_pays_executable_bid():
    t=position()
    at=pe.stamp(START+timedelta(seconds=30))
    tape=[dict(at=at,spot_at=at,bid=1.5,spot=100,size=2)]
    replay=replay_premium_baseline(t,tape)
    assert replay["fills"][0]["pnl"]==pytest.approx(-102.6)
    assert not t["fills"]
    assert replay_premium_baseline(t,[dict(tape[0],at=pe.stamp(START+3*pe.MINUTE))]) is None


def test_legacy_dollar_setting_ignored(monkeypatch):
    monkeypatch.setenv("QD_PAPER_TRADE_RISK","1")
    from ranked_position import new_fill_quantity
    selected = dict(quantity=1, ask=10., risk_per_contract=600.)
    assert new_fill_quantity(selected, dict(bid=9.,ask=10.,ask_size=1), None, None, pe.FEE)==1


def test_option_emergency_survives_underlying_data_outage(monkeypatch):
    from data_utils import DataError

    class NoUnderlying:
        now = START + timedelta(seconds=5)

        @property
        def chart_quote(self):
            raise DataError("underlying unavailable")

    monkeypatch.setattr(pe, "read_price", lambda c: dict(bars_usable=False))
    t = position()
    pe.update_trade(t, NoUnderlying(), dict(at=NoUnderlying.now, bid=1.30, bid_size=2), False)
    assert t["state"] == "CLOSED" and t["fills"][0]["reason"] == pe.PREMIUM_STOP


def test_one_contract_strong_trend_retains_runner():
    t = position()
    t.update(qty=1, remaining=1)
    t["plan"]["regime"] = "Expanding"
    pe.queue_exit(t, START, "TP1")
    assert t["tp1_seen"] and not t.get("exit_qty")
    assert t["current_stop"] == t["plan"]["stop"]


@pytest.mark.parametrize("dte,expected", [(0,"TIME EXIT"), (3,"HOLD")])
def test_time_stop_respects_dte_and_stalled_progress(monkeypatch, dte, expected):
    t = position()
    t["dte"] = dte
    t["plan"].update(setup="EMA pullback",contract_recommendation={"selected":{"theta":-.1,"target_premium":2.8}})
    now = START + 9*pe.MINUTE
    observation = {"at": pe.stamp(now), "source":"Webull", "net_pressure":.5, "footprint_pressure":.5}
    history = SimpleNamespace(records=lambda *a, **kw:[{"origin":pe.stamp(now),"payload":observation}])
    ctx = SimpleNamespace(now=now,chart_quote={"at":now,"price":100.},journal=history)
    monkeypatch.setattr(pe,"read_price",lambda c:dict(bars_usable=False))
    pe.price_exit(t,ctx)
    assert t["exit_status"] == expected


def test_monte_carlo_trail_only_acts_after_swing_confirmation():
    import numpy as np
    from trade_probability import path_outcomes
    plan = position()["plan"]
    paths = {k:np.array([v]) for k,v in {
        "close":[100,101.3,101.2,101.4,100.1], "low":[100.4,100.2,100.5,100.05],
        "high":[101.4,101.4,101.7,101.6]}.items()}
    result = path_outcomes(paths,plan,"Immediate")
    assert result["state"][0] == "STOP" and result["exit"][0] == 4
    assert result["exit_price"][0] == pytest.approx(100.1)


def test_high_debit_and_large_prior_loss_do_not_reduce_visible_size():
    from ranked_position import new_fill_quantity
    selected = dict(quantity=2, ask=150., risk_per_contract=600.)
    quote = dict(ask=150., bid=149.95, ask_size=2)
    assert new_fill_quantity(selected, quote, None, None, pe.FEE) == 2
    risk = pe.SessionRisk()
    risk.debit[pe.BASELINE] = 32000.65
    risk.contracts[pe.BASELINE] = 1
    risk.pnl[pe.BASELINE] = -50000.
    assert risk.buying_power(pe.EARLY) == (None, 1)
    assert risk.remaining(pe.BASELINE, {}) == (None, "")


@pytest.mark.parametrize("close,reason", [(99.7, pe.PREMIUM_STOP), (99.4, "INVALIDATED"), (98.9, "STOP")])
def test_earlier_underlying_invalidation_precedes_premium_exit(monkeypatch, close, reason):
    t = position()
    t.update(qty=1, remaining=1, risk_limit=None)
    t["plan"]["contract_recommendation"] = {"strategy_only": True}
    now = START + timedelta(minutes=1)
    bar = dict(time_utc=pe.stamp(START), open=100, high=100, low=close, close=close, closed=True)
    monkeypatch.setattr(pe, "read_price", lambda ctx: dict(bars_usable=True, candles=[bar]))
    ctx = SimpleNamespace(now=now, chart_quote=None)
    pe.update_trade(t, ctx, dict(at=now, bid=.01, bid_size=1), halted=False)
    assert t["state"] == ("CLOSED" if reason else "OPEN")
    if reason:
        assert t["fills"][0]["reason"] == reason


@pytest.mark.parametrize("side", [1,-1])
def test_exact_invalidation_while_premium_healthy(monkeypatch, side):
    t = position(side)
    now = START + timedelta(seconds=10)
    ctx = SimpleNamespace(now=now, chart_quote={"price":t["plan"]["invalidation"],"at":now})
    monkeypatch.setattr(pe, "read_price", lambda _:dict(bars_usable=False))
    pe.update_trade(t,ctx,dict(at=now,bid=1.99,bid_size=2),False)
    assert t["state"] == "CLOSED" and t["fills"][0]["reason"] == "INVALIDATED"


def test_runner_uses_original_price_despite_profit_and_old_halt(monkeypatch):
    t = position()
    now = START + timedelta(seconds=40)
    ctx = SimpleNamespace(now=now,chart_quote=None)
    monkeypatch.setattr(pe, "read_price", lambda _:dict(bars_usable=False))
    t.update(remaining=1, tp1_seen=True, entry_ask=2.4,
             fills=[dict(at=pe.stamp(START),qty=1,bid=4.,pnl=158.70)])
    for at,bid in [(START,1.0),(now,1.69)]:
        pe.update_trade(t,ctx,dict(at=at,bid=bid,bid_size=1),True)
        assert not t.get("exit_qty") and t["state"]=="OPEN"
    ctx.now += timedelta(seconds=1)
    pe.update_trade(t,ctx,dict(at=ctx.now,bid=1.68,bid_size=1),True)
    assert t["state"]=="CLOSED" and t["fills"][-1]["reason"]==pe.PREMIUM_STOP
    assert pe.realized(t)>0
