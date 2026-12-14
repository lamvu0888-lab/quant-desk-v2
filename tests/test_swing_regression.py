"""Offline production-shape inputs for the Swing and LEAPS worker."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from market_session import calendar
from research_journal import Journal
import swing_leaps as q
from tests.test_swing_leaps import DAY, CLOSE, ENTRY, OPEN, SWING_CODE, Feed, row
from tradytics_feed import FeedError, Snapshot, TradyticsClient


def _worker(tmp_path, now=ENTRY, **kwargs):
    journal=Journal(path=tmp_path/"paper.db",dsn="")
    return q.Worker(journal, Feed(), lambda key, default="":default, now_fn=lambda: now, **kwargs)


def _plan():
    return dict(q.candidate(row(),"Swing",DAY), contract_status="REQUEST ERROR",contracts=None)


def _entry(worker,plan,active=None):
    trigger=OPEN+timedelta(minutes=30)
    return worker.fill(plan,"Baseline",(trigger,101,102,100,101.1),trigger,ENTRY,
                       ENTRY.date(),[] if active is None else active,{})


def _quotes(codes):
    return {code:dict(contract=code,at=ENTRY,received_at=ENTRY,bid=8.8,ask=9,bid_size=1,ask_size=2)
            for code in codes}


def test_unsupported_endpoints_are_never_dispatched(tmp_path):
    client=TradyticsClient("test",transport=Mock(side_effect=AssertionError("No transport")))
    worker=_worker(tmp_path)
    worker.client=client
    calls=[]
    original=client.get

    def dispatch(name, **params):
        calls.append(name)
        return original(name,**params)

    client.get=dispatch
    assert q.data_status(worker.get_bars,"NVDA",OPEN,OPEN+timedelta(hours=6),ENTRY)[0] is None
    assert q.data_status(q.weekly_trend,client,"NVDA",DAY)[0] is None
    assert q.data_status(q.option_research,client,"NVDA",DAY,101,"Swing")[0] is None
    assert not calls


@pytest.mark.parametrize("status",["REQUEST ERROR","UNSUPPORTED"])
def test_recover_failed_discovery_once_without_changing_old_scan(tmp_path,status):
    worker=_worker(tmp_path,option_quotes=_quotes)
    plan=dict(_plan(),contract_status=status)
    active=[dict(mode="Swing",variant="Baseline",symbol="NVDA",state="OPEN",share_entry=101)]
    outcome,record=_entry(worker,plan,active)
    assert outcome=="filled" and record["option_code"]==SWING_CODE
    assert _entry(worker,plan,active)==("duplicate",None)
    assert plan["contracts"] is None and plan["contract_status"]==status
    assert [k for k,args in worker.client.calls]==["chain"]


def test_exact_contract_matching_after_discovery(tmp_path):
    def swapped(codes):
        return {c:dict(v,contract="AAPL270115C00095000") for c,v in _quotes(codes).items()}
    worker=_worker(tmp_path, option_quotes=swapped)
    plan=dict(_plan(),contract_status="available",contracts={"call":dict(code=SWING_CODE,expiry="2027-01-15")})
    assert not _entry(worker,plan)[1]
    assert not worker.book.items("OPEN")


def test_first_completed_close_after_fill_is_checked():
    # Filled at 10:17 ET. A 10:30 close can invalidate this position.
    signal=q.next_exit(dict(opened=ENTRY.isoformat(),stop=98,target=106),[
        (OPEN+timedelta(minutes=30),101,102,97,97),
        (OPEN+timedelta(minutes=45),101,102,96,96)])
    assert signal==(OPEN+timedelta(minutes=60),"Invalidated")


def test_pending_option_exit_can_be_priced_when_underlying_history_is_missing(tmp_path):
    worker=_worker(tmp_path,option_quotes=_quotes)
    trade=dict(id="fixture",state="OPEN",symbol="NVDA",instrument="option",option_entry=9,
               option_code=SWING_CODE,opened=CLOSE.isoformat(),exit_signal_at=OPEN.isoformat(),
               exit_reason="Invalidated",deadline="2026-12-10")
    worker.book.put(trade["id"],trade)
    worker.exits([trade],{},OPEN,ENTRY,ENTRY.date())
    assert worker.book.items("CLOSED")[0]["option_exit"]==8.8


def test_brkb_standard_root_requires_verified_class_and_multiplier(tmp_path):
    worker=_worker(tmp_path, option_quotes=_quotes)
    plan=q.candidate(row("BRK.B"),"Swing",DAY)
    code="BRKB270115C00095000"
    base=dict(symbol="BRK.B",contract=code,standard=True,multiplier=100,type="call",
              expiry="2027-01-15",strike=95,bid=8.8,ask=9,delta=.72,open_interest=200)
    for changes in [dict(symbol="BRKA"),dict(standard=False),dict(adjusted=True),dict(multiplier=50),
                    dict(type="put"), dict(symbol=None),dict(strike=95.001),dict(contract="BRKA270115C00095000")]:
        assert not q.option_ideas([{**base,**changes}],"BRK.B",DAY,101,"Swing")
    contracts=q.option_ideas([base],"BRK.B",DAY,101,"Swing")
    assert contracts["call"]["code"]==code
    outcome,record=_entry(worker,dict(plan,contract_status="available",contracts=contracts))
    assert outcome=="filled" and record["option_code"]==code and record["symbol"]=="BRK.B"


def _minutes(n=45):
    return [dict(time_utc=(OPEN+timedelta(minutes=i)).isoformat(),closed=True,
                 open=101,high=102,low=100,close=101.1,volume=1200) for i in range(n)]


def _daily():
    # Includes the Nov 27 shortened session immediately before the saved scan.
    prior=calendar().sessions_in_range("2026-05-04","2026-11-27")
    return [dict(time_utc=str(d.date())+"T05:00:00Z",closed=True,close=50+i/10)
            for i,d in enumerate(prior)]


def _adapter(history=None,*,daily=None,meta=None,webull=None,clock=lambda: ENTRY):
    from swing_market_data import SwingMarketData

    def get(name,*,symbol,session=None):
        assert name in ("history","daily")
        info=dict(source="Schwab",symbol=symbol,session=session)
        values=history if name=="history" else daily
        return Snapshot({"candles":values},{**info,**(meta or {})},clock())

    return SwingMarketData(Feed(),SimpleNamespace(client=SimpleNamespace(get=get)),webull,clock=clock)


def test_prior_weekly_closes_use_last_exchange_session_and_ignore_current_week():
    sessions=_daily()
    sessions.append(dict(time_utc="2026-11-30T05:00:00Z",closed=True,close=0.01))
    adapter=_adapter(daily=sessions,clock=lambda:CLOSE)
    assert q.weekly_trend(adapter,"NVDA",DAY)
    assert adapter.weekly_bars("NVDA",DAY).data[-1]["close"]==sessions[-2]["close"]
    del sessions[-2]
    with pytest.raises(FeedError,match="Prior weekly closes"):
        q.weekly_trend(adapter,"NVDA",DAY)


@pytest.mark.parametrize("fault", ["wrong_symbol","wrong_day","wrong_feed","stale","delay","gap","duplicate",
                                    "forming","bad_ohlc","partial_final","future_receipt","preview","malformed"])
def test_intraday_requires_complete_session_verified_on_one_venue(fault):
    rows=_minutes()
    meta={}
    if fault=="wrong_symbol":
        meta["symbol"]="AMD"
    if fault=="wrong_day":
        meta["session"]="2026-11-30"
    if fault=="wrong_feed":
        meta["source"]="Other"
    if fault=="stale":
        rows=rows[:30]
    if fault=="delay":
        meta["delay_minutes"]=15
    if fault=="gap":
        rows.pop(10)
    if fault=="duplicate":
        rows.append(rows[10])
    if fault=="forming":
        rows[-1]["forming"]=True
    if fault=="malformed":
        rows[3]=None
    if fault=="bad_ohlc":
        rows[-1]["low"]=500
    if fault=="partial_final":
        rows.pop()
    if fault=="preview":
        meta["preview"]=True
    adapter=_adapter(rows,meta=meta)
    if fault=="future_receipt":
        adapter.clock=lambda: ENTRY-timedelta(minutes=1)
    with pytest.raises(FeedError):
        adapter.bars_15m("NVDA",OPEN,q.rth_bounds(ENTRY.date())[1],ENTRY)


def test_full_webull_fallback_on_missing_schwab_minutes():
    rows=[dict(r,time=r["time_utc"]) for r in _minutes()]
    raw={"symbol":"NVDA","delay_minutes":0,"bars":rows}
    api=SimpleNamespace(data=SimpleNamespace(market_data=SimpleNamespace(get_batch_history_bar=object())))
    webull=SimpleNamespace(settings=SimpleNamespace(endpoint="api.webull.com"),
                           _client=lambda:api,_background_request=Mock(return_value=raw))
    adapter=_adapter(_minutes(40),webull=webull)
    close=q.rth_bounds(ENTRY.date())[1]
    snap=adapter.bars_15m("NVDA",OPEN,close,ENTRY)
    assert snap.meta["source"]=="Webull" and len(snap.data)==3
    assert snap.data[-1]["volume"]==18000
    assert webull._background_request.call_args.kwargs["real_time_required"] is True
    for metadata,flag in [(raw,"preview"),(rows[1],"delayed"),(rows[2],"sandbox")]:
        metadata[flag]=True
        with pytest.raises(FeedError):
            adapter.bars_15m("NVDA",OPEN,close,ENTRY)
        del metadata[flag]
    for delay in [None,15]:
        raw["delay_minutes"]=delay
        with pytest.raises(FeedError):
            adapter.bars_15m("NVDA",OPEN,close,ENTRY)


def test_real_worker_chain_and_bars_handoff_then_protective_exit(tmp_path,monkeypatch):
    now=[ENTRY]
    minutes=_minutes(47)
    adapter=_adapter(minutes,clock=lambda:now[0])

    def research_calls(schwab,webull,symbol,scan_day,trigger,mode,*,listings,now):
        assert symbol=="NVDA" and mode=="Swing" and scan_day==ENTRY.date()
        assert now()==ENTRY
        return [dict(code=SWING_CODE, contract=SWING_CODE,expiry="2027-01-15",strike=95,delta=.72,
                     symbol=symbol,standard=True,multiplier=100,source="Schwab",open_interest=100,
                     bid=8.6,ask=8.7,updated_at=ENTRY.isoformat(),received_at=ENTRY.isoformat())]

    discover=Mock(side_effect=research_calls)
    monkeypatch.setattr("swing_contracts.research_calls",discover)

    def quote(codes,accept):
        assert codes==[SWING_CODE]
        snap=dict(contract=SWING_CODE,source="Schwab",at=now[0],received_at=now[0],bid=8.8,
                  ask=9 if now[0]==ENTRY else None,ask_size=1,bid_size=1)
        assert not accept({**snap,"bid_size":0})
        assert not accept({**snap,"received_at":now[0]+timedelta(seconds=1)})
        assert not accept({**snap,"at":now[0]-timedelta(seconds=31)})
        return {SWING_CODE:snap} if accept(snap) else {}

    j=Journal(path=tmp_path/"journal.sqlite3",dsn="")
    plan=_plan()
    snapshot=dict(session=str(DAY),created=CLOSE.isoformat(),candidates=[plan])
    j.insert("frozen","DESK",q.SCAN,str(DAY),CLOSE,snapshot)
    worker=q.Worker(j,adapter,lambda key,default="":default,entry_option_quotes=quote,
                    exit_option_quotes=quote,now_fn=lambda:now[0])
    worker.poll()
    active=worker.book.items("OPEN")
    assert {p["variant"] for p in active}=={"Baseline","News filtered"}
    assert all(p["option_entry"]==9 and p["entry_book"]["source"]=="Schwab" and p["paper_only"] for p in active)
    assert q.latest_scan(j,DAY)==snapshot
    assert discover.call_count==1
    now[0]=OPEN+timedelta(minutes=61)
    minutes[:]=_minutes(60)
    minutes[-1].update(low=96,close=96)
    worker.poll()
    closed=worker.book.items("CLOSED")
    assert len(closed)==2 and all(p["exit_reason"]=="Invalidated" and p["option_pnl"]==-21.3 for p in closed)
    assert not {e for e,_ in adapter.client.calls}.intersection({"bars","chain"})


@pytest.mark.parametrize('change', [
    {'source':'Tradytics'}, {'source':'preview'}, {'bid_size':None}, {'ask_size':None},
    {'bid_size':.5}, {'ask_size':1.5}, {'stale':True}, {'delay_minutes':1},
    {'received_at':ENTRY-timedelta(seconds=1)}, {'received_at':None},
    {'adjusted':True}, {'realtime':False}, {'ask':8.5}, {'multiplier':10},
])
def test_broker_book_must_be_sized_timely_and_attributed(change):
    q0=_quotes([SWING_CODE])[SWING_CODE]
    assert not q.entry_quote_usable({**q0,**change},ENTRY,OPEN,SWING_CODE)


def test_unchanged_successful_empty_response_is_not_researched_twice(tmp_path):
    worker=_worker(tmp_path,option_quotes=_quotes)
    status,record=_entry(worker,dict(_plan(),contract_status='available',contracts={}))
    assert 'No qualifying call' in status and not record
    assert not worker.client.calls


def test_brkb_scoped_broker_expiration_chain_and_exact_ledger_call(tmp_path,monkeypatch):
    """Bind the class to its listing and retain the actual OCC series for fills."""
    from paper_engine import executable_quotes
    from schwab_feed import SchwabMarketData
    from swing_market_data import SwingMarketData
    from tradytics_feed import Feed as MarketFeed

    now=[CLOSE]
    fixed=SimpleNamespace(now=lambda tz:now[0])
    monkeypatch.setattr("contract_sources.datetime",fixed)
    monkeypatch.setattr("schwab_feed.datetime",fixed)
    padded="BRKB  270115C00095000"
    code=padded.replace(" ","")
    expiry="2027-01-15"

    def get(path,params):
        if path=="/quotes":
            assert params["symbols"]==padded
            return {padded:dict(symbol=padded,assetMainType="OPTION",realtime=True,
                     quote=dict(quoteTime=int(ENTRY.timestamp()*1000),bidPrice=9,askPrice=9.1,
                                bidSize=1,askSize=1))}
        assert params["symbol"]=="BRK.B"
        if path=="/expirationchain":
            return dict(symbol="BRK.B",expirationList=[dict(expirationDate=expiry)])
        assert path=="/chains"
        raw=dict(symbol=padded,optionRoot="BRKB",putCall="CALL",expirationDate=expiry,multiplier=100,
                 optionDeliverablesList=[dict(assetType="EQUITY",symbol="BRK.B",deliverableUnits=100)],
                 nonStandard=False,strikePrice=95,bid=8.8,ask=9,delta=.72,openInterest=400,
                 quoteTimeInLong=int(q.rth_bounds(DAY)[1].timestamp()*1000))
        return dict(status="SUCCESS",symbol="BRK.B",isDelayed=False,callExpDateMap={expiry+":46":{"95":[raw]}})

    schwab=SchwabMarketData(None)
    schwab._get=get
    store=SimpleNamespace(client=schwab,get=lambda *a,**kw:MarketFeed(schwab.get(*a,**kw)))
    adapter=SwingMarketData(Feed(),store,None,clock=lambda:now[0])
    ideas=q.option_research(adapter,"BRK.B",DAY,101,"Swing")
    assert ideas["call"]["code"]==code and ideas["call"]["symbol"]=="BRK.B"
    plan=dict(q.candidate(row("BRK.B"),"Swing",DAY),contracts=ideas,contract_status="available")
    worker=_worker(tmp_path,entry_option_quotes=lambda codes, accept:
                   executable_quotes(None, store, codes, lambda:now[0], accept=accept))
    worker.client=adapter
    now[0]=ENTRY
    outcome,record=_entry(worker,plan)
    assert outcome=="filled" and record["option_code"]==code and record["entry_book"]["source"]=="Schwab"


@pytest.mark.parametrize("mode", ["Swing", "LEAPS"])
def test_aged_out_scan_contract_never_reaches_quote_reader(tmp_path, mode):
    # The first listed contract qualified at the close but is one day too short at entry.
    prior_expiry = DAY + timedelta(days=q.OPTION_WINDOW[mode][0])
    old = dict(code=f"NVDA{prior_expiry:%y%m%d}C00095000", expiry=str(prior_expiry))
    plan = dict(q.candidate(row(), mode, DAY), contract_status="available", contracts={"call": old})
    reader = Mock(side_effect=_quotes)
    worker = _worker(tmp_path, option_quotes=reader)
    outcome, trade = _entry(worker, plan)
    assert outcome == "filled" and trade["option_code"] != old["code"]
    assert reader.call_args.args[0] == [trade["option_code"]]
    assert [name for name, _ in worker.client.calls] == ["chain"]
    assert plan["contracts"] == {"call": old}


def test_in_window_alternative_used_after_weekend_without_new_search(tmp_path):
    old = dict(code="NVDA261218C00095000", expiry="2026-12-18")
    good = dict(code=SWING_CODE, expiry="2027-01-15")
    plan = dict(_plan(), session="2026-11-27", contract_status="available",
                contracts={"call":old, "alternatives":[good]})
    reader = Mock(side_effect=_quotes)
    worker = _worker(tmp_path, option_quotes=reader)
    outcome, trade = _entry(worker,plan)
    assert outcome == "filled" and trade["option_code"] == SWING_CODE
    reader.assert_called_once_with([SWING_CODE])
    assert not worker.client.calls


@pytest.mark.parametrize("mode", ["Swing", "LEAPS"])
def test_expiration_range_is_inclusive_and_matches_issuer(mode):
    plan = dict(mode=mode, symbol="NVDA", session=str(DAY))
    lo,hi = q.OPTION_WINDOW[mode][:2]
    def call(dte):
        expiry = ENTRY.date()+timedelta(days=dte)
        return dict(code=f"NVDA{expiry:%y%m%d}C00095000", expiry=str(expiry))
    both, aged = q._entry_expirations(plan, {"call":call(lo), "alternatives":[
        call(hi), call(hi+1), dict(call(lo+1), symbol="META")]}, ENTRY.date())
    assert list(both) == [call(lo)["code"],call(hi)["code"]] and not aged
