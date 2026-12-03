from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

import pytest
import paper_engine
from paper_engine import PaperLedger, PaperWorker, option_pnl, realized, stamp, unrealized
from research_journal import Journal
from tradytics_feed import Feed, Snapshot

START = datetime(2026, 11, 13, 15, 0, tzinfo=timezone.utc)
PLAN = {"status": "ENTER LONG", "direction": 1, "score": 82, "entry": 675, "trigger": 674.5,
        "stop": 673.75, "tp1": 677, "tp2": 680, "invalidation": 674, "hold": 8,
        "movement": {"accelerating": True}, "setup": "Breakout", "source": "Webull"}


def qualified(plan, at, strike):
    day = at.date().isoformat()
    selected = dict(symbol="SPY", contract=f"SPY{at:%y%m%d}C{int(strike*1000):08d}",
                    expiry=day, type="call", strike=strike, quantity=2, bid=2.30, ask=2.40,
                    quote_at=stamp(at), stop_premium=1.50, stressed_stop_premium=1.45, risk_per_contract=96.30)
    return dict(plan, structural_risk=dict(buffer=.10,reason="Completed higher low"),
                contract_recommendation=dict(selected=selected, status="qualified", simulated=False,
                symbol="SPY", direction=1, origin=stamp(at), expires_at=stamp(at+timedelta(seconds=30)),
                stop=plan["stop"], target=plan["tp1"], hold=plan["hold"]))


@pytest.mark.parametrize("early", [False, True])
def test_worker_from_confirmed_alert_to_partial_and_stop(tmp_path, monkeypatch, early):
    journal = Journal(tmp_path / "desk.sqlite3", dsn="")
    journal.insert("permissions", "DESK", "watch_permissions", "watchlist", START, {"paper":["SPY"], "ai":["SPY"]})
    book = PaperLedger(journal)
    book.start(START)
    if early:
        journal.record_early("early", "SPY", "0DTE", START, qualified(dict(PLAN, stop=673.8, score=60),START,676), timedelta(minutes=10))
    adaptive = {"profile": "Expanding trend", "tp1": 678., "tp2": 682., "rr": 1.5, "rr2": 3.5}
    for ident, state in (() if early else (("sent-id", "sent"), ("reserved-id", "claimed"))):
        journal.record_candidate(ident, "SPY", "0DTE", START,
                                 {"plan": qualified({**PLAN, "setup": ident, "adaptive_exit": adaptive},START,676),
                                  "decision_status": PLAN["status"]},
                                 alert_id=ident, cooldown=timedelta(minutes=10))
        journal.claim_delivery(ident)
        journal.delivery_state(ident, state)
    now = START + timedelta(seconds=5)
    spot = 675
    bid = 2.30

    class Quotes:
        def prices(self, symbols):
            return {}
        def options(self, symbol, expiry, spot, now):
            rows = [{"contract": f"SPY261113C00{strike}000", "strike": strike, "type": "call",
                     "multiplier": 100, "standard": True, "symbol": symbol, "expiry": expiry,
                     "bid": 2.30, "ask": 2.40, "updated_at": stamp(now)}
                    for strike in (675, 676, 685)]
            return Feed(Snapshot(rows, {"symbol": symbol, "expiry": expiry}, now))
        def _client(self):
            return SimpleNamespace(data=SimpleNamespace(option_market_data=SimpleNamespace(get_option_snapshot=None)))
        def _option_request(self, label, method, symbols, **params):
            return [{"symbol": code, "bid": bid, "ask": max(bid + .01, 2.40),
                     "bid_size": 2, "ask_size": 2, "delay_minutes": 0, "quote_time": stamp(now)}
                    for code in symbols.split(",")]

    def desk(symbol, observed, *args, **kwargs):
        return SimpleNamespace(now=observed, ticker=symbol, chart_quote={"at": observed, "price": spot})

    monkeypatch.setattr(paper_engine, "Desk", desk)
    monkeypatch.setattr(paper_engine, "read_price", lambda _: {"bars_usable": False, "candles": []})
    worker = PaperWorker(book, Quotes(), None, lambda: now)

    def rows():
        with journal.connection() as db:
            return book.rows(db)

    with book.lock() as assert_lock:
        worker.poll(assert_lock)
        assert len(rows()) == 1
        assert rows()[0]["contract"] == "SPY261113C00676000"
        assert rows()[0]["qty"] == 2
        assert unrealized(rows()[0], now) == -22.60
        with journal.connection() as db:
            budgets = {t["risk_limit"]: t["qty"] for t in book.rows(db, budgets=True)}
        assert budgets == {100: 1, 150: 1, 200: 2}

        now, spot, bid = START + timedelta(seconds=20), 677.50, 2.90
        worker.poll(assert_lock)
        assert rows()[0]["remaining"] == 1
        assert rows()[0]["fills"][0]["reason"] == "TP1"
        worker = PaperWorker(PaperLedger(journal), Quotes(), None, lambda: now)
        worker.poll(assert_lock)
        assert rows()[0]["remaining"] == 1
        with journal.connection() as db:
            twins = book.rows(db, trials=True)
        if early:
            assert twins == []
        else:
            assert len(twins) == 1 and twins[0]["remaining"] == 2
            assert twins[0]["entry_ask"] == rows()[0]["entry_ask"]
            assert twins[0]["contract"] == rows()[0]["contract"]

        now, spot, bid = START + timedelta(seconds=25), 672.95, 1.70
        worker.poll(assert_lock)
        done = rows()[0]
        assert done["state"] == "CLOSED"
        assert done["fills"][-1]["reason"] == "STOP"
        assert realized(done) == round(option_pnl(done, 2.90, 1) + option_pnl(done, 1.70, 1), 2)

        if not early:
            with journal.connection() as db:
                twin, = book.rows(db, trials=True)
            assert twin["state"] == "CLOSED"
            assert realized(twin) == option_pnl(twin, 1.70, 2)


def test_next_listed_expiration_and_slow_classification():
    assert not paper_engine.fast_setup({**PLAN, "movement": {"accelerating": True, "range_hold": True}})
    assert not paper_engine.fast_setup({**PLAN, "movement": {"market": "SIDEWAYS", "accelerating": True}})
    paper_feed = Feed(Snapshot([{"symbol": "SPX", "expiry": "2026-11-13"},
                               {"symbol": "SPX", "expiry": "2026-11-16"}],
                              {"symbol": "SPX"}, START))
    ctx = SimpleNamespace(get=lambda *a, **kw: paper_feed, ticker="SPX", now=START)
    assert paper_engine.expiry_for(ctx, START.date(), False) == "2026-11-16"


def test_dashboard_starts_and_filters():
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "paper_dashboard.py").run()
    assert not app.exception
    assert any("$5,000" in caption.value and "$1,000" in caption.value for caption in app.caption)
    assert app.metric[0].label == "Realized P/L"
    assert app.metric[1].value == "$61.40"
    assert app.metric[2].value == "1"
    assert app.toggle(key="show_paper_ledger").value is False
    assert not app.get("download_button")
    app.toggle(key="show_paper_ledger").set_value(True).run()
    assert app.get("download_button")
    fills=next(table.value for table in app.dataframe if "Fill time (ET)" in table.value)
    assert "at" not in fills
    assert fills["Fill time (ET)"].str.endswith(("EST","EDT")).all()
    assert app.get("plotly_chart")
    app.selectbox[0].select("SPX").run()
    assert not app.exception
    assert set(app.dataframe[1].value["Ticker"]) == {"SPX"}
