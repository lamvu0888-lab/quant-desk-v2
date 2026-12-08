"""Session-close context stays useful without authorizing stale entries or paid work."""
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from kli_reference import closed_context, next_open
from market_session import rth_bounds
from paper_engine import valid_plan
from tradytics_feed import Feed, FeedError, Snapshot

MINUTE = timedelta(minutes=1)
DAY = date(2026,12,7)


def workspace(day=DAY, symbol="SPY"):
    opened, closed = rth_bounds(day)
    now = closed+timedelta(hours=4,minutes=41)
    rows = [dict(symbol=symbol,time_utc=(opened+i*MINUTE).isoformat(),
                 open=100,high=102,low=99,close=101,volume=100,vwap=100.5,closed=True)
            for i in range(int((closed-opened)/MINUTE))]
    ctx = SimpleNamespace(ticker=symbol,price_provider="Schwab",now=now,session=day,
                          expiry=str(day),preview=False,paused=False,chart_quote=None,journal=None,scope="0 DTE",dte=0)
    def feed(data, **meta):
        return Feed(Snapshot(data,{"symbol":symbol,**meta},now))
    flow = [dict(time=(closed-i*5*MINUTE).isoformat(),net_premium_usd=value)
            for i,value in ((3,100),(2,200),(1,-50))]
    read = dict(candles=rows,bars=feed({"candles":rows},source="Schwab"),bars_ready=False,
                minute_close=closed,regime={"atr":1.},flow=feed(flow,interval="5m"),
                gamma_feed=feed({"symbol":symbol,"greek":"gamma","time":closed.isoformat(),"total":-50}))
    return ctx,read


@pytest.mark.parametrize("symbol", ["SPY","SPX","QQQ","AMD"])
def test_complete_cash_history_restores_reference_levels_without_live_quote(symbol):
    ctx,read = workspace(symbol=symbol)
    before = deepcopy(read)
    plan = closed_context(ctx,read)
    assert plan["spot"] == 101 and plan["reference_minutes"] == plan["expected_minutes"] == 390
    assert plan["zones"] and {"Opening range (15m) high","Opening range (15m) low"} <= {
        c["label"] for z in plan["zones"] for c in z["constituents"]}
    assert plan["reference_at"] == rth_bounds(DAY)[1].isoformat()
    assert plan["next_open"] == rth_bounds(date(2026,12,8))[0].isoformat()
    assert plan["context_only"] and not plan["confirmed"] and not plan["rank_contracts"]
    assert plan["flow_label"] == "+250 signed premium" and plan["gamma_environment"] == "Negative"
    assert all(plan[k] is None for k in ("score","trigger","entry","stop","tp1","tp2","hold"))
    assert not valid_plan(plan) and read == before


@pytest.mark.parametrize("fault", ["foreign_symbol","foreign_rows","foreign_source","error","delayed","sandbox","future_receipt","premature_receipt","no_bars"])
def test_reference_rejects_unverified_provider_inputs(fault):
    ctx,read = workspace()
    meta = dict(read["bars"].snapshot.meta)
    received = ctx.now
    if fault=="foreign_symbol": meta["symbol"]="QQQ"
    if fault=="foreign_rows":
        for row in read["candles"]:
            row["symbol"]="QQQ"
    if fault=="foreign_source": meta["source"]="Webull"
    if fault=="error": read["bars"]=Feed(error=FeedError("Unavailable","offline"))
    if fault=="delayed": meta["delay_minutes"]=15
    if fault=="sandbox": meta["sandbox"]=True
    if fault=="future_receipt": received += MINUTE
    if fault=="premature_receipt": received = rth_bounds(DAY)[0]
    if fault=="no_bars": read["candles"]=[]
    if fault!="error": read["bars"]=Feed(Snapshot({"candles":read["candles"]},meta,received))
    assert closed_context(ctx,read) is None


def test_partial_history_and_future_forming_bar_do_not_claim_full_session():
    ctx,read = workspace()
    read["candles"].pop(12)
    read["candles"].append(dict(symbol="SPY",time_utc=ctx.now.isoformat(),
                                 open=1000,high=1001,low=999,close=1000,volume=1,forming=True))
    plan = closed_context(ctx,read)
    assert plan["reference_minutes"] == 389 and plan["spot"] == 101
    assert plan["reference_at"] == rth_bounds(DAY)[1].isoformat()


def test_extended_hours_prices_never_replace_cash_close():
    ctx,read = workspace()
    read["candles"].append(dict(symbol="SPY",time_utc=(ctx.now-2*MINUTE).isoformat(),
                                 open=1000,high=1001,low=999,close=1000,volume=1,closed=True))
    assert closed_context(ctx,read)["spot"] == 101


def test_prior_day_flow_and_duplicate_bins_remain_unavailable():
    ctx,read = workspace()
    read["flow"].snapshot.data.append(read["flow"].rows[-1])
    assert closed_context(ctx,read)["flow_at"] is None
    ctx,read = workspace()
    read["gamma_feed"].obj["time"] = (ctx.now-timedelta(days=1)).isoformat()
    assert closed_context(ctx,read)["gamma_environment"] == "Unavailable"


def test_exchange_early_close_weekend_and_premarket():
    ctx,read = workspace(date(2026,11,27))
    plan = closed_context(ctx,read)
    assert plan["reference_minutes"] == plan["expected_minutes"] == 210
    assert plan["next_open"] == rth_bounds(date(2026,11,30))[0].isoformat()
    ctx,read = workspace()
    ctx.now = rth_bounds(date(2026,12,8))[0]-timedelta(hours=1)
    assert closed_context(ctx,read)["next_open"] == rth_bounds(date(2026,12,8))[0].isoformat()
    assert next_open(rth_bounds(date(2026,12,4))[1]+timedelta(days=2)) == rth_bounds(DAY)[0]


def test_regular_session_and_preview_never_use_reference_as_an_entry(monkeypatch):
    ctx,read = workspace()
    ctx.now = rth_bounds(DAY)[0]+100*MINUTE
    assert closed_context(ctx,read) is None
    ctx,read = workspace()
    ctx.preview=True
    assert closed_context(ctx,read) is None
    ctx.preview=False
    ranker = Mock(side_effect=AssertionError("No after-hours contract ranking"))
    monkeypatch.setattr("decision_flow.finalize_contract",ranker)
    from kli_engine import evaluate
    live = evaluate(ctx,read,{},[])
    assert live["status"] == "WAITING FOR KEY LEVEL" and not valid_plan(live) and not ranker.called


def test_after_hours_panel_renders_reference_instead_of_zero_score_or_paid_review(monkeypatch):
    forbid = Mock(side_effect=AssertionError("No after-hours assessment or paid request"))
    monkeypatch.setattr("kli_ai.assessment",forbid)
    monkeypatch.setattr("kli_ai.observe",forbid)
    monkeypatch.setattr("kli_engine.build_kli",forbid)
    app = AppTest.from_string('''
from kli_views import key_level_panel
from tests.test_kli_reference import workspace
ctx,read=workspace()
key_level_panel(ctx,read,{},[])
''').run()
    assert not app.exception
    text = " ".join(m.value for m in app.markdown)
    assert "Last completed cash close" in text and "390/390" in text and "Recorded cash minutes" in text
    assert "0/100" not in text and "No current paid review" not in text
    assert any("Entry checks resume at" in info.value for info in app.info)
    assert any("Event reviews resume" in cap.value for cap in app.caption)
    assert not forbid.called
