from datetime import timedelta

import pytest
from dealer_hedging import UNITS
from gamma_guide import comparison, interpret, overview
from paper_scan_health import PAPER_TRACKS, TRACKS
from profile_books import PROFILE_KINDS
from tests import test_standalone_fill_replay as fixture
from tests.test_profile_paper_path import REVERSALS, CONTINUATIONS, run_profile


def ladder(ctx, spot, age=0):
    now = ctx.now - timedelta(seconds=age)
    rows = [dict(strike=spot*(1+d/1000), net=v) for d,v in ((-4,80),(-2,-70),(0,100),(2,10),(4,75))]
    return fixture.feed(dict(symbol=ctx.ticker, time=now.isoformat(), total=195, rows=rows,
                             expiry=ctx.expiry, unit=UNITS["gamma"]), now, symbol=ctx.ticker)


@pytest.mark.parametrize("symbol", ["SPY","SPX","QQQ"])
@pytest.mark.parametrize("track", [*TRACKS, "reversals", "continuations"])
def test_original_early_kli_and_profile_books(tmp_path, monkeypatch, symbol, track):
    if track in TRACKS:
        expected = {TRACKS[track]}
        positions, _, journal = fixture.replay(tmp_path, monkeypatch, symbol, TRACKS[track], gamma_factory=ladder)
    else:
        reversal = track == "reversals"
        expected = REVERSALS if reversal else CONTINUATIONS
        positions, _, journal, _ = run_profile(tmp_path, monkeypatch, symbol, reversal=reversal, gamma_factory=ladder)
    assert expected <= {p["track"] for p in positions if p["state"]=="OPEN"}
    health = journal.records(symbol, "paper_scan_health")[0]["payload"]
    review = health["gamma_review"]
    assert review.get("regime") == "Positive", review
    assert set(review["tracks"]) == set(PAPER_TRACKS)
    assert journal.records(symbol, "paper_scan_event")[0]["payload"]["gamma_review"] == review
    for key, name in PAPER_TRACKS.items():
        if name in expected:
            assert review["tracks"][key].get("strike"), (key,review,health["stages"].get(key))
            if key in PROFILE_KINDS:
                assert health["profile_view"]["signals"][name]["trigger"]


def test_levels_and_directional_room():
    ctx, *_ = fixture.bounce_inputs()
    ctx.scope = "0 DTE"
    feed = ladder(ctx, 100)
    plan = dict(direction=-1, entry=99.95, stop=100.30, tp1=99.5)
    guide = overview(ctx, feed, {"spot":100}, plan)
    assert guide["below"] == 99.6 and guide["above"] == 100.4
    assert guide["accel"] == 99.8 and guide["pin"] == 100
    assert guide["plan"]["room_r"] == 1 and "before TP1" in guide["plan"]["note"]
    assert "near major" in comparison(interpret(ctx,feed,100), dict(direction=1, entry=100))["note"]
    assert interpret(ctx,ladder(ctx,100,421),100)["issue"]
    assert overview(ctx,feed,{"spot":100,"quoteAge":31},plan)["issue"]


def test_unavailable_and_negative():
    from market_session import rth_bounds
    ctx, *_ = fixture.bounce_inputs()
    ctx.scope = "0 DTE"
    feed = ladder(ctx, 100)
    feed.obj["total"] = -10
    feed.obj["rows"][0]["net"] = -125
    assert overview(ctx,feed,{"spot":100},{})["pin"] is None
    feed.obj["rows"][0]["ticker"] = "QQQ"
    assert interpret(ctx, feed, 100, paper=True)["issue"]
    ctx.now = rth_bounds(ctx.session)[0] + timedelta(minutes=29)
    assert "Opening" in interpret(ctx, ladder(ctx,100),100,paper=True)["issue"]


def test_trade_plan_without_open_positions(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from profile_plan_view import rows
    from paper_scan_health import KIND
    empty, all_books = rows({})
    assert len(empty) == 4 and len(all_books) == 8
    assert {r["Strategy"] for r in all_books} == set(PAPER_TRACKS.values())
    assert all(r["Scan"]=="Not scanned" for r in empty)
    _, _, journal, _ = run_profile(tmp_path, monkeypatch, gamma_factory=ladder)
    scan = journal.records("SPY", KIND)[0]
    app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from datetime import timedelta
from profile_plan_view import panel
from terminal_data import time_or_none
class ReadOnly:
    def records(self,*args,**kwargs):
        return [st.session_state["sample"]]
panel(SimpleNamespace(ticker="SPY", preview=False, journal=ReadOnly(),
                      now=time_or_none(st.session_state["sample"]["origin"])+timedelta(minutes=4)))
""")
    app.session_state["sample"] = scan
    app.run()
    assert not app.exception
    assert any("Historical scan" in text.value for text in app.caption)
    selection, profiles, gamma = (table.value for table in app.dataframe)
    assert len(selection)==8 and set(selection["State"])=={"Historical"}
    assert len(profiles)==4 and len(gamma)==8
    assert profiles["Trigger"].count()==2
