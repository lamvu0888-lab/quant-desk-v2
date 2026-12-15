from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from kli_engine import MINUTE, _bars, _confirmations, _pattern, evaluate
from tradytics_feed import Feed, Snapshot

CLOSE = datetime(2026,11,24,18,0,tzinfo=timezone.utc)
OPEN = CLOSE.replace(hour=14,minute=30)
ZONE = dict(id="A",low=99.9,price=100.,high=100.1,strength=80,as_of=OPEN.isoformat(),families=["price structure"],sources=["Previous high"])
TARGETS = [dict(ZONE,id=str(n),price=100.+n,low=99.9+n,high=100.1+n) for n in (2,3)]


@pytest.fixture(autouse=True)
def subscribed_footprint(monkeypatch):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED", "true")


def makebar(at, op, low, high, close):
    return dict(time_utc=at.isoformat(),open=op,high=high,low=low,close=close,volume=100)


@pytest.mark.parametrize("setup,prior,before,latest",[
    ("Key level bounce",100.2,100.3,(100.18,100.02,100.45,100.4)),
    ("Key level rejection",100.2,100.3,(100.18,99.8,100.45,100.4)),
    ("Failed breakout and liquidity trap",99.7,100.3,(99.7,99.65,100.45,100.4)),
    ("Early confirmed breakout",99.7,99.6,(99.7,99.65,100.45,100.4)),
    ("Breakout and retest",100.2,99.6,(100.18,100.02,100.45,100.4)),
])
@pytest.mark.parametrize("side",[-1,1])
def test_setup_paths_known_zone_only(setup,prior,before,latest,side):
    vals = [(before,before-.01,before+.01,before),(prior,prior-.01,prior+.01,prior),latest]
    bars=[]
    for i,(op,low,high,close) in enumerate(vals):
        m=lambda price:100+side*(price-100)
        bars.append(makebar(CLOSE+(i-3)*MINUTE,m(op),min(m(low),m(high)),max(m(low),m(high)),m(close)))
    b = _bars(bars,CLOSE,OPEN)
    assert _pattern(b,ZONE,side,2)[0]==setup
    assert _pattern(b,dict(ZONE,as_of=CLOSE.isoformat()),side,2) is None


def inputs():
    bars=[makebar(OPEN+i*MINUTE,100.2,100.12,100.34,100.2) for i in range(int((CLOSE-OPEN)/MINUTE)-1)]
    bars.append(makebar(CLOSE-MINUTE,100.2,100.01,100.45,100.4))
    def feed(rows,**kwargs):
        return Feed(Snapshot(rows,dict(symbol="SPY",**kwargs),CLOSE))
    ctx=SimpleNamespace(chart_quote=dict(price=100.4,at=CLOSE),session=CLOSE.date(),now=CLOSE,ticker="SPY",
                        paused=False,preview=False,price_provider="Webull",expiry=str(CLOSE.date()),dte=0,
                        option_max_age=30,webull_store=None,journal=None)
    read=dict(candles=bars,bars=feed(bars),flow=feed([],interval="5m"),bars_ready=True,
              minute_close=CLOSE,regime=dict(atr=1.0))
    base=dict(symbol="SPY",expiry=ctx.expiry,session=str(ctx.session),source="Webull",quote_at=CLOSE.isoformat(),
              feed_timing=dict(quote_ready=True),gex=20,gamma_at=CLOSE.isoformat(),flow=dict(floor=100),
              regime="Normal", movement_v3=dict(symbol="SPY",source="Webull",preview=False,at=CLOSE.isoformat(),
                      quality=dict(cvd="SPY observed footprint"),freshness=dict(cvd=CLOSE.isoformat()),
                      features=dict(footprint_pressure=.75,relative_volume=1.5,acceleration=.4)))
    one=feed([dict(time=(CLOSE-i*MINUTE).isoformat(),net_premium_usd=100,closed=True) for i in (3,2,1)],interval="1m")
    ctx.timeline=lambda **kwargs:one
    return ctx,read,base,one


@pytest.mark.parametrize(("age", "expiry_waiting", "expected"), [
    (30, False, []),
    (31, False, ["KLI cash quote exceeds 30 seconds."]),
    (3, True, ["Waiting for the nearest listed expiration."]),
    (34, True, ["KLI cash quote exceeds 30 seconds.", "Waiting for the nearest listed expiration."]),
])
def test_kli_reports_its_price_age_and_listing_gates(age, expiry_waiting, expected):
    ctx, read, base, one = inputs()
    ctx.now = CLOSE + timedelta(seconds=age)
    ctx.expiry_waiting = expiry_waiting
    plan = evaluate(ctx, read, base, [], minute_flow=one)
    assert plan["data_reasons"] == expected
    if expected:
        assert plan["status"] == "WAITING FOR KEY LEVEL"
        assert plan["reasons"] == expected


def test_completed_flow_clocks_and_optional_modes():
    ctx, read, _, _ = inputs()
    bars=_bars(read["candles"],CLOSE,OPEN)
    rows=_confirmations(bars,1,CLOSE-5*MINUTE,100.1,OPEN,[100]*3,[500],100)
    assert rows["1m"] and not rows["2x1m"] and rows["3m"] and rows["5m"]
    missing=_confirmations(bars,1,CLOSE-MINUTE,100.1,OPEN,[None]*3,[500],100)
    assert all(x is None for x in missing.values())


def test_ranker_uses_kli_geometry_and_native_model_paths(monkeypatch):
    import contract_recommendation as ranker
    import paper_engine
    from tests.test_contract_recommendation import quote_feed
    ctx,read,base,one=inputs()
    monkeypatch.setattr(paper_engine,"ranking_capacity",lambda journal,now,track:(1000,None, (10_000, 2)))
    listing = Feed(Snapshot([{"symbol":"SPY","expiry":ctx.expiry}],{"symbol":"SPY"},CLOSE))
    monkeypatch.setattr(ranker,"contract_expirations",lambda c:listing)
    monkeypatch.setattr(ranker,"contract_chain",lambda c,exp,right,**kw:(quote_feed(0,c,right,spot=100.4),"Webull"))
    # Real path generation and option pricing; the model can legitimately reject all quotes.
    plan=evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=one)
    assert plan["score"]>=60 and plan["setup"]=="Key level bounce"
    rec=plan["contract_recommendation"]
    assert rec["diagnostics"]["paths"]>0 and rec["candidates"]
    assert rec["target"]==plan["tp1"] and rec["stop"]==plan["stop"]
    assert paper_engine.MAX_DEBIT == 10_000
    assert all(r.get("cost",0)<=paper_engine.MAX_DEBIT for r in rec["candidates"])
    assert plan["status"]==("ENTER LONG" if rec["selected"] else "GET READY")


def test_missing_and_stale_flow_cannot_be_substituted_by_high_score():
    ctx,read,base,one=inputs()
    for feed in (Feed(),Feed(Snapshot(one.rows,dict(symbol="SPY",interval="5m"),CLOSE)),
                 Feed(Snapshot(one.rows,dict(symbol="SPY",interval="1m"),CLOSE+MINUTE))):
        plan=evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=feed)
        assert plan["status"]=="REVERSAL WATCH" and plan["confirmations"]["1m"] is None
    read["bars_ready"]=False
    assert evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=one)["status"]=="WAITING FOR KEY LEVEL"


def test_near_target_and_extended_entry_rejected_before_ranking():
    ctx,read,base,one=inputs()
    close_target=dict(TARGETS[0],low=100.45,price=100.55,high=100.65)
    assert evaluate(ctx,read,base,[ZONE,close_target,TARGETS[1]],minute_flow=one)["status"]=="AVOID"
    ctx.chart_quote["price"]=101.2
    assert evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=one)["status"]=="AVOID"


def test_only_prior_same_scope_wall_snapshot_reconciles_after_refresh():
    from kli_engine import _frozen
    from unittest.mock import Mock
    ctx,read,_,_=inputs()
    ctx.scope = "0DTE"
    ctx.journal = Mock()
    current = {**ZONE,"sources":["GEX + concentration (2.6e4) · Tradytics modeled gamma at 17:59"]}
    previous = {**ZONE,"sources":["GEX + concentration (2.2e4) · Tradytics modeled gamma at 17:50"]}
    payload = dict(symbol="SPY",scope=ctx.scope,source="Webull",frozen_zones=[previous])
    ctx.journal.records.return_value=[
        dict(origin=CLOSE.isoformat(),payload={**payload,"frozen_zones":[]}),
        dict(origin=(CLOSE-7*MINUTE).isoformat(),payload={**payload,"scope":"all","frozen_zones":[]}),
        dict(origin=(CLOSE-8*MINUTE).isoformat(),payload=payload)]
    assert _frozen(ctx,read,[current])==[previous]
    assert not _frozen(ctx,read,[{**current,"sources":["VWAP · CASH"]}])


def test_failed_move_ranker_gate_is_specific_to_confirmed_trap():
    from contract_recommendation import _opportunity
    plan=dict(strategy_family="KLI",setup="Failed breakout and liquidity trap",confirmed=True,status="ENTER SHORT",
              direction=-1,movement_v3=dict(state="FAILED MOVE"))
    assert _opportunity(plan)=="qualified"
    assert _opportunity(dict(plan,setup="Early confirmed breakout")) is None
    assert _opportunity(dict(plan,strategy_family="Original")) is None
    assert _opportunity(dict(plan,movement_v3=dict(state="CONFLICTING PRESSURE"))) is None


def test_market_context_requires_source_clock_for_breadth_and_keeps_inventory_modeled():
    from types import SimpleNamespace
    from datetime import datetime, timezone, timedelta
    from tradytics_feed import Feed, Snapshot
    from kli_engine import _market_context
    now = datetime(2026,11,3,16,tzinfo=timezone.utc)
    breadth = {"up":2300,"down":1200}
    ctx = SimpleNamespace(now=now, exposure=lambda _:Feed(), get=lambda _:Feed(Snapshot(breadth,{},now)))
    plan = {"spot":500,"atr":1}
    assert _market_context(ctx,{},plan) == {"modeled_dealer":None,"market_breadth":None}
    breadth["time"] = (now-timedelta(seconds=6)).isoformat()
    assert _market_context(ctx,{},plan)["market_breadth"]["advancing"] == 2300
