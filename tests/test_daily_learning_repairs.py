"""Regressions from the December 7 paper worker's production-shaped observations."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from data_utils import DataError
from market_session import rth_bounds
from paper_engine import PaperLedger
from research_journal import Journal
from tradytics_feed import Feed, Snapshot
from v3_daily import paper_daily
from webull_feed import WebullFeedStore

DAY = "2026-12-07"
OPEN, CLOSE = rth_bounds(DAY)
MINUTE = timedelta(minutes=1)


def test_futures_bars_without_delay_metadata_use_current_exact_contract_snapshot(monkeypatch):
    now = OPEN + 65 * MINUTE + timedelta(seconds=5)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr("webull_feed.datetime", Clock)
    class Adapter:
        data = SimpleNamespace(futures_market_data=SimpleNamespace(
            get_futures_history_bars="bars", get_futures_snapshot="snapshot"))
        def request(self, label, method, budget, **params):
            assert params["symbols"] == "ESZ6"
            if method == "bars":
                return [{"symbol":"ESZ6", "instrument_id":"470001588", "result":[{
                    "time":(now.replace(second=0)-MINUTE).isoformat(),
                    "open":"7225", "high":"7227", "low":"7224", "close":"7226", "volume":"120"}]}]
            assert method == "snapshot"
            return [{"symbol":"ESZ6", "delay_minutes":0, "price":"7226", "quote_time":int(now.timestamp()*1000)}]
    store = SimpleNamespace(_client=Adapter, _futures_contracts={("ES",DAY):"ESZ6"}, budget=None,
                            settings=SimpleNamespace(endpoint="api.webull.com"))
    result = WebullFeedStore._read_futures(store,("ES",DAY))["ES",DAY]
    assert result.meta["delay_minutes"] == 0
    assert result.data["points"][0]["close"] == 7226
    assert result.data["points"][0]["delta"] is None


def test_paper_review_saves_rejected_setup_outcomes_without_v3_scans(tmp_path, monkeypatch):
    monkeypatch.setenv("QD_V3_RECORD", "false")
    monkeypatch.setenv("QD_V3_OPENAI", "false")
    monkeypatch.setenv("QD_V3_ML", "false")
    journal = Journal(tmp_path/"paper.sqlite", dsn="")
    PaperLedger(journal).start(OPEN)
    at = OPEN + 60*MINUTE
    stage = dict(setup="Breakout close", status="WAIT", direction=1, entry=100,
                 stop=99, target=101, hold=2, score=75, entry_bar=at.isoformat())
    for i, high in ((0,100.5),(1,101.1),(2,101.2)):
        observed = at + i*MINUTE
        payload = dict(source="Schwab", bar_at=observed.isoformat(),
                       observed_bar=dict(open=100,high=high,low=99.5,close=100),
                       families={"original":"setup rejected"},stages={"original":stage} if i==0 else {},
                       original_reasons=["Directional options flow not confirmed"], scan_grants=["monitor","paper"])
        journal.insert(f"scan:{i}","SPY","paper_scan_event",DAY,observed,payload)
    permissions = {"monitor":["SPY"],"paper":["SPY"],"history":[],"ml":[],"ai":[]}
    paper_daily(journal,CLOSE+16*MINUTE,permissions=permissions)
    paper_daily(journal,CLOSE+17*MINUTE,permissions=permissions)
    saved = journal.records("SPY","paper_learning_review",scope=DAY)
    assert len(saved) == 1
    report = saved[0]["payload"]
    assert report["scan_count"] == 3
    assert report["outcomes"]["target_first"] == 1
    assert report["option_profitability"] == "unverified"
    assert report["learning"]["status"] == "disabled"
    assert not journal.records("DESK","v3_training")


def test_pick_pair_waits_for_pending_schwab_minute_instead_of_returning_old_cache(monkeypatch):
    from paper_abc_scheduler import _pick_pair
    from terminal_views import Desk, read_price
    from schwab_feed import normalize_quote
    now = OPEN + 65*MINUTE + timedelta(seconds=5)
    def candle(at):
        return dict(time_utc=at.isoformat(),open=7220,high=7221,low=7219,close=7220,volume=None,vwap=None)
    bars = [candle(OPEN+i*MINUTE) for i in range(64)]
    quote = {"$SPX":{"symbol":"$SPX","assetMainType":"INDEX","realtime":True,
                     "quote":{"lastPrice":7220,"tradeTime":int(now.timestamp()*1000)}}}
    class Store:
        def get(self, name, **kwargs):
            return Feed(normalize_quote(quote,now)) if name=="quote" else Feed(
                Snapshot({"candles":list(bars)}, {"source":"Schwab","symbol":"SPX"},now),loading=len(bars)==64)
    ctx=Desk("SPX",now,None,False,False,0,True,"Schwab",schwab_store=Store())
    pauses=[]
    def finish_refresh(delay):
        pauses.append(delay)
        bars.append(candle(OPEN+64*MINUTE))
    selected, read, attempts = _pick_pair(ctx,"Schwab",lambda:now,pause=finish_refresh)
    assert read["minute_close"] == OPEN+65*MINUTE
    assert pauses


def test_replay_backfill_labels_frozen_setup_without_replacing_its_recorded_inputs():
    from paper_evidence import setup_review
    at = OPEN + 60*MINUTE
    stage = dict(setup="Breakout close", status="WAIT", direction=1, entry=100,
                 stop=99, target=101, hold=2, score=75, entry_bar=at.isoformat())
    scan = (at,dict(source="Schwab",families={"original":"setup rejected"},stages={"original":stage}))
    bars = [dict(time_utc=(at+i*MINUTE).isoformat(),open=100,high=101.1,low=99.5,close=101)
            for i in range(2)]
    rows = setup_review([scan], future_bars={"Schwab":bars})
    assert rows[0]["underlying_path"] == "target_first"
    assert rows[0]["score"] == 75 and rows[0]["state"] == "WAIT"
    assert setup_review([scan],future_bars={"Webull":bars})[0]["underlying_path"] == "insufficient coverage"
    both = [{**bars[0],"low":98.5}]
    assert setup_review([scan],future_bars={"Schwab":both})[0]["underlying_path"] == "ambiguous"


def test_trade_plan_displays_saved_price_replay_even_without_movement_training(tmp_path):
    from streamlit.testing.v1 import AppTest
    journal=Journal(tmp_path/"visible.sqlite",dsn="")
    report=dict(symbol="SPY",session=DAY,scan_count=3,setups=[{}],outcomes={"target_first":1},
                metric="Frozen setup price barriers only.",learning={"status":"collecting","reason":"Needs prospective sessions."},
                opportunity_windows=[])
    journal.insert("saved","SPY","paper_learning_review",DAY,CLOSE+16*MINUTE,report)
    app=AppTest.from_string(f'''
from datetime import datetime
from types import SimpleNamespace
from research_journal import Journal
from v3_views import trade_learning_evidence
trade_learning_evidence(SimpleNamespace(preview=False,ticker="SPY",now=datetime.fromisoformat({(CLOSE+20*MINUTE).isoformat()!r}),
                                       journal=Journal({str(journal.path)!r},dsn="")))
''').run()
    assert not app.exception
    copy=" ".join(x.value for x in [*app.markdown,*app.caption])
    assert "3 saved scans" in copy and "Learning: collecting" in copy


def test_standalone_scan_preserves_explicit_ml_grant_in_paper_plan(tmp_path, monkeypatch):
    import paper_abc_scheduler as schedule
    from paper_watchlist import PaperWatchlist, VerifiedWatchlist
    from unittest.mock import Mock
    journal=Journal(tmp_path/"grants.sqlite",dsn="")
    now=OPEN+90*MINUTE
    watch=PaperWatchlist(journal,None,ticking=lambda:0)
    grants={k:("SPY",) for k in ("monitor","paper","history","ml")}
    watch.snapshot=VerifiedWatchlist(0,grants,"a"*40,object())
    monkeypatch.setattr(schedule,"monitor_dte",lambda *args:0)
    monkeypatch.setattr(schedule,"_pick_pair",lambda ctx,*args:(ctx,{},[]))
    monkeypatch.setattr(schedule,"read_workspace",lambda *args,**kwargs:{})
    monkeypatch.setattr(schedule,"build_decision",lambda ctx,*args,**kwargs:({"symbol":"SPY","status":"WAIT","demo":False},))
    captured=[]
    def process(j,ctx,read,**kwargs):
        captured.extend(ctx.monitor_features)
        return dict(kwargs['plan'])
    monkeypatch.setattr("monitor_engine.process_paper_scan",process)
    monkeypatch.setattr("v3_movement.record",lambda *args,**kwargs:None)
    monkeypatch.setattr("kli_worker.record_scan",lambda *args,**kwargs:None)
    schedule.scan_plans(None,None,None,None,now_fn=lambda:now,review_journal=journal,watchlist=watch)
    assert "ml" in captured


def test_spx_daily_probe_keeps_working_prices_separate_from_denied_footprint(tmp_path, monkeypatch):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED", "true")
    from tradytics_feed import FeedError
    journal=Journal(tmp_path/"spx.sqlite",dsn="")
    payload=dict(source="Schwab",bar_at=(CLOSE-MINUTE).isoformat(),
                 observed_bar=dict(open=7220,high=7221,low=7219,close=7220),families={},stages={})
    journal.insert("scan","SPX","paper_scan_event",DAY,CLOSE-MINUTE,payload)
    class Provider:
        def _read_futures(self,key):
            return {key:Snapshot({"contract":key[0]+"Z6","points":[{"time":CLOSE.isoformat(),"close":7220}]},
                                 {"symbol":key[0]+"Z6","delay_minutes":0},CLOSE+16*MINUTE)}
        def _read_futures_footprint(self,key):
            return {key:FeedError("FOOTPRINT ACCESS DENIED","Private upstream diagnostic")}
    paper_daily(journal,CLOSE+16*MINUTE,permissions={"paper":["SPX"]},webull=Provider())
    result=journal.records("SPX","paper_futures_health",scope=DAY)
    assert len(result)==1
    es=result[0]["payload"]["ES"]
    assert es["price"]=="verified" and es["footprint"]=="access denied"
    assert "Private upstream" not in str(result)


def test_kli_review_accepts_missing_precision_after_observing_zones_without_entries():
    from kli_review import review
    rows=[]
    for i in range(8):
        at=OPEN+(60+i)*MINUTE
        rows.append(dict(origin=(at+timedelta(seconds=10)).isoformat(),payload=dict(
            symbol="QQQ",session=DAY,source="Schwab",scope="0DTE",bar_at=at.isoformat(),status="WAIT",
            direction=1,price=100,atr=2,zone={"price":100,"low":99,"high":101},
            ohlcv=dict(open=100,high=100.2,low=99.8,close=100))))
    report,_=review(rows,[],"QQQ",DAY)
    assert report["near_zone_half_atr_price_events"]["eligible"] > 0
    assert report["near_zone_half_atr_price_events"]["precision"] is None


def test_multi_request_futures_read_obeys_shared_request_pacing(monkeypatch):
    from rate_control import RequestBudget
    ticking=[0.]
    monkeypatch.setattr("webull_feed.time.sleep",lambda seconds:ticking.__setitem__(0,ticking[0]+seconds))
    now=OPEN+90*MINUTE
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None): return now
    monkeypatch.setattr("webull_feed.datetime",Clock)
    class Adapter:
        data=SimpleNamespace(instrument=SimpleNamespace(get_futures_instrument="instruments"),
            futures_market_data=SimpleNamespace(get_futures_history_bars="bars"))
        def request(self,label,method,limiter,**params):
            limiter.acquire(reserve=params.pop("budget_reserve",0))
            if method=="instruments":
                return [{"symbol":"ESZ6","code":"ES","status":"OC","last_trading_date":"2026-12-18"}]
            return {"symbol":"ESZ6","delay_minutes":0,"result":[dict(time=(now-MINUTE).isoformat(),
                    open=7220,high=7221,low=7219,close=7220,volume=100)]}
    store=SimpleNamespace(_client=Adapter,_futures_contracts={},budget=RequestBudget(45,clock=lambda:ticking[0]),
                          settings=SimpleNamespace(endpoint="api.webull.com",max_requests=45))
    result=WebullFeedStore._read_futures(store,("ES",DAY))["ES",DAY]
    assert result.data["points"][0]["close"] == 7220
    assert ticking[0]>=1.05


def test_repaired_report_can_recover_an_abandoned_legacy_report_lease(tmp_path,monkeypatch):
    from test_v3 import fake_records, DAY as session, CLOSE as closed
    from v3_feedback import claim_stage
    monkeypatch.setenv("QD_V3_ML","false")
    journal=Journal(tmp_path/"legacy-lease.sqlite",dsn="")
    for r in fake_records(6):
        journal.insert(r['id'],"SPY","v3_scan",str(session),r['origin'],r['payload'])
    assert claim_stage(journal,session,"report",closed+15*MINUTE)
    paper_daily(journal,closed+16*MINUTE,permissions={"history":["SPY"]})
    assert journal.records("DESK","v3_report",scope=str(session))


def test_failed_report_releases_its_own_lease_for_the_next_attempt(tmp_path,monkeypatch):
    import rank_research
    from test_v3 import fake_records, DAY as session, CLOSE as closed
    monkeypatch.setenv("QD_V3_ML","false")
    journal=Journal(tmp_path/"retry.sqlite",dsn="")
    for r in fake_records(6):
        journal.insert(r['id'],"SPY","v3_scan",str(session),r['origin'],r['payload'])
    original=rank_research.end_of_day
    def failed(*args,**kwargs): raise RuntimeError("fixture failure")
    monkeypatch.setattr(rank_research,"end_of_day",failed)
    with pytest.raises(RuntimeError,match="fixture failure"):
        paper_daily(journal,closed+16*MINUTE,permissions={"history":["SPY"]})
    monkeypatch.setattr(rank_research,"end_of_day",original)
    paper_daily(journal,closed+17*MINUTE,permissions={"history":["SPY"]})
    assert journal.records("DESK","v3_report",scope=str(session))
