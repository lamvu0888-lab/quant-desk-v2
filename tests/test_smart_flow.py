"""Offline fixtures for the overview's read-only options tape."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from smart_flow import annotate, flow_view, handle_action
from terminal_views import Desk, default_premium
from tradytics_feed import Feed, Snapshot

NOW = datetime(2026, 12, 11, 15, 30, tzinfo=timezone.utc)


def execution(when=NOW, **changes):
    row = dict(type="Call", time="10:30:00", side="Buy", checked=True, premium=500000,
               expiry="2026-12-18", strike=710, size=1000, price=5, bid=4.95, ask=5)
    row.update(changes)
    return when, row, dict(kind="sweep", contract="SPY261218C00710000")


@pytest.mark.parametrize("right,side,price,hit,bias", [
    ("Call","Buy",5,"ASK",1), ("Call","Sell",4.95,"BID",-1),
    ("Put","Buy",5,"ASK",-1), ("Put","Sell",4.95,"BID",1),
    ("Call","Sell",5,"ASK",0), ("Put","Buy",4.975,"MID",0),
    ("Call","Buy",5.1,"OUTSIDE",0), ("Call","Buy",4.98,"INSIDE",0),
])
def test_side_is_a_quote_inference(right, side, price, hit, bias):
    item = execution(type=right, side=side, price=price)
    annotate("SPY", [item])
    row = item[1]
    assert (row["hit"], row["bias"]) == (hit, bias)
    assert row["flag"] == "Sweep"


@pytest.mark.parametrize("fields,source", [
    ({"checked":False}, {}), ({"bid":5}, {}), ({"price":None}, {}),
    ({"ask":None}, {}), ({"side":"Unknown"}, {}), ({},{"condition":"Spread"}),
    ({}, {"kind":"complex"}), ({},{"multi_leg":True}), ({},{"package_id":"pack"}),
])
def test_uncertain_print_has_no_direction(fields, source):
    item = execution(**fields)
    item[2].update(source)
    annotate("SPY", [item])
    assert not item[1]["bias"]


def test_repeat_count_uses_only_prior_same_series_and_side():
    rows = [execution(NOW-timedelta(minutes=n)) for n in (16,13,6,5,4,3,2,1,0)]
    rows[2][2]["contract"]="SPXW261218C00710000"
    rows[4][1]["expiry"]="2026-12-21"
    rows[5][1].update(side="Sell", price=4.95)
    rows[6][2]["condition"]="complex"
    rows[7][1]["type"]="Put"
    annotate("SPY", rows)
    assert (rows[-1][1]["repeat5"], rows[-1][1]["repeat15"]) == (2,3)
    assert rows[0][1]["repeat15"] == 1
    assert len({r[1]["flowId"] for r in rows}) == len(rows)


def test_overview_watchlist_filters_and_navigation(monkeypatch, overview_payload):
    from streamlit.testing.v1 import AppTest
    from pathlib import Path
    monkeypatch.setattr("dotenv.dotenv_values", lambda *a, **k: {})
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "terminal.py"), default_timeout=30)
    app.session_state["desk_mode"]="Preview"
    app.run()
    p = overview_payload(app)
    assert not p["smartFlow"]["watch"] and p["smartFlow"]["others"] == []
    app.session_state["flow_watch"] = True
    app.run()
    p = overview_payload(app)
    view = p["smartFlow"]
    from focus_universe import FOCUS_SYMBOLS
    assert tuple(view["ready"]) == FOCUS_SYMBOLS
    assert {r["symbol"] for r in view["others"]} == set(FOCUS_SYMBOLS)-{"SPY"}
    assert all(r["premium"] >= (500000 if r["symbol"]=="SPX" else 250000 if r["symbol"]=="QQQ" else 100000) for r in view["others"])
    target = view["others"][0]
    state = {k:app.session_state[k] for k in ("desk_ticker","flow_allowed","flow_targets","flow_watch","flow_context")}
    selected=[]
    event=dict(action="locate",ticker="SPY",flowId=target["flowId"])
    for change in (dict(event, ticker="QQQ"), dict(event, flowId="invented"),dict(event,flowId=[])):
        handle_action(state, change, selected.append)
    assert not selected
    handle_action(state, event, selected.append)
    assert selected == [target["symbol"]]
    assert state["flow_pin"]["flowId"] == target["flowId"]


class TapeStore:
    def __init__(self):
        self.calls = []
        self.snapshots = {}

    def get(self, name, *, paused, symbol, **params):
        assert name == "flow"
        if not paused:
            self.calls.append(symbol)
            self.snapshots[symbol] = Snapshot([], {"symbol": symbol}, self.now)
        return Feed(self.snapshots.get(symbol))


@pytest.mark.parametrize("status, start, interval", [
    ("OPEN", NOW, 1),
    ("CLOSED", NOW + timedelta(hours=7), 60),
])
def test_pace_and_rotate_focus_without_starvation_or_paused_requests(status,start,interval):
    from focus_universe import FOCUS_SYMBOLS
    store = TapeStore()
    data = dict(mode="Live", status=status, orderType="Calls & puts", ordersEnabled=True, prints=[])
    state = {"flow_watch":True, "desk_ticker":"SPY"}
    ctx = Desk("SPY",start,store,False,False,None,True)
    for step in range(12):
        store.now = start + timedelta(seconds=step*interval)
        n = len(store.calls)
        current = Feed(Snapshot([], {"symbol":"SPY"}, store.now))
        for _ in range(2):
            view = flow_view(state, replace(ctx,now=store.now), data, current, default_premium)
        assert len(store.calls)-n <= 2
        if step == 5:
            assert set(view["ready"]) == set(FOCUS_SYMBOLS)
            assert not state["flow_warming"]
            assert set(store.calls) == set(FOCUS_SYMBOLS)-{"SPY"}
    if status=="CLOSED":
        assert set(store.calls[12:]) == set(FOCUS_SYMBOLS)-{"SPY"}
    n = len(store.calls)
    flow_view(state,replace(ctx,now=start+timedelta(hours=1),paused=True),data,current,default_premium)
    assert len(store.calls)==n
    state["flow_watch"]=False
    handle_action(state,dict(ticker="SPY",action="scope",watch=True),None)
    assert not state["flow_watch"]
    state.update(flow_preview=True,flow_watch=True)
    view=flow_view(state,ctx,data,current,default_premium)
    assert not view["watch"] and len(store.calls)==n


def test_directional_windows_use_receipt_and_stop_at_the_session_close():
    from market_session import rth_bounds
    from smart_flow import totals
    ctx=Desk("SPY",NOW+timedelta(hours=7),TapeStore(),False,False,None,True)
    close=rth_bounds(ctx.session)[1]
    rows=[execution(close-timedelta(minutes=n)) for n in (30,15,5,1,0,-1)]
    rows[3][1]["type"]="Put"
    rows[4][1]["checked"]=False
    annotate("SPY",rows)
    prints=[r[1] for r in rows]
    windows=totals(prints,close.timestamp())
    assert [w["bull"] for w in windows["All"]]==[0,500000,1000000]
    assert windows["Put"][0]["bear"]==500000
    assert windows["Call"][0]["unknown"]==500000
    data=dict(mode="Live",status="CLOSED",orderType="Calls & puts",ordersEnabled=True,prints=prints)
    for lag,group in [(timedelta(seconds=121),"late"),(timedelta(seconds=20),"ready"),
                      (close-ctx.now-timedelta(seconds=1),"missing")]:
        view=flow_view({},ctx,data,Feed(Snapshot([],{},close-lag)),default_premium)
        assert view["clock"]=="16:00:00" and view[group]==["SPY"]
        assert view["windows"]["All"][0]["bear"]==(500000 if group=="ready" else 0)


@pytest.mark.parametrize("right,side,score,bias", [
    ("call","bought",2,1), ("call","sold",-1,-1),
    ("put","bought",1,-1), ("put","sold",-3,1),
])
def test_aggregated_flow_uses_checked_side_and_midpoint_without_inventing_fill(right,side,score,bias):
    from desk_analytics import order_rows
    from market_session import rth_bounds
    from workspace_data import _tape
    ctx=Desk("SPY",NOW,TapeStore(),False,False,None,True)
    raw = dict(symbol="SPY", id=1001, time=NOW.isoformat(), type=right, strike=710,
               expiry="2026-12-18", kind="sweep", size=500, mid_price=4.125, premium_usd=206250,
               side=side, side_checked=True, aggression=score)
    feed=Feed(Snapshot([raw],{"symbol":"SPY"},NOW))
    rows=order_rows(feed.rows,"SPY",NOW,session=ctx.session)
    prints, _, _, _ = _tape(ctx,rows,feed,*rth_bounds(ctx.session),100000,None,[])
    item, = prints
    assert item["price"] is item["bid"] is item["ask"] is None
    assert item["midPrice"]==4.125 and item["hit"]=="MID REF"
    assert item["bias"]==bias and item["reading"].endswith("est.")
    assert ("Aggressive" in item["reading"]) == (abs(score)>=2)
    data=dict(mode="Live",status="OPEN",orderType="Calls & puts",ordersEnabled=True,prints=prints)
    view=flow_view({},ctx,data,feed,default_premium)
    key="bull" if bias>0 else "bear"
    assert view["summaryCount"]==1
    assert view["windows"][right.title()][0][key]==206250


@pytest.mark.parametrize("changes", [
    dict(aggression=0),dict(aggression=-2),dict(aggression=None),dict(aggression=True),
    dict(aggression=4),dict(aggression=1.5),dict(mid_price=-1),dict(condition="complex"),
    dict(multi_leg=True),dict(bid=0),dict(price="invalid"),dict(ask=5),dict(spread_id="X"),
])
def test_aggregate_midpoint_does_not_override_bad_or_incomplete_evidence(changes):
    item=execution(price=None,bid=None,ask=None)
    item[2].update({"mid_price":4.98,"aggression":2,**changes})
    annotate("SPY",[item])
    assert item[1]["bias"]==0 and item[1]["price"] is None


def test_aggregate_midpoint_never_overrides_real_quote_or_unchecked_side():
    for fields in [dict(checked=False,price=None,bid=None,ask=None),dict(price=4.95),dict(price=4.975)]:
        item=execution(**fields)
        item[2].update(mid_price=4.975,aggression=2)
        annotate("SPY",[item])
        assert item[1]["bias"]==0
