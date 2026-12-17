"""Saved Swing & LEAPS views only. No network, production database or provider calls."""
from datetime import datetime, timezone

import pytest
from streamlit.testing.v1 import AppTest

import swing_leaps as engine
import swing_leaps_view as view
from research_journal import Journal


@pytest.fixture
def journal(tmp_path, monkeypatch):
    class Sunday(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 13, 16, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(view, "datetime", Sunday)
    journal = Journal(path=tmp_path/"saved.sqlite3", dsn="")
    engine.Book(journal).start()
    return journal


def save(journal, session="2026-12-11", candidates=None, **extra):
    created = datetime.fromisoformat(session+"T21:30:00+00:00")
    batch = {**view.demo(), "session":session, "created":created.isoformat(), **extra}
    if candidates is not None:
        batch["candidates"] = candidates
    journal.insert(f"scan:{session}", "DESK", engine.SCAN, session, created, batch)


def app_for(journal, public=True):
    app = AppTest.from_string("from swing_leaps_view import workspace\n"
        +f"workspace('DEMO',False,False,None,'',{str(journal.path)!r},public_saved={public},private_live=True)").run()
    assert not app.exception
    return app


def messages(app):
    return "\n".join(m.value for m in [*app.caption, *app.info, *app.warning])


def test_old_scan_flags_missing_recent_session_and_ended_window(journal):
    save(journal, "2026-12-10")
    text = messages(app_for(journal))
    assert "Historical" in text and "No scan saved for 2026-12-11" in text
    assert "Entry checks · 2026-12-11" in text and "ended" in text
    assert "No recorded checks" in text and "next regular session" not in text
    assert "Â" not in text


def test_holiday_calendar_and_private_review_match_the_selected_scan(journal):
    save(journal, "2026-11-25")
    for ident, when, summary in [("a", "2026-11-27", "Correct morning"),
                                 ("b", "2026-11-30", "Different shortlist")]:
        journal.insert(ident, "DESK", engine.AI, when, datetime.fromisoformat(when+"T15:00:00+00:00"),
                       {"slot":"morning"})
        journal.settle(ident, {"status":"ready","decision":"Watch","summary":summary})
    app = app_for(journal, public=False)
    assert "Entry checks · 2026-11-27" in messages(app)
    assert [x.value for x in app.text] == ["Watch: Correct morning"]


def test_saved_call_coverage_is_per_horizon_and_public_summary_only(journal):
    swing, leaps = view.demo()["candidates"]
    save(journal, candidates=[{**swing, "contract_status":"provider-private-detail", "contracts":None},
        {**swing, "symbol":"ETF", "contract_status":"available", "contracts":{}},
        {**swing, "symbol":"XYZ", "contracts":{"call":{"code":"private-contract"}}}, leaps])
    app = app_for(journal)
    assert "Entry checks · 2026-12-14" in messages(app) and "upcoming" in messages(app)
    table = app.dataframe[0].value
    assert list(table["Call at scan"]) == ["Chain unavailable", "No qualifying call", "Shortlisted"]
    assert "private" not in table.to_string() + messages(app)
    assert not app.button and not app.radio
    app.segmented_control[0].select("LEAPS").run()
    assert not app.exception
    assert list(app.dataframe[0].value["Call at scan"]) == ["Not recorded"]


def test_missing_weekly_coverage_is_not_rejection_or_a_pending_decision(journal):
    save(journal, candidates=[], weekly_coverage={"checked":2,"unavailable":2,"passed":0})
    app = app_for(journal)
    app.segmented_control[0].select("LEAPS").run()
    assert not app.exception
    text = messages(app)
    assert "Weekly trend unavailable for 2 of 2" in text
    assert "No eligible setups" not in text and "No entry checks" not in text
    assert not app.subheader


def test_unreadable_ledger_is_not_an_empty_book(journal):
    app = AppTest.from_string("import sqlite3\nfrom swing_leaps_view import paper_view\n"
        + f"paper_view(lambda: sqlite3.connect({str(journal.path.parent/'empty.sqlite3')!r}))").run()
    assert not app.exception
    assert "ledger is unavailable" in messages(app)
    assert "No simulated Swing" not in messages(app)


def test_open_trade_with_unpriced_exit_stays_separate_from_closed_results(journal):
    book = engine.Book(journal)
    book.put("xyz", dict(symbol="XYZ",mode="Swing",variant="Baseline",state="OPEN",instrument="option",
             opened="2026-12-11T15:15:00Z",option_opened="2026-12-11T15:15:00Z",
             option_code="XYZ270115C00095000",exit_signal_at="2026-12-11T17:30:00Z",
             exit_reason="Invalidated",option_entry=1.20))
    app = AppTest.from_string("import sqlite3\nfrom swing_leaps_view import paper_view\n"
        + f"paper_view(lambda: sqlite3.connect({str(journal.path)!r}))").run()
    assert not app.exception
    row = app.dataframe[0].value.iloc[0]
    assert row["State"] == "OPEN" and row["Exit signal (ET)"] == "2026-12-11 12:30:00 PM EST"
    assert row["Option exit time (ET)"] == "" and "1 pending exit" in messages(app)


def test_last_bar_blocker_and_chain_failure_are_independent(journal):
    swing = view.demo()["candidates"][0]
    save(journal, "2026-12-10", candidates=[{**swing, "contract_status":"REQUEST ERROR"}])
    record = dict(symbol="DEMO", mode="Swing", variant="Baseline", session="2026-12-11",
                  evaluated="2026-12-11T14:50:00Z", result="Waiting for bars", reason="Missing completed bars.")
    engine.Book(journal).write_decisions([("id", "2026-12-10", record)])
    app = app_for(journal)
    text = messages(app)
    assert "Option chain unavailable at scan for 1 of 1" in text
    assert "Waiting for bars × 1" in text and "entry window ended" in text
    assert "No recorded check for DEMO (News filtered)" in text
    assert app.dataframe[1].value.iloc[0]["Last change (ET)"] == "2026-12-11 09:50:00 AM EST"
    app.segmented_control[0].select("LEAPS").run()
    assert "Waiting for bars" not in messages(app)
    assert "Weekly data coverage was not recorded" in messages(app)


def test_legacy_shares_excluded_from_option_performance(journal):
    book = engine.Book(journal)
    for ticker in ("XYZ", "ABC"):
        book.put(ticker, dict(symbol=ticker, mode="Swing", variant="Baseline", state="OPEN",
                 opened="2026-12-11T15:15:00Z", share_entry=101))
    app = AppTest.from_string("import sqlite3\nfrom swing_leaps_view import paper_view\n"
        + f"paper_view(lambda: sqlite3.connect({str(journal.path)!r}))").run()
    assert not app.exception
    assert "0 option-only entries" in messages(app) and "2 historical share simulations excluded" in messages(app)
    assert "average option return" not in messages(app)
    table = app.dataframe[0].value
    assert set(table["Entry type"]) == {"Historical share simulation"}
    assert table["Option net P/L"].isna().all()


def test_saved_watchlist_shows_per_horizon_coverage_and_first_blocker(journal):
    from focus_universe import FOCUS_SYMBOLS
    names = list(FOCUS_SYMBOLS)
    swing = dict(view.demo()["candidates"][0], symbol="NVDA", contracts={"call":{"code":"private-call"}})
    blocks = {"Swing":{"MSFT":"Volume too low"}, "LEAPS":{"NVDA":"Weekly trend failed"}}
    save(journal, candidates=[swing], universe=names, observed_symbols=[s for s in names if s not in {"SPX","LLY"}],
         scan_blocks=blocks, screened=500)
    app = app_for(journal)
    assert "11 of 12" in messages(app) and "500 rows checked" not in messages(app)
    assert not app.button and not app.radio
    coverage = next(t.value for t in app.dataframe if "Screening result" in t.value)
    assert list(coverage["Ticker"]) == names
    by_symbol = coverage.set_index("Ticker")["Screening result"]
    assert by_symbol["NVDA"] == "Shortlisted"
    assert by_symbol["MSFT"] == "Volume too low"
    assert by_symbol["LLY"] == "Missing screener row"
    assert "Index" in by_symbol["SPX"]
    assert "private-call" not in coverage.to_string() + messages(app)
    app.segmented_control[0].select("LEAPS").run()
    assert not app.exception
    coverage = next(t.value for t in app.dataframe if "Screening result" in t.value)
    by_symbol = coverage.set_index("Ticker")["Screening result"]
    assert by_symbol["NVDA"] == "Weekly trend failed"
    assert by_symbol["QQQ"] == by_symbol["SPY"] == "Equities only"
    assert "Index" in by_symbol["SPX"]
    assert "Volume too low" not in coverage.to_string()


def test_prior_broader_watchlist_stays_read_only_without_reconstructed_coverage(journal):
    save(journal)
    app = app_for(journal)
    assert "Prior broader watchlist" in messages(app)
    assert all("Screening result" not in t.value for t in app.dataframe)
    assert not app.button and not app.radio


def test_historical_halts_do_not_appear_as_active(journal):
    for when, variant in [("2026-12-13","Baseline"),("2026-12-11","News filtered")]:
        journal.insert(f"stop:{when}", "DESK", engine.HALT, when, datetime.fromisoformat(when+"T15:00:00+00:00"),
                       {"variant":variant})
    app = AppTest.from_string("import sqlite3\nfrom swing_leaps_view import paper_view\n"
        + f"paper_view(lambda: sqlite3.connect({str(journal.path)!r}))").run()
    assert not app.exception
    text = messages(app)
    assert "30% premium stop" in text and "$5,000" not in text
    assert "Daily loss halt active for Baseline" not in text and "News filtered" not in text
