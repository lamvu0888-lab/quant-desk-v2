"""Check dollar accounting and the standalone Streamlit view against paper fills."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from gemini_advisor import BASELINE, SHADOW
from paper_engine import EXECUTION_BOOKS, QUOTE_AGE
from paper_pnl import performance


NOW = datetime(2026, 11, 30, 18, tzinfo=timezone.utc)
EARLY_EXIT = "2026-11-26T00:10:00Z"  # Wednesday evening ET, before Thanksgiving


def test_net_fills_by_eastern_date_no_exit_sessions_and_partial_runner():
    trades = [
        dict(state="CLOSED", fills=[dict(at=EARLY_EXIT, pnl=-11.30), dict(at=NOW, pnl=2.50)]),
        dict(state="OPEN", track=EXECUTION_BOOKS[-1], fills=[dict(at=NOW, pnl=2.30)],
             entry_ask=2.00, remaining=1, mark_bid=2.50, mark_at=NOW),
        dict(state="CLOSED", track=SHADOW, fills=[dict(at=NOW, pnl=-.30)]),
        dict(state="SKIPPED", fills=[]), dict(state="PENDING", fills=[]),
    ]
    report = performance(trades, NOW)
    assert set(report.books) == {*EXECUTION_BOOKS, SHADOW}
    assert report.books[BASELINE].realized == -880
    assert report.books[SHADOW].today == -30
    assert report.combined.today == 450
    assert report.combined.realized == -680
    assert report.combined.open_pnl == 4870
    assert report.combined.total == 4190
    assert list(report.history()) == [
        (date(2026, 11, 30), 450, -680, 3),
        (date(2026, 11, 27), 0, -1130, 0),
        (date(2026, 11, 25), -1130, -1130, 1),
    ]


@pytest.mark.parametrize("state,age", [("OPEN", QUOTE_AGE + 1), ("OPEN", -1), ("UNRESOLVED", 0)])
def test_missing_mark_never_becomes_a_zero_or_partial_total(state, age):
    positions = [dict(state=state, fills=[dict(at=NOW, pnl=7.50)], mark_at=NOW-timedelta(seconds=age)),
                 dict(state="OPEN", track=SHADOW, fills=[], entry_ask=2, mark_at=NOW, mark_bid=3, remaining=1)]
    report = performance(positions, NOW)
    assert report.combined.realized == 750
    assert report.books[SHADOW].total == 9870
    assert report.combined.open_pnl is None and report.combined.total is None
    assert report.combined.missing == 1


def test_swing_options_use_exit_date_and_open_mark_exclude_share_history():
    position = dict(instrument="option", option_code="TEST", option_entry=2.0,
                    option_opened=EARLY_EXIT, variant="Baseline", mode="Swing")
    swing = [dict(position, state="CLOSED", option_closed=NOW, option_pnl=98.70),
             dict(position, mode="LEAPS", state="OPEN", risk_mark=dict(at=NOW, pnl=-10, basis=34)),
             dict(state="CLOSED", share_entry=25, return_pct=50, option_pnl=500),
             dict(state="OPEN", share_entry=27)]
    report = performance([], NOW, swing)
    assert report.combined.realized == report.combined.today == 9870
    assert report.combined.total == 8870
    assert report.books["Swing · Baseline"].total == 9870
    assert report.books["LEAPS · Baseline"].total == -1000
    assert list(report.history())[-1] == (date(2026, 11, 25), 0, 0, 0)
    assert performance([], NOW + timedelta(seconds=QUOTE_AGE + 1), swing).combined.total is None
    assert "Swing · Baseline" not in performance([], NOW).books


def test_invalid_exits_do_not_create_fake_days_or_verified_totals():
    report = performance([dict(state="CLOSED", fills=[dict(at=None, pnl=35), dict(at=NOW, pnl="NaN")]),
                          dict(state="CLOSED", fills=[])], NOW)
    assert report.combined.invalid == 3
    assert report.combined.total is None
    assert list(report.history()) == [(NOW.date(), 0, 0, 0)]


def test_demo_shows_combined_pnl_above_an_independent_strategy_filter(monkeypatch):
    monkeypatch.delenv("PAPER_HIDE_DEMO", raising=False)
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "paper_dashboard.py", default_timeout=20).run()
    assert not app.exception
    panel = "".join(e.proto.body for e in app.get("html"))
    assert all(label in panel for label in ("+$608.40", "+$547.00", "+$61.40", "11/13/26", "Running P/L"))
    app.radio(key="paper_strategy_filter").set_value("Key Level Intelligence").run()
    assert not app.exception and app.metric[0].value == "$0.00"
    assert panel == "".join(e.proto.body for e in app.get("html"))


def _leaps_view(age=240, state="OPEN", bid=174.9, **changes):
    from paper_pnl import panels

    swing = dict(instrument="option", option_code="META280616C00700000", symbol="META",
                 option_entry=176.2, option_opened=NOW-timedelta(minutes=20), variant="Baseline",
                 state=state, mode="LEAPS", risk_mark=dict(at=NOW-timedelta(seconds=age), bid=bid, pnl=-131.30))
    swing.update(changes)
    trades = [dict(state="CLOSED", symbol="SPY", fills=[dict(at=NOW, pnl=145.70)])]
    return panels(trades, NOW, [swing])


def test_delayed_leaps_bid_separates_intraday_and_estimated_combined_metrics():
    view = _leaps_view()
    cards = view["cards"]
    assert "Estimated total" in cards and "+$14.40" in cards
    assert "Estimated open" in cards and "−$131.30" in cards
    assert "Intraday total" in cards and "+$145.70" in cards
    assert "META" in cards and "LEAPS" in cards and "12:56:00 ET" in cards
    assert not view["notice"]
    assert "+$145.70" in view["days"] and "+$14.40" not in view["days"]
    fresh = _leaps_view(age=QUOTE_AGE)
    assert "Estimated" not in fresh["cards"] and "+$14.40" in fresh["cards"]


@pytest.mark.parametrize("kwargs", [
    dict(state="UNRESOLVED"), dict(age=-1), dict(age=601), dict(bid=0),
    dict(risk_mark={}), dict(option_opened=NOW), dict(age=5, state="UNRESOLVED"),
])
def test_unknown_leaps_marks_do_not_produce_an_estimate(kwargs):
    view = _leaps_view(**kwargs)
    assert "Estimated" not in view["cards"] and "+$14.40" not in view["cards"]
    assert "Intraday total" in view["cards"] and "+$145.70" in view["cards"]
    assert "META" in view["notice"]


def test_delayed_leaps_bid_cannot_mask_an_unpriced_intraday_position():
    from paper_pnl import panels

    swing = dict(instrument="option", option_code="TEST", symbol="META", option_entry=2,
                 option_opened=EARLY_EXIT, variant="Baseline", state="OPEN", mode="LEAPS",
                 risk_mark=dict(at=NOW-timedelta(minutes=2), bid=1, pnl=-101.3))
    trades = [dict(state="UNRESOLVED", symbol="SPY", fills=[])]
    view = panels(trades, NOW, [swing])
    assert "Estimated" not in view["cards"]
    assert "SPY" in view["notice"]


def test_do_not_estimate_with_a_different_contract_or_an_invalid_exit():
    bad = _leaps_view(risk_mark=dict(at=NOW-timedelta(minutes=3), bid=174.9,
                                     pnl=-131.30, contract="OTHER"))
    assert "Estimated" not in bad["cards"] and "META" in bad["notice"]
    from paper_pnl import panels

    delayed = dict(instrument="option", option_code="TEST", symbol="META", option_entry=2,
                   option_opened=EARLY_EXIT, variant="Baseline", state="OPEN", mode="LEAPS",
                   risk_mark=dict(at=NOW-timedelta(minutes=2), bid=1, pnl=-101.3))
    broken = panels([dict(state="CLOSED", fills=[])], NOW, [delayed])
    assert "Estimated" not in broken["cards"] and "Partial results" in broken["notice"]
