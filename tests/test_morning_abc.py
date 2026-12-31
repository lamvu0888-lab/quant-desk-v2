"""Exercise the production planner with synthetic charts and a fake OpenAI endpoint."""
from copy import deepcopy
from datetime import timedelta
import json
from unittest.mock import Mock

import pytest
from requests import Timeout
from streamlit.testing.v1 import AppTest

from gemini_advisor import OpenAIAdvisor, _morning
from gemini_strategy import ScenarioMonitor
from morning_capture import PREFIX, SYMBOLS, cleanup, load, submit
from openai_intelligence import IntelligenceError, structured
from research_journal import Journal
from test_gemini_paper import reply
from test_morning_capture import batch, DAY, NOW
from test_openai_intelligence import response
from tests.test_openai_postgres import worker_journals


PLAN = NOW + timedelta(minutes=6)
LEVELS = {"RTH close":100, "Planned trigger":101, "Protective level":99, "Far wall":106}


def answer(trigger="Planned trigger"):
    legs = reply("A", "Breakout close")
    legs["A"]["trigger"] = trigger
    for leg in legs.values():
        leg["hold_minutes"] = 5
    result = dict(legs=legs, bias="Bullish", regime="Trend", risk_factor="Recheck cash confirmation.")
    return response({"status":"completed", "usage":{"input_tokens":9000, "output_tokens":500},
                     "output":[{"content":[{"type":"output_text", "text":json.dumps(result)}]}]})


@pytest.fixture
def journal(tmp_path):
    return Journal(tmp_path/"morning.sqlite", dsn="")


@pytest.fixture(autouse=True)
def fake_cash(monkeypatch):
    def context(*args):
        return {"RTH":{"source":"Schwab"}}, deepcopy(LEVELS)
    monkeypatch.setattr("gemini_strategy.session_context", context)


def draft(j, ticker="SPX", *, attach=True, replies=None, get=None):
    if attach:
        assert submit(j, NOW, batch(ticker))["ok"]
    monitor = ScenarioMonitor(j, clock=lambda:PLAN)
    try:
        assert monitor.draft(ticker, DAY, PLAN)["state"] == "queued"
        assert not monitor.draft(ticker, DAY, PLAN)
        post = Mock(side_effect=replies or [answer()])
        lookup = Mock(return_value=response({"id":"gpt-6.2-sol","object":"model"}))
        api = OpenAIAdvisor(j,"fake-morning",get or {}.get,post=post,lookup=lookup)
        assert monitor.jobs.process_one(api, lambda:PLAN)
        assert not monitor.jobs.process_one(api, lambda:PLAN)
        return monitor.jobs, api, post
    finally:
        monitor.close()


def published(j, q, symbol="SPX"):
    with j.connection() as db:
        plan = q.session_plan(db, symbol, DAY)
        for table in ("qd_gemini_job","qdv3_ai_result","qdv3_usage"):
            assert PREFIX not in str(db.execute("SELECT * FROM "+table).fetchall())
    return plan


def exercise(j, ticker):
    q, api, post = draft(j, ticker)
    assert post.call_count == 1
    request = post.call_args.kwargs["json"]
    assert not request["store"] and request["text"]["format"]["strict"]
    assert "SPREADEX:SPX" in request["instructions"] and "untrusted" in request["instructions"]
    blocks = request["input"][0]["content"]
    snapshot = json.loads(blocks[0]["text"])
    assert snapshot["morning_charts"]["symbol"] == SYMBOLS[ticker]
    assert "digest" not in snapshot["morning_charts"]
    assert snapshot["levels"] == LEVELS
    assert [b["text"] for b in blocks[1::2]] == ["5m","10m","15m","1h","2h","4h","1D"]
    metadata, images = load(j,ticker,DAY,PLAN)
    assert [b["image_url"] for b in blocks[2::2] if b["type"]=="input_image"] == images
    assert cleanup(j,PLAN+timedelta(minutes=30)) == 1
    plan = published(j,q,ticker)
    assert plan["state"] == "ready" and plan["legs"]["A"]["trigger"] == 101
    assert plan["context"]["morning_charts"] == metadata
    assert "morning_charts" not in plan["input"]
    return plan


@pytest.mark.parametrize("ticker", SYMBOLS)
def test_planner_and_ui(journal, ticker):
    exercise(journal, ticker)
    app = AppTest.from_string(f"""
from types import SimpleNamespace
from datetime import datetime
from research_journal import Journal
from gemini_views import scenario_panel
ctx = SimpleNamespace(preview=False,ticker={ticker!r},session={DAY!r},
                      now=datetime.fromisoformat({PLAN.isoformat()!r}),
                      journal=Journal({str(journal.path)!r},dsn=""))
scenario_panel(ctx)
""").run(timeout=15)
    assert not app.exception
    captions = " ".join(c.value for c in app.caption)
    assert SYMBOLS[ticker] in captions and "7 charts included" in captions
    assert ("overnight context" in captions) == (ticker=="SPX")


def test_postgres_inbox_to_planner(worker_journals):
    exercise(worker_journals[0],"SPX")


def test_missing_or_wrong_set_keeps_text_only(journal):
    assert submit(journal,NOW,batch("QQQ"))["ok"]
    q, _, post = draft(journal,attach=False)
    assert isinstance(post.call_args.kwargs["json"]["input"],str)
    assert published(journal,q)["context"]["morning_charts"] == {"status":"no complete capture"}


def test_refused_image_retries_with_text_only(journal):
    q, api, post = draft(journal,replies=[response({},400), answer()])
    assert q.process_one(api,lambda:PLAN+timedelta(seconds=31))
    assert post.call_count == 2
    assert PREFIX in str(post.call_args_list[0])
    assert PREFIX not in str(post.call_args_list[1])
    assert published(journal,q)["context"]["morning_charts"] == {"status":"text fallback"}


def test_no_second_call_after_uncertain_delivery(journal):
    q, api, post = draft(journal,replies=[Timeout("test")])
    assert not q.process_one(api,lambda:PLAN+timedelta(seconds=31))
    assert post.call_count == 1 and published(journal,q)["state"]=="failed"


def test_image_reservation_obeys_budget(journal):
    get = {"QD_V3_OPENAI_DAILY_USD":"0.10","QD_V3_OPENAI_MONTHLY_USD":"0.10"}.get
    q, api, post = draft(journal,get=get)
    post.assert_not_called()
    assert q.process_one(api,lambda:PLAN+timedelta(seconds=31))
    assert PREFIX not in str(post.call_args)
    assert published(journal,q)["context"]["morning_charts"] == {"status":"text fallback"}


def test_unapproved_level_cannot_become_cash_trigger(journal):
    q, _, _ = draft(journal,replies=[answer("Spreadex close")])
    plan = published(journal,q)
    assert plan["state"] == "retry" and not plan["legs"]


def test_no_lookahead_or_out_of_session(journal):
    assert submit(journal,NOW,batch())["ok"]
    data = dict(as_of=PLAN.isoformat(),symbol="SPX",session=DAY)
    assert _morning(journal,data,PLAN)
    assert not _morning(journal,data,NOW)
    assert not _morning(journal,data,PLAN+timedelta(minutes=29))
    assert not _morning(journal,data,PLAN+timedelta(days=1))
    assert not _morning(journal,dict(data,as_of=NOW.isoformat()),PLAN)


@pytest.mark.parametrize("kind,stage,images",[
    ("review","Premarket", [PREFIX+"x"]*7), ("plan","Opening range",[PREFIX+"x"]*7),
    ("plan","Premarket",["https://example.invalid"]*7), ("plan","Premarket",[PREFIX+"x"]*6)])
def test_unsupported_images_never_sent(journal,kind,stage,images):
    post=Mock()
    with pytest.raises(IntelligenceError,match="attachment"):
        structured(journal,"fake","gpt-6.2-sol","medium",kind,"test",dict(stage=stage),{},"abc",
                   now=PLAN,post=post,chart_images=images)
    post.assert_not_called()


def test_capture_window_keeps_context_warm_without_early_cash_job(journal):
    monitor = ScenarioMonitor(journal, clock=lambda: NOW)
    monitor.prewarm = Mock()
    monitor.draft = Mock()
    try:
        monitor.premarket(tuple(SYMBOLS), NOW)
        assert monitor.prewarm.called and not monitor.pending
        monitor.premarket(tuple(SYMBOLS), NOW+timedelta(minutes=3))
        assert set(monitor.pending) == set(SYMBOLS)
    finally:
        monitor.close()


def test_backdrop_uses_only_observed_fresh_dealer_and_preserves_cash_labels(journal):
    from gemini_strategy import morning_backdrop
    levels = {"RTH low":100, "RTH high":110, "RTH close":105, "PRE close":106.05}
    original = levels.copy()
    for key, age, delay in [("stale",301,0), ("future",-2,0), ("late",10,11), ("preview",5,0)]:
        at = PLAN-timedelta(seconds=age)
        journal.insert(key, "SPY", "hedge", "Webull:0", at+timedelta(seconds=delay),
                       dict(snapshot=dict(gex=50, stamp=at.isoformat(), preview=key=="preview")))
    view = morning_backdrop(journal, "SPY", levels, PLAN)
    assert "dealer" not in view
    assert view["prior_range_from_low"] == {"38.2%":103.82, "50%":105, "61.8%":106.18}
    assert view["premarket_gap_pct"] == 1
    journal.insert("valid", "SPY", "hedge", "Webull:0", PLAN,
                   dict(snapshot=dict(gex=-100, stamp=PLAN.isoformat(), levels={"flip":104})))
    dealer = morning_backdrop(journal, "SPY", levels, PLAN)["dealer"]
    assert dealer["gex"] == -100 and dealer["levels"]["flip"] == 104
    assert levels == original
