from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import kli_engine
import paper_abc_scheduler as scheduler
from market_session import rth_bounds
from research_journal import Journal
from tests.test_kli_engine import CLOSE, MINUTE, OPEN, TARGETS, ZONE, inputs, makebar
from tests.test_paper_dashboard import PLAN, qualified
from tradytics_feed import Feed, Snapshot


@pytest.fixture(autouse=True)
def subscribed_footprint(monkeypatch):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED", "true")


def opening_inputs(minute=9):
    ctx, read, base, _ = inputs()
    now = OPEN + minute * MINUTE
    ctx.now = now
    ctx.chart_quote = {"price": 100.46, "at": now}
    bars = [makebar(OPEN+i*MINUTE,100.2,100.12,100.34,100.2) for i in range(minute-2)]
    bars += [makebar(now-2*MINUTE,100.2,100.01,100.45,100.4),
             makebar(now-MINUTE,100.51,100.32,100.55,100.46)]
    read.update(candles=bars,bars=Feed(Snapshot(bars,{"symbol":"SPY"},now)),
                minute_close=now,flow=Feed())
    base.update(quote_at=now.isoformat(),gex=None,gamma_at=None)
    base["movement_v3"].update(at=now.isoformat(),freshness={"cvd":now.isoformat()})
    base["movement_v3"]["features"].update(footprint_pressure=.75,relative_volume=1.5,acceleration=.4)
    return ctx, read, base


def test_opening_entry_requires_real_broker_confirmation(monkeypatch):
    rank = Mock(side_effect=lambda c,p,r,track: dict(p,contract_recommendation={
        "status":"qualified", "selected":{"cost":250}, "simulated":False, "daily_capacity_verified":True}))
    monkeypatch.setattr("decision_flow.finalize_contract",rank)
    ctx, read, base = opening_inputs()
    plan=kli_engine.evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=Feed())
    assert plan["status"]=="ENTER LONG"
    assert plan["confirmation_mode"] == kli_engine.OPENING_FALLBACK
    assert plan["opening_fallback"] and plan["confirmations"]["opening_broker"]
    assert plan["flow"]["recent_net"] is None and plan["evidence"]["netflow"] == 0
    assert plan["score"]>=plan["entry_minimum"] and plan["tp1"]>plan["entry"]>plan["stop"]
    assert rank.call_count==1

    base["movement_v3"]["quality"]["cvd"]="Estimated from close"
    assert kli_engine.evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=Feed())["status"]=="REVERSAL WATCH"
    base["movement_v3"]["quality"]["cvd"]="SPY observed footprint"
    base["movement_v3"]["freshness"]["cvd"]=(ctx.now-MINUTE).isoformat()
    assert kli_engine.evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=Feed())["status"]=="REVERSAL WATCH"
    assert rank.call_count==1


@pytest.mark.parametrize("width,premium",[(1,-100),(1,0),(1,100),(5,-500),(5,0),(5,500)])
def test_any_available_exact_flow_disables_opening_exception(width,premium,monkeypatch):
    monkeypatch.setattr("decision_flow.finalize_contract",Mock(side_effect=AssertionError("order candidate")))
    ctx, read, base=opening_inputs()
    one=Feed()
    if width==1:
        # Even an available prior one-minute bin in the current confirmation window counts.
        one=Feed(Snapshot([{"time":(ctx.now-2*MINUTE).isoformat(),"net_premium_usd":premium}],
                          {"interval":"1m","symbol":"SPY"},ctx.now))
    else:
        # At 9:39, the latest available 5m interval was 9:30–9:35, not 9:34–9:39.
        read["flow"]=Feed(Snapshot([{"time":OPEN.isoformat(),"net_premium_usd":premium}],
                                    {"interval":"5m","symbol":"SPY"},ctx.now))
    plan=kli_engine.evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=one)
    assert plan["status"]=="REVERSAL WATCH"
    assert not plan.get("opening_fallback")


def test_opening_window_is_strict_and_uses_exchange_session(monkeypatch):
    ctx, read, base=opening_inputs(30)
    plan=kli_engine.evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=Feed())
    assert plan["status"]=="REVERSAL WATCH" and not plan.get("opening_fallback")
    bounds = rth_bounds(OPEN.date())
    assert kli_engine.opening_fallback_window(bounds[0],bounds)
    assert kli_engine.opening_fallback_window(bounds[0]+timedelta(minutes=29,seconds=59),bounds)
    assert not kli_engine.opening_fallback_window(bounds[0]+timedelta(minutes=30),bounds)
    assert not kli_engine.opening_fallback_window(bounds[0]-timedelta(seconds=1),bounds)
    assert not kli_engine.opening_fallback_window(CLOSE,None)

    # An intent produced immediately before 10 ET may not be filled once the cutoff passes.
    from paper_engine import attempt_entry
    now=bounds[0]+timedelta(minutes=30)
    origin=(now-timedelta(seconds=5)).isoformat()
    trade={"plan":dict(PLAN,opening_fallback=True),"symbol":"SPY","origin":origin,
           "session":str(now.date()),"state":"PENDING","reason":"candidate"}
    attempt_entry(trade,SimpleNamespace(now=now),None,False)
    assert trade["state"]=="SKIPPED" and "Opening" in trade["reason"]


def test_standalone_worker_emits_permitted_kli_without_discord_or_ai(tmp_path,monkeypatch):
    from kli_worker import record_scan
    from paper_engine import KLI, PaperLedger
    journal=Journal(tmp_path/"desk.sqlite",dsn="")
    now=CLOSE
    ledger=PaperLedger(journal)
    ledger.start(now)
    journal.insert("permissions","DESK","watch_permissions","watchlist",now,
                   {"monitor":["SPY","QQQ"],"paper":["SPY","IWM"],"ai":["SPY"]})
    desk=Mock(wraps=scheduler.Desk)
    monkeypatch.setattr(scheduler,"Desk",desk)
    monkeypatch.setattr(scheduler,"monitor_dte",lambda *_:0)
    monkeypatch.setattr(scheduler,"_pick_pair",lambda ctx,*_: (replace(ctx),{},[]))
    read={"minute_close":now}
    original={"status":"WAIT","symbol":"SPY"}
    monkeypatch.setattr(scheduler,"read_workspace",lambda *_a,**_k:read)
    monkeypatch.setattr(scheduler,"build_decision",lambda *_a,**_k:(original,))
    plan=qualified(dict(PLAN,strategy_family="KLI"),now,676)
    monkeypatch.setattr(kli_engine,"build_kli",lambda *_:plan)
    ai=Mock(side_effect=AssertionError("Unexpected paid KLI job"))
    monkeypatch.setattr("kli_ai.observe",ai)
    from test_paper_abc_scheduler import fresh_watch
    watch = fresh_watch(monitor=("SPY","QQQ"),paper=("SPY",),ai=())
    for _ in range(2):
        scheduler.scan_plans(None,None,None,None,now_fn=lambda:now,review_journal=journal, watchlist=watch)
    assert [call.args[0] for call in desk.call_args_list]==["SPY","SPY"]
    # Same store and cooldown as a concurrently resumed Discord caller.
    duplicate=scheduler.Desk("SPY",now,None,False,False,0,True,"Tradytics")
    record_scan(journal,duplicate,read,original,{"monitor","paper","ai"},get_now=lambda:now)
    assert len(journal.records("SPY","kli_paper_entry"))==1
    assert not ai.called
    with journal.connection() as db:
        ledger.ingest(db)
        row,=ledger.rows(db)
    assert row["track"]==KLI and row["state"]=="PENDING"
