"""Trade Plan shows only the exact last completed cash session and safe research observations."""
from datetime import datetime, timezone, timedelta
from pathlib import Path

from streamlit.testing.v1 import AppTest

from market_session import rth_bounds
from research_journal import Journal
from v3_views import completed_review_day


def test_completed_review_day_across_open_close_weekend_and_half_day():
    def at(yy,mm,dd,h,m):
        return datetime(yy,mm,dd,h,m,tzinfo=timezone.utc)
    assert completed_review_day(at(2026,12,3,14,30)) == "2026-12-02"
    assert completed_review_day(at(2026,12,3,21,0)) == "2026-12-03"
    assert completed_review_day(at(2026,11,27,17,59)) == "2026-11-25"
    assert completed_review_day(at(2026,11,27,18,0)) == "2026-11-27"
    assert completed_review_day(at(2026,11,29,22,0)) == "2026-11-27"


def test_read_only_trade_review_sanitizes_blockers_and_keeps_entries_separate(tmp_path):
    day="2026-12-02"
    op, cl=rth_bounds(day)
    j=Journal(tmp_path/"review-fixture.sqlite3",dsn="")
    def event(source,blockers=None,**extra):
        return {"symbol":"SPX","session":day,"source":source,"classification":"missed","direction":1,
                "origin":(op+timedelta(minutes=10)).isoformat(),"touch":(op+timedelta(minutes=12)).isoformat(),
                "blockers":blockers or [],**extra}
    events=[event("Schwab",["private test diagnostic value"]),event("Webull",["Directional options-flow confirmation."]),
            event("Preview",preview=True),{**event("Schwab"),"session":"2026-12-01"}]
    j.insert("events","SPX","v3_events",day,cl+timedelta(minutes=15),
             {"eligible_origins":43,"ambiguous":2,"events":events})
    j.insert("report","DESK","v3_report",day,cl+timedelta(minutes=15),{"SPX":{
        "paper":{"Standard 5m":{"entries":1},"Adaptive Exit":{"entries":1}},
        "wait_observations":{"feed_health":{"observations":17,"non_entry":17,"categories":{
            "Current underlying quote unavailable":11, "private test diagnostic value":18}}}}})
    j.insert("forward","DESK","v3_forward_shadow",day,cl+timedelta(minutes=30),{"SPX":{
        "status":"Collecting unseen sessions","frozen_at":cl.isoformat(),"test_start":"2026-12-03",
        "test_end":"2026-12-16","session_coverage":0,"matched_windows":0,"minimum_sessions":10}})
    latest="2026-12-03"
    j.insert("wrong-day","DESK","v3_report",latest,rth_bounds(latest)[1]+timedelta(minutes=15),
             {"SPX":{"paper":{"Standard 5m":{"entries":99}}}})
    app = AppTest.from_string(f"""
from datetime import datetime
from types import SimpleNamespace
from research_journal import Journal
from v3_views import trade_learning_evidence
trade_learning_evidence(SimpleNamespace(preview=False, journal=Journal({str(j.path)!r},dsn=''),
                        ticker='SPX', now=datetime.fromisoformat({(cl+timedelta(minutes=50)).isoformat()!r})))
""").run()
    assert not app.exception
    copy = " ".join(x.value for x in [*app.caption,*app.markdown])
    assert "2 price events without a recorded warning" in copy and "43 evaluable windows" in copy
    assert "ambiguous touches excluded" in copy and "not missed trades" in copy
    assert "Standard paper entries recorded: 1." in copy and "entries recorded: 99." not in copy
    assert "Current underlying quote unavailable (11)" in copy and "private test diagnostic value" not in copy
    assert "10:20 a.m. ET" in copy and "Collecting unseen sessions" in copy
    assert not j.records("SPX","candidate")


def test_user_trade_plan_contains_read_only_review_expander():
    path = str(Path(__file__).resolve().parents[1]/"terminal.py")
    app = AppTest.from_file(path,default_timeout=30).run()
    app.selectbox(key="desk_page").set_value("Trade Plan").run()
    assert not app.exception
    assert not any(e.label=="What the Movement Detector missed" for e in app.expander)
    app.session_state["trade_strategy_details"] = True
    app.run()
    app.selectbox(key="trade_detail_selector").set_value("Movement Intelligence").run()
    assert not app.exception
    assert any(e.label=="What the Movement Detector missed" for e in app.expander)
    app.selectbox(key="trade_detail_selector").set_value("ChatGPT A/B/C").run()
    assert not app.exception
    assert any(e.label=="A/B/C paper plan" for e in app.expander)
