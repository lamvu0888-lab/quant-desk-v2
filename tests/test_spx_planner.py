"""Paper planning route, not the order path. Price fixtures below are deliberately synthetic."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from data_utils import BudgetPause
from gemini_advisor import openai_schema
from gemini_sessions import FIVE, overnight_context, prior_cash_reference, session_context
from gemini_strategy import ScenarioMonitor
from market_session import ET, calendar, rth_bounds
from paper_abc_scheduler import _pick_pair
from research_journal import Journal
from terminal_views import Desk
from tradytics_feed import Feed, FeedError, Snapshot

AT = datetime(2026,12,3,14,20,5,tzinfo=timezone.utc)
MIN = timedelta(minutes=1)


def rows(start, n, step, base=100):
    return [dict(time_utc=(start+i*step).isoformat(), open=base, high=base+3, low=base-2, close=base+1,
                 closed=True, volume=None, vwap=None) for i in range(n)]


class Webull:
    settings = SimpleNamespace(endpoint="api.webull.com", quote_max_age=15)
    def __init__(self, *, es_delay=0, cash_delay=0, missing_cash=0, missing_es=0, wrong_es=False):
        self.es_delay, self.cash_delay = es_delay, cash_delay
        self.missing_cash, self.missing_es, self.wrong_es = missing_cash, missing_es, wrong_es
        self.calls = []
        self.client = Mock()
    def _client(self):
        return self.client
    def _option_request(self, label, method, **p):
        self.calls.append((label,p))
        if "code" in p:
            return [{"code":p["code"],"symbol":p["code"]+"Z6","status":"OC","last_trading_date":"2026-12-18"}]
        start = datetime.fromtimestamp(p["start_time"]/1000, timezone.utc)
        end = datetime.fromtimestamp(p["end_time"]/1000, timezone.utc)
        n = (end-start)//FIVE
        if label == "Session history":
            assert p["category"] == "US_INDEX" and p["symbols"] == ["SPX"] and p["trading_sessions"] == "RTH"
            sym, base, delay, missing = "SPX",100,self.cash_delay,self.missing_cash
        else:
            assert p["category"] == "US_FUTURES" and p["real_time_required"] is True
            sym = p["symbols"]
            es = sym.startswith("ES")
            delay, missing, base = self.es_delay if es else 0, self.missing_es if es else 0, 900
            if es and self.wrong_es:
                sym = "MESZ6"
        data = [dict(time=r["time_utc"],open=str(r["open"]),high=str(r["high"]),low=str(r["low"]),close=str(r["close"]))
                for r in rows(start,n-missing,FIVE,base)]
        return {"result":[{"symbol":sym,"delay_minutes":delay,"result":list(reversed(data))}]}


def schwab_feed(rows_, day, *, error=None, symbol="SPX", session=None):
    return Feed(Snapshot({"candles":rows_},dict(symbol=symbol,source="Schwab",
                     session=session),day),error)


@pytest.mark.parametrize("day", [1,2,3])
def test_prior_cash_session_accepted_without_futures_or_mixed_levels(day):
    now = AT.replace(day=day)
    web = Webull()
    ctx, levels = session_context("SPX",now,web,None)
    assert ctx["RTH"]["coverage"] == "complete" and ctx["RTH"]["bars"] == 78
    assert set(levels.values()) == {100,103,98,101}
    assert [p["symbols"] for _,p in web.calls] == [["SPX"]]


@pytest.mark.parametrize("kwargs,used", [({},"ES"),({"es_delay":15},"MES"),({"es_delay":None},"MES"),
                                         ({"missing_es":1},"MES"),({"wrong_es":True},"MES")])
def test_exact_overnight_cme_context_and_mes_fallback(kwargs,used):
    web = Webull(**kwargs)
    ref = overnight_context(AT,web)
    assert ref["reference_only"] and ref["root"] == used and ref["bars"] == ref["expected"] == 184
    assert ref["ticker"] == used+"Z6" and ref["high"] == 903
    assert datetime.fromisoformat(ref["end"]).astimezone(ET).strftime("%H:%M:%S") == "09:20:00"
    assert [p["code"] for _,p in web.calls if "code" in p] == (["ES"] if used == "ES" else ["ES","MES"])


def test_budget_pause_stops_without_second_attempt_or_cash_price():
    web = Webull()
    web._option_request = Mock(side_effect=BudgetPause(10))
    ref = overnight_context(AT,web)
    assert ref["coverage"] == "unavailable" and "close" not in ref and web._option_request.call_count == 1


def test_late_cash_response_before_open_recovers_without_duplicate_job(tmp_path):
    day = AT.astimezone(ET).date()
    prior = calendar().previous_session(str(day)).date()
    op,cl = rth_bounds(prior)
    schwab = Mock()
    cash = rows(op,390,MIN)
    def stream(kind, **p):
        return schwab_feed(cash if kind=="history" else [], AT,
                           session=str(prior) if kind=="history" else None)
    schwab.get.side_effect = lambda kind, **p: Feed(loading=True)
    journal = Journal(tmp_path/"abc.sqlite", dsn="")
    monitor = ScenarioMonitor(journal,clock=lambda:AT,webull=None,schwab=schwab)
    # Future-only values before/after plan clock may NEVER become eligible cash anchors.
    ref = dict(coverage="complete", end=AT.isoformat(), observed_at=(AT+2*MIN).isoformat(),high=901)
    monitor._latest_future = (str(day), ref)
    journal.insert("future","SPX","abc_futures_reference",str(day), AT, ref)
    assert monitor.draft("SPX", str(day), AT) is None
    wait, = journal.records("SPX","abc_plan_gate",scope=str(day))
    assert wait["payload"]["coverage"]["Schwab M1"]["bars"] == 0
    assert wait["payload"]["distinct_cash_levels"] == 0
    schwab.get.side_effect = stream
    ready = monitor.draft("SPX",str(day),AT+MIN)
    assert ready["state"] == "queued" and ready["input"]["session"] == str(day)
    assert "Overnight futures reference" not in ready["input"]["sessions"]
    schema = openai_schema("plan",ready["input"])
    enum = schema["properties"]["legs"]["properties"]["A"]["properties"]["trigger"]["enum"]
    assert set(enum) == {"none","RTH open","RTH high","RTH low","RTH close"}
    assert set(ready["input"]["levels"].values()) == {100,101,103,98}
    monitor.draft("SPX",str(day),AT+2*MIN)
    with journal.connection() as db:
        assert db.execute("SELECT count(*) FROM qd_gemini_job").fetchone() == (1,)
    monitor.close()


def test_provisional_daily_coverage_gate_and_cash_only_ui(tmp_path):
    day = AT.astimezone(ET).date()
    prior = calendar().previous_session(str(day)).date()
    op,cl = rth_bounds(prior)
    schwab = Mock()
    def stream(name, **p):
        return (schwab_feed(rows(op,1,MIN,300),AT) if name=="daily" else
                schwab_feed(rows(op,389,MIN),AT,session=str(prior)))
    schwab.get.side_effect = stream
    journal = Journal(tmp_path/"gates.sqlite", dsn="")
    monitor = ScenarioMonitor(journal,clock=lambda:AT,webull=Webull(missing_cash=1),schwab=schwab)
    monitor.draft("SPX",str(day),AT)
    monitor.draft("SPX",str(day),AT+MIN)
    gate, = journal.records("SPX","abc_plan_gate",scope=str(day))
    assert gate["payload"]["coverage"]["Schwab M1"]["bars"] == 389
    assert gate["payload"]["coverage"]["Webull M5"]["bars"] == 77
    assert gate["payload"]["cash_reference"]["high"] == 303 and gate["payload"]["cash_reference"]["reference_only"]
    assert not journal.records("SPX","candidate")
    with journal.connection() as db:
        assert not monitor.jobs.session_plan(db,"SPX",str(day))
    ref=overnight_context(AT,Webull())
    journal.insert("ref","SPX","abc_futures_reference",str(day),AT,ref)
    app=AppTest.from_string("import streamlit as st\nfrom gemini_views import scenario_panel\nscenario_panel(st.session_state.ctx)")
    app.session_state["ctx"]=SimpleNamespace(preview=False,ticker="SPX",session=day,now=AT,journal=journal)
    app.run()
    assert not app.exception
    copy=" ".join(x.value for x in app.caption)
    assert "No published plan" in copy and "389/390" in copy and "77/78" in copy
    assert "A: watch above prior high 303.00" in copy and "not SPX prices" in copy and "903.00" in copy
    monitor.close()


@pytest.mark.parametrize("kind",["wrong-day","wrong-symbol","forming","error","future"])
def test_reject_invalid_daily_watch(kind):
    before=calendar().previous_session(str(AT.date())).date()
    op, cl=rth_bounds(before)
    bars=rows(op,1,MIN)
    sym="SPX"
    if kind=="wrong-day": bars=rows(op-timedelta(days=1),1,MIN)
    if kind=="wrong-symbol": sym="SPY"
    if kind=="forming": bars[0]["forming"]=True
    if kind=="future": bars=rows(AT+MIN,1,MIN)
    feed=schwab_feed(bars,AT,symbol=sym,error=FeedError("error","private") if kind=="error" else None)
    broker=Mock();broker.get.return_value=feed
    assert prior_cash_reference(broker,"SPX",before,AT) is None


RTH=AT.replace(hour=16,minute=0,second=10)
def pair(now, lag=0):
    start=now.replace(second=0)-10*MIN
    r=rows(start,10,MIN)
    return {"quote": Feed(Snapshot(dict(last_price=101,price_time_utc=(now-timedelta(seconds=lag)).isoformat()),
                                  {"symbol":"SPX"},now)),
            "history":Feed(Snapshot(dict(candles=r,delay_minutes=0,last_bar_utc=r[-1]["time_utc"]),
                                    {"symbol":"SPX"},now))}


def test_fresh_but_not_aligned_schwab_falls_back_to_exact_webull_pair():
    store=Mock()
    bars=pair(RTH)["history"]
    def get(kind, **params):
        return (Feed(Snapshot(dict(realtime=True, price_at=(RTH-timedelta(seconds=25)).isoformat(),
                    price=101),{"symbol":"SPX"},RTH)) if kind=="quote" else bars)
    store.get.side_effect=get
    web=Webull();web.prices=Mock(return_value={"SPX":pair(RTH)})
    ctx=Desk("SPX",RTH,None,False,False,0,True,"Schwab",webull_store=web,schwab_store=store)
    chosen,prices,attempts=_pick_pair(ctx,"Auto",lambda:RTH,pause=lambda _:None)
    assert chosen.price_provider == "Webull" and chosen.webull_prices["history"] is prices["bars"]
    assert "setup candle close" in " ".join(attempts[0]["reasons"]) and not attempts[-1]["reasons"]
    web.prices.assert_called_once_with(["SPX"])


def test_bounded_retry_rebuilds_desk_uses_post_refresh_time_and_never_weakens_gates():
    late=RTH+timedelta(seconds=2)
    web=Webull(); current=[RTH]; data=[pair(RTH,lag=65)]
    web.prices=lambda syms:{"SPX":data[0]}
    ctx=Desk("SPX",RTH,None,False,False,0,True,"Webull",webull_store=web,webull_prices=data[0])
    def change(_):
        current[0]=late
        data[0]=pair(late)
    chosen,prices,attempts=_pick_pair(ctx,"Webull",lambda:current[0],pause=change)
    assert chosen is not ctx and chosen.now == late and not attempts[-1]["reasons"]
    assert ctx.now == RTH and not ctx.webull_quality["quote_ready"]
    bad=pair(RTH,lag=65)
    ctx.webull_prices=bad
    web.prices=Mock(return_value={"SPX":bad})
    sleep=Mock()
    _,_,attempts=_pick_pair(ctx,"Webull",lambda:RTH,pause=sleep)
    assert sleep.call_count == 3 and len(attempts) == 1 and attempts[0]["reasons"]


def test_unsupported_primary_exception_attempts_next_provider_without_disclosing_it():
    web=Webull(); web.prices=Mock(return_value={"SPX":pair(RTH)})
    primary=Mock(); primary.get.side_effect=RuntimeError("private upstream text")
    ctx=Desk("SPX",RTH,None,False,False,0,True,"Schwab",webull_store=web,schwab_store=primary)
    chosen,_,checks=_pick_pair(ctx,"Auto",lambda:RTH,pause=lambda _:None)
    assert chosen.price_provider == "Webull"
    assert "private" not in str(checks) and checks[0]["reasons"] == ["Cash price inputs could not be read."]

def test_late_futures_request_never_blocks_confirmed_cash_queue(tmp_path, monkeypatch):
    from threading import Event
    started, release = Event(), Event()
    web=Webull(); journal=Journal(tmp_path/"independent.sqlite", dsn="")
    monitor=ScenarioMonitor(journal,clock=lambda:AT,webull=web)
    day=str(AT.date())
    def slow(now, store, **kwargs):
        started.set()
        assert release.wait(4)
        return {"end":now.isoformat(),"coverage":"complete","ticker":"ESZ6",
                "source":"Webull futures","reference_only":True,"high":900}
    monkeypatch.setattr("gemini_strategy.overnight_context",slow)
    try:
        monitor.premarket(["SPX"],AT)
        assert started.wait(1)
        monitor.pending["SPX"].result(timeout=2)
        with journal.connection() as db:
            job=monitor.jobs.session_plan(db,"SPX",day)
        assert job["state"]=="queued" and "Overnight futures reference" not in job["input"]["sessions"]
        assert 900 not in job["input"]["levels"].values()
    finally:
        release.set()
        monitor.close()
    assert journal.records("SPX","abc_futures_reference",scope=day)[0]["payload"]["high"] == 900


def test_short_prior_cash_session_and_closed_deadline(tmp_path):
    early=AT.replace(month=11,day=30)  # Previous session was the shortened Friday, November 27.
    web=Webull()
    ctx,levels=session_context("SPX",early,web,None)
    assert ctx["RTH"]["bars"] == ctx["RTH"]["expected"] == 42
    journal=Journal(tmp_path/"late.sqlite", dsn="")
    monitor=ScenarioMonitor(journal,clock=lambda:rth_bounds(early.date())[0],webull=web)
    assert monitor.draft("SPX",str(early.date()),early) is None
    rows_=journal.records("SPX","abc_plan_gate",scope=str(early.date()))
    assert len(rows_) == 1 and "closed before" in rows_[0]["payload"]["reason"]
    with journal.connection() as db:
        assert db.execute("SELECT count(*) FROM qd_gemini_job").fetchone() == (0,)
    monitor.close()


def test_conflicting_duplicate_bar_cannot_certify_cash_coverage():
    from gemini_sessions import summarize
    start=AT.replace(minute=0,second=0)
    series=rows(start,3,FIVE)
    conflict=dict(series[1],high=999)
    out=summarize([*series, conflict],start,start+3*FIVE,FIVE)
    assert out["bars"] == 2 and out["high"] != 999


def test_same_open_low_close_high_uses_real_prior_opening_range(tmp_path):
    prior = calendar().previous_session(str(AT.date())).date()
    op, cl = rth_bounds(prior)
    bars = rows(op, (cl-op)//MIN, MIN)
    bars[0].update(open=98)
    bars[-1].update(high=110, close=110)
    broker = Mock()
    broker.get.return_value = schwab_feed(bars, AT, session=str(prior))
    j = Journal(tmp_path/"prior.sqlite", dsn="")
    monitor = ScenarioMonitor(j, clock=lambda: AT, webull=None, schwab=broker)
    try:
        queued = monitor.draft("SPX", str(AT.date()), AT)
        assert queued["state"] == "queued"
        snap = queued["input"]
        assert snap["spot"] == 110 and snap["source"] == "Schwab"
        assert snap["levels"] == {"RTH open":98, "RTH low":98, "RTH high":110, "RTH close":110,
                                  "Prior 15m high":103, "Prior 15m close":101}
        assert "Prior 15m high" in openai_schema("plan", snap)["properties"]["legs"]["properties"]["A"]["properties"]["trigger"]["enum"]
        assert len(session_context("SPX", AT+30*MIN, None, broker)[1]) == 4
    finally:
        monitor.close()


def test_no_synthetic_prices_from_two_price_or_incomplete_history():
    prior = calendar().previous_session(str(AT.date())).date()
    op, cl = rth_bounds(prior)
    bars = rows(op, (cl-op)//MIN, MIN)
    for bar in bars:
        bar.update(open=98,close=103)
    broker = Mock()
    broker.get.return_value = schwab_feed(bars, AT, session=str(prior))
    assert len(set(session_context("SPX", AT, None, broker)[1].values())) == 2
    bars[14].update(close=101)
    bars.pop()
    assert session_context("SPX", AT, None, broker)[1] == {}
