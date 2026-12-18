"""Original TradingView morning publications, including after image expiry and intraday revisions."""
from datetime import timedelta
import json

import pytest
from streamlit.testing.v1 import AppTest

from market_session import rth_bounds
from morning_capture import SYMBOLS, cleanup
from morning_overview import select_morning, _card
from research_journal import Journal
from test_morning_abc import draft, PLAN, DAY, fake_cash
from tests.test_openai_postgres import worker_journals

OPEN = rth_bounds(DAY)[0]
DUE = OPEN - timedelta(minutes=15)


@pytest.fixture
def journal(tmp_path):
    return Journal(tmp_path/"morning.sqlite", dsn="")


def read(journal, now):
    with journal.connection() as db:
        return select_morning(db, journal.sql, DAY, OPEN, now)


def demo_app(journal, now):
    return AppTest.from_string(f"""
from datetime import datetime
from research_journal import Journal
from morning_overview import render_morning
render_morning(Journal({str(journal.path)!r},dsn=""), "QQQ", datetime.fromisoformat({now.isoformat()!r}))
""").run(timeout=20)


def test_same_day_all_charts_remain_pinned_after_open(journal):
    for ticker in SYMBOLS:
        draft(journal, ticker)
    assert not read(journal, PLAN-timedelta(seconds=1))
    assert cleanup(journal, OPEN+timedelta(minutes=5)) == 3
    with journal.connection() as db:
        for label, stamp in (("Regular session", OPEN), ("Opening range", OPEN+timedelta(minutes=15))):
            db.execute("""INSERT INTO qd_gemini_job(id,kind,symbol,session,created,due,state,attempt,model,updated,input,result)
                SELECT ?,kind,symbol,session,?,due,state,attempt,model,?,replace(input,'Premarket',?),result
                FROM qd_gemini_job WHERE symbol='SPX' AND id LIKE 'plan:%'""",
                (label, stamp.timestamp(), stamp.timestamp(), label))
    now = OPEN + timedelta(hours=8)
    plans = read(journal, now)
    assert set(plans) == set(SYMBOLS)
    for ticker, source in SYMBOLS.items():
        assert plans[ticker]["at"] == PLAN
        assert plans[ticker]["capture"]["symbol"] == source
    app = demo_app(journal, now)
    assert not app.exception
    assert "3/3 chart plans by 9:15" in app.caption[0].value and "21/21" in app.caption[0].value
    assert "Historical" in app.caption[0].value
    assert [t.label for t in app.tabs] == list(SYMBOLS)
    for node, source in zip(app.get("html"), SYMBOLS.values(), strict=True):
        body = node.proto.body
        assert source in body and "7/7 charts" in body and "101.00" in body and "106.00" in body
        assert "99.00" in body and "Planned hold" in body and "One aligned close" in body
        assert "Support bounce" in body and "Resistance rejection" in body
        assert "Level by level" not in body and "mo-guide" not in body
        assert "Hold / break" not in body and "Reject / break" not in body
        assert body.index("Key risk") < body.index("A · Bullish")
        assert all(label in body for label in ("Trigger", "Invalidation", "Target", "Watch only"))
    tomorrow = demo_app(journal, now+timedelta(days=1))
    assert not tomorrow.get("html") and len(tomorrow.warning) == 3


def test_postgres_chart_plan(worker_journals):
    journal = worker_journals[0]
    draft(journal, "SPX")
    plan = read(journal, DUE)["SPX"]
    assert plan["capture"]["symbol"] == "SPREADEX:SPX" and plan["source"] == "Schwab"


def test_hot_upgrade_reloads_older_cache_without_losing_cards(journal, monkeypatch):
    draft(journal)
    legacy = read(journal, DUE)
    legacy["SPX"].pop("levels")
    monkeypatch.setattr("morning_overview._read", lambda *args: legacy)
    upgraded = demo_app(journal, OPEN)
    assert not upgraded.exception
    assert "Breakdown watch" in upgraded.get("html")[0].proto.body
    assert "101.00" in upgraded.get("html")[0].proto.body
    def offline(*args):
        raise ConnectionError
    monkeypatch.setattr("morning_overview.select_morning", offline)
    offline_app = demo_app(journal, OPEN)
    assert not offline_app.exception
    card = offline_app.get("html")[0].proto.body
    assert "A · Bullish" in card and "101.00" in card and "Breakdown watch" not in card


def test_later_premarket_revision_cannot_replace_the_first_chart_plan(journal):
    draft(journal)
    with journal.connection() as db:
        db.execute("""INSERT INTO qd_gemini_job(id,kind,symbol,session,created,due,state,attempt,model,updated,input,result)
            SELECT 'later',kind,symbol,session,?,due,state,attempt,model,?,input,result FROM qd_gemini_job""",
            (DUE.timestamp(), DUE.timestamp()+30))
    assert read(journal, OPEN)["SPX"]["at"] == PLAN


def test_deadline_excludes_future_and_cash_only(journal):
    draft(journal, "SPX", attach=False)
    draft(journal, "SPY")
    draft(journal, "QQQ")
    with journal.connection() as db:
        db.execute("UPDATE qd_gemini_job SET updated=? WHERE symbol='SPY'",(DUE.timestamp(),))
        db.execute("UPDATE qd_gemini_job SET updated=? WHERE symbol='QQQ'",(DUE.timestamp()+1,))
    before = demo_app(journal, DUE)
    assert not before.exception
    assert "1/3 chart plans" in before.caption[0].value and "7/21" in before.caption[0].value
    assert len(before.warning) == 1 and "QQQ" in before.warning[0].value
    assert "Cash data only" in before.get("html")[0].proto.body
    after = demo_app(journal, OPEN)
    assert not after.exception
    assert "1/3 chart plans" in after.caption[0].value and "14/21" in after.caption[0].value
    assert "SPX, QQQ" in after.caption[1].value
    assert "Late · Published" in after.get("html")[-1].proto.body


@pytest.mark.parametrize("change", [
    {"symbol": "AMEX:SPY"}, {"session":"2026-12-11"}, {"intervals":["5"]}, {"digest":"bad"},
    {"captured_at":"2026-12-14T14:01:00Z"}, {"captured_at":"2026-12-11T13:55:00Z"}])
def test_unverified_receipt_cannot_claim_charts(journal, change):
    draft(journal)
    with journal.connection() as db:
        answer = json.loads(db.execute("SELECT result FROM qd_gemini_job").fetchone()[0])
        answer["morning_charts"].update(change)
        answer["risk_factor"] = "<img src=x>"
        db.execute("UPDATE qd_gemini_job SET result=?",(json.dumps(answer),))
    plan = read(journal, DUE)["SPX"]
    assert not plan["capture"]
    body = _card("SPX", plan, DUE)
    assert "could not be verified" in body and "<img" not in body and "&lt;img" in body


def test_reject_lookalikes_and_non_premarket(journal):
    for ticker in SYMBOLS:
        draft(journal, ticker)
    with journal.connection() as db:
        db.execute("UPDATE qd_gemini_job SET model='gemini-fake' WHERE symbol='SPX'")
        db.execute("UPDATE qd_gemini_job SET input=replace(input,'Premarket','Regular session') WHERE symbol='SPY'")
        db.execute("UPDATE qd_gemini_job SET result='{}' WHERE symbol='QQQ'")
    assert not read(journal, DUE)
    assert "8:45" in demo_app(journal, DUE-timedelta(minutes=25)).caption[0].value
    assert "Exchange closed" in demo_app(journal, DUE-timedelta(days=1)).caption[0].value


def test_gate_shows_spx_receipt_and_prior_prices_without_faking_publication(journal):
    from gemini_advisor import AdvisorQueue
    from market_session import calendar
    from test_spx_planner import rows, MIN

    AdvisorQueue(journal).start()
    prior = str(calendar().previous_session(DAY).date())
    start, end = rth_bounds(prior)
    bars = rows(start, (end-start)//MIN, MIN)
    bars[0].update(open=98)
    bars[-1].update(high=110, close=110)
    journal.insert("paper_cash_history:SPX:Schwab:"+prior,"SPX","paper_cash_history",prior,end,
                   dict(session=prior,source="Schwab",symbol="SPX",received_at=end.isoformat(),
                        complete=True,label_only=True,bars=bars))
    journal.insert("abc_chart_capture:"+DAY+":SPX","SPX","abc_chart_capture",DAY,OPEN-40*MIN,dict(expired=True))
    journal.insert("abc-wait:"+DAY+":SPX:Premarket","SPX","abc_plan_gate",DAY,DUE+MIN,
                   dict(phase="Premarket", distinct_cash_levels=2, cash_session=prior,
                        reason="Fewer than three distinct eligible cash levels."))
    early = demo_app(journal, DUE)
    assert "Prior 15m" not in str([c.value for c in early.caption])
    app = demo_app(journal, OPEN)
    assert not app.exception and not read(journal, OPEN)
    text = " ".join(c.value for c in app.caption)
    assert "0/3 chart plans" in text and "0/21" in text
    assert "7 charts received" in text and "2 distinct" in text
    assert "Prior 15m high 103.00" in text and "Reference only" in text
    assert not app.get("html")
