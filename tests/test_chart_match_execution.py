"""Offline chart scan -> exact-series ranking -> independent paper fill and exit.

Synthetic candles, levels and quotes drive the real contract simulation.
No strategy status, ranked winner, reservation or execution is injected.
"""
from datetime import date, timedelta
import json
from functools import cached_property
from threading import Event

from math import sin
import pytest

import chart_match_strategy as strategy
import contract_recommendation
import paper_engine as engine
from market_session import rth_bounds
from paper_scan_health import worker_status
from research_journal import Journal
from tests import test_standalone_fill_replay as fixture
from tests.test_chart_match_paper import DAY, chart_bars

NOW = rth_bounds(DAY)[0]+timedelta(minutes=60,seconds=3)


def run(tmp_path, monkeypatch, symbol="SPY", fault=None, side=1):
    book = Journal(tmp_path/"replay.sqlite",dsn="")
    bars = chart_bars(book,symbol,days=2 if fault=="history" else 3)
    # The early portion fixes the matched price shapes. Vary the independent,
    # later part of each prior day to exercise both outcomes of the cost gate.
    with book.connection() as db:
        for ident,raw in db.execute("SELECT id,payload FROM qd25_observation").fetchall():
            obj=json.loads(raw)
            for i,b in enumerate(obj["bars"]):
                if i>=105:
                    amplitude=.04 if fault=="cost" else .62
                    price=101.64+amplitude*sin((i-105)*.31)
                    b.update(open=price,high=price+.01,low=price-.01,close=price)
            db.execute("UPDATE qd25_observation SET payload=? WHERE id=?",(json.dumps(obj),ident))
    if side<0:
        def reflect(rows):
            for b in rows:
                b.update(open=201-b["open"],close=201-b["close"],high=201-b["low"],low=201-b["high"])
        reflect(bars)
        with book.connection() as db:
            for ident,raw in db.execute("SELECT id,payload FROM qd25_observation").fetchall():
                body = json.loads(raw)
                reflect(body["bars"])
                db.execute("UPDATE qd25_observation SET payload=? WHERE id=?",(json.dumps(body),ident))
    for bar in bars:
        bar.update(volume=2000,vwap=bar["close"])
    inputs = fixture.synthetic_inputs()
    inputs.update(candles=bars,now=NOW,session=date.fromisoformat(DAY),expiry=DAY,
                  spot=bars[-1]["close"],levels=[],quote_at=NOW.isoformat())
    monkeypatch.setattr(fixture,"synthetic_inputs",lambda:inputs)
    workers = []
    ready = Event()
    scan = fixture.scheduler.scan_plans

    def instrument(*args,**kwargs):
        scan(*args,entry_ready=ready,**kwargs)

    # The shared near-money fixture disables forecasts. Restore the production
    # path model for this independent, risk-adjusted strategy.
    paths = contract_recommendation._market_paths

    def start_worker(*args, **kwargs):
        worker = engine.PaperWorker(*args,**kwargs)
        workers.append(worker)
        monkeypatch.setattr(contract_recommendation,"_market_paths",paths)
        refresh = worker.webull.prices
        request = worker.webull._option_request

        def new_prices(symbols):
            data = refresh(symbols)
            at = worker.get_now()
            if at>NOW and fault!="stale_fill":
                for sym,item in data.items():
                    item["quote"] = fixture.feed(dict(last_price=inputs["spot"],price_time_utc=at.isoformat()),
                                                  at,symbol=sym,source="Webull")
            return data

        def new_book(*args,**kwargs):
            result = request(*args,**kwargs)
            for r in result:
                r["quote_time"] = worker.get_now().isoformat()
                if fault=="unsized":
                    r["ask_size"] = None
            return result

        class FillDesk(engine.Desk):
            def quote(self):
                q = super().quote()
                if fault!="stale_fill":
                    q.update(price_at=self.now.isoformat())
                return q

            @cached_property
            def schwab_quote(self):
                return fixture.feed(self.quote(),self.now,symbol=symbol,source="Schwab")

        monkeypatch.setattr(engine,"Desk",FillDesk)
        worker.webull.prices = new_prices
        worker.webull._option_request = new_book
        if fault=="halt":
            with book.connection() as db:
                worker.ledger.set_meta(db,engine.LOSS_KEYS[strategy.NAME],DAY)
        return worker

    monkeypatch.setattr(fixture.scheduler,"scan_plans",instrument)
    monkeypatch.setattr(fixture,"PaperWorker",start_worker)
    monkeypatch.setenv("QD_CHART_MATCH_PAPER_ENTRIES","false" if fault=="paused" else "true")
    trades, quotes, journal = fixture.replay(tmp_path,monkeypatch,symbol,engine.BASELINE,fault=fault,
                                             finish_window=fault in ("wide_quote","unsized","stale_fill"))
    return [t for t in trades if t["track"]==strategy.NAME], workers[0], journal, quotes, ready


@pytest.mark.parametrize("side",[-1,1])
@pytest.mark.parametrize("symbol",["SPY","QQQ","SPX"])
def test_confirm_rank_buy_and_sell_even_if_later_paused(tmp_path,monkeypatch,symbol,side):
    rows, worker, journal, requested, ready = run(tmp_path,monkeypatch,symbol,side=side)
    scan = journal.records(symbol,"paper_scan_event")[0]["payload"]
    assert rows, (scan.get("chart_match_reasons"),scan.get("chart_match_review"),scan.get("families"))
    row, = rows
    assert row["state"]=="OPEN", (row["reason"],row.get("last_fill_cash"),row.get("plan"))
    assert ready.is_set() and row["id"] == scan["refs"]["chart_match"]
    assert row["contract"] in requested and row["contract"].startswith("SPXW" if symbol=="SPX" else symbol)
    assert row["plan"]["direction"]==side
    assert row["contract"][-9]==("C" if side>0 else "P")
    assert row["entry_ask"] == row["plan"]["contract_recommendation"]["selected"]["ask"]
    assert row["plan"]["score"]>=60 and 1<=row["qty"]<=2 and 0<row["cost"]
    assert 0<row["estimated_risk"] and row["premium_stop_bid"] == engine.stop_bid(row["entry_ask"])
    assert row["plan"]["chart_match"]["status"]=="CONFIRMED"
    assert worker_status(journal,symbol,worker.get_now())["families"]["chart_match"]["phase"]=="filled"
    monkeypatch.setenv("QD_CHART_MATCH_PAPER_ENTRIES","false")
    worker.get_now = lambda:NOW+timedelta(minutes=17)
    worker.poll()
    with journal.connection() as db:
        saved, = [r for r in worker.ledger.rows(db) if r["track"]==strategy.NAME]
    assert saved["state"]=="CLOSED" and saved["reason"]=="TIME LIMIT"
    assert sum(f["qty"] for f in saved["fills"])==row["qty"]
    assert all(f["bid"]>0 and f["received_at"] for f in saved["fills"])
    assert not journal.records(symbol,"paper_management")


@pytest.mark.parametrize("fault",["wide_quote","unsized","stale_fill","paused","history","halt","stale_watchlist","stale_cash","cost"])
def test_invalid_evidence_cannot_fill(tmp_path,monkeypatch,fault):
    rows, _, journal, _, _ = run(tmp_path,monkeypatch,fault=fault)
    if fault == "halt":
        assert rows and rows[0]["state"] == "OPEN"
    elif fault in ("wide_quote","unsized","stale_fill"):
        assert len(rows)==1 and rows[0]["state"]=="SKIPPED"
    else:
        assert not rows and not journal.records("SPY","chart_match_entry")
        if fault=="cost":
            scan=journal.records("SPY","paper_scan_event")[0]["payload"]
            assert scan["chart_match_review"]["status"]=="CONFIRMED"
            assert "nonpositive" in scan["chart_match_reasons"][0]


def test_separate_debit_and_contract_limits():
    risk = engine.SessionRisk()
    assert risk.buying_power(strategy.NAME)==(None,2)
    risk.debit[strategy.NAME]=2500
    risk.contracts[strategy.NAME]=1
    assert risk.buying_power(strategy.NAME)==(None,1)
    assert risk.buying_power(engine.BASELINE)==(None,2)
