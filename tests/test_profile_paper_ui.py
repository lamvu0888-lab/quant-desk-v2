"""Exercise the paper dashboard against an isolated, read-only fixture ledger."""
from datetime import timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from paper_engine import PaperLedger, dump, stamp
from research_journal import Journal
from tests.test_paper_dashboard import START


@pytest.fixture
def dashboard_ledger(tmp_path, monkeypatch):
    journal = Journal(tmp_path / "dashboard.sqlite3", dsn="")
    ledger = PaperLedger(journal)
    ledger.start(START)
    monkeypatch.setenv("MONITOR_JOURNAL_PATH", str(journal.path))
    monkeypatch.delenv("MONITOR_JOURNAL_DSN", raising=False)
    monkeypatch.setenv("PAPER_HIDE_DEMO", "1")
    with journal.connection() as db:
        for i, (book, state, net, ticker) in enumerate([
            ("Original", "CLOSED", 7, "SPY"),
            ("Value area reversal", "PENDING", None, "SPY"),
            ("Value area reversal", "CLOSED", 50, "SPY"),
            ("Value area reversal", "SKIPPED", None, "SPY"),
            ("Value area reversal", "CLOSED", -15, "QQQ"),
            ("Breakout retest", "OPEN", None, "SPY"),
            ("Low-volume acceleration", "UNRESOLVED", None, "SPY"),
            ("Liquidity sweep reversal", "CLOSED", -4, "SPY"),
            ("Liquidity sweep reversal", "CLOSED", 99, "SPY"),
            ("Low-volume acceleration", "SKIPPED", None, "SPY"),
        ]):
            day = START - timedelta(days=1) if i == 8 else START
            at, ident = stamp(day), f"test-{i}"
            code = f"{ticker}{day:%y%m%d}C00676000"
            plan = dict(setup=book, contract_recommendation=dict(
                selected=dict(contract=code, source="Webull", ask=2.50)))
            trade = dict(id=ident, session=str(day.date()), origin=at, symbol=ticker, track=book,
                         state=state, plan=plan, entry_audit=True, fills=[], reason="Waiting" if state == "PENDING" else state)
            if i == 9:  # A malformed intent is rejected before reservation.
                trade.update(plan={}, entry_audit=False)
            if state in ("OPEN", "CLOSED", "UNRESOLVED"):
                trade.update(contract=code, opened=at, entry_ask=2.49, entry_quote_source="Schwab",
                             qty=1, remaining=int(state != "CLOSED"))
            if state == "CLOSED":
                trade.update(closed=at, fills=[dict(at=at, qty=1, pnl=net)])
            ledger.execute(db, "INSERT INTO qd_paper_trade VALUES (?,?,?,?,?,?)",
                           ident, at, trade["session"], at, state, dump(trade))


def _grid(app, column):
    return next(d.value for d in app.dataframe if column in d.value)


def test_all_strategy_summary_respects_swing_visibility_and_missing_marks(dashboard_ledger, monkeypatch):
    monkeypatch.setenv("QD_SWING_PRIVATE_UI", "false")
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "paper_dashboard.py", default_timeout=20).run()
    assert not app.exception
    panel = "".join(e.proto.body for e in app.get("html"))
    assert "+$137.00" in panel and "+$99.00" in panel and "+$38.00" in panel
    assert panel.count("—") >= 2 and "Swing · Baseline" not in panel
    assert any("Intraday options only" in c.value for c in app.caption)
    monkeypatch.setenv("QD_SWING_PRIVATE_UI", "true")
    app.run()
    assert not app.exception
    assert any("intraday options only" in w.value for w in app.warning)
    assert "+$137.00" in "".join(e.proto.body for e in app.get("html"))


def test_ledger_filter_reservations_and_comparison_isolation(dashboard_ledger, monkeypatch):
    from profile_books import PROFILE_BOOKS
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "paper_dashboard.py", default_timeout=20).run()
    assert not app.exception
    assert app.metric[0].value == "$7.00"
    assert set(PROFILE_BOOKS).issubset(app.selectbox(key="paper_strategy_filter").options)
    # The live ledger is independent of the completed-session research table.
    import research_schedule
    monkeypatch.setattr(research_schedule, "research_allowed", lambda now: False)
    app.run()
    assert not app.exception and app.metric[0].value == "$7.00"
    assert not any("Profile strategy" in d.value for d in app.dataframe)
    monkeypatch.setattr(research_schedule, "research_allowed", lambda now: True)
    app.run()
    app.toggle(key="paper_profile_learning").set_value(True).run()
    day = next(b for b in app.selectbox if b.label == "Session")
    day.select(str(START.date())).run()
    data = _grid(app, "Profile strategy").set_index("Profile strategy")
    assert set(data.index) == set(PROFILE_BOOKS)
    assert data.loc["Value area reversal", ["Reserved", "Open", "Pending", "Skipped", "Closed"]].tolist() == [4, 0, 1, 1, 2]
    assert data.loc["Value area reversal", "Closed P/L ($)"] == 35
    assert data.loc["Breakout retest", "Open"] == 1
    assert data.loc["Low-volume acceleration", ["Reserved", "Skipped", "Unresolved"]].tolist() == [1, 1, 1]
    assert data.loc["Liquidity sweep reversal", "Closed P/L ($)"] == -4
    assert data["Closed P/L ($)"].isna().sum() == 2
    app.selectbox(key="paper_strategy_filter").set_value("Value area reversal").run()
    assert not app.exception
    assert app.metric[0].value == "$35.00" and app.metric[3].value == "2"
    assert _grid(app, "Reserved contract").iloc[0]["State"] == "PENDING"
    app.toggle(key="show_paper_ledger").set_value(True).run()
    assert not app.exception
    rows = next(d.value for d in app.dataframe if "Reserved contract" in d.value and len(d.value) == 4)
    assert set(rows.State) == {"PENDING", "SKIPPED", "CLOSED"}
    assert rows["Reserved contract"].notna().all()
    assert set(rows["Rank venue"]) == {"Webull"}
    assert set(rows["Fill venue"].dropna()) == {"Schwab"}
    assert rows.loc[rows.State != "CLOSED", "Entry ask"].isna().all()
    assert rows.loc[rows.State != "CLOSED", "Realized $"].isna().all()
    app.segmented_control(key="paper_research_tabs").set_value("ABC comparison").run()
    assert not app.exception
    assert set(_grid(app, "Paper strategy")["Paper strategy"]) == {"Original", "ABC paper"}


def test_symbol_dashboard_scopes_all_book_results(dashboard_ledger, monkeypatch):
    monkeypatch.setattr("research_schedule.research_allowed", lambda now: True)
    app = AppTest.from_string(
        "from paper_dashboard import dashboard\ndashboard('SPY', preview=False, paused=True)",
        default_timeout=20).run()
    app.radio(key="paper_strategy_filter").set_value("Value area reversal").run()
    assert not app.exception and app.metric[0].value == "$50.00"
    app.toggle(key="paper_profile_learning").set_value(True).run()
    day = next(b for b in app.selectbox if b.label == "Session")
    day.select(str(START.date())).run()
    assert _grid(app, "Profile strategy").set_index("Profile strategy").loc["Value area reversal", "Reserved"] == 3
    app.radio(key="paper_strategy_filter").set_value("Breakout retest").run()
    assert not app.exception and app.metric[2].value == "1"
    assert app.metric[1].value == "—"


def test_profile_exit_never_takes_over_primary_trade_plan(tmp_path, monkeypatch):
    import terminal_views
    from profile_books import PROFILE_BOOKS

    journal = Journal(tmp_path / "focus.db", dsn="")
    ledger = PaperLedger(journal)
    ledger.start(START)
    at = stamp(START)

    def insert(book, exiting=True):
        position = dict(track=book, symbol="SPY", state="OPEN", remaining=1, entry_ask=2.49,
                        contract="SPY261113C00676000", exit_qty=int(exiting), plan=dict(stop=674, tp1=678))
        with journal.connection() as db:
            ledger.execute(db, "INSERT INTO qd_paper_trade VALUES (?,?,?,?,?,?)",
                           book, at, str(START.date()), at, "OPEN", dump(position))

    for book in PROFILE_BOOKS:
        insert(book)
    calls = []

    def decide(*args, **kwargs):
        calls.append(("contracts", kwargs["contracts"]))
        return {"status": "WAIT"}, {}

    def kli(*args):
        calls.append("KLI")
        return dict(status="ENTER LONG", direction=1, trigger=675, stop=674, tp1=678)

    monkeypatch.setattr(terminal_views, "read_workspace", lambda ctx: {})
    monkeypatch.setattr(terminal_views, "dashboard_decision", decide)
    monkeypatch.setattr("decision_ui.record_browser_transition", lambda *args: None)
    monkeypatch.setattr("kli_engine.build_kli", kli)
    monkeypatch.setattr("trade_plan_focus.recent_abc_candidate", lambda *a, **k: calls.append("ABC"))
    app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from research_journal import Journal
from terminal_views import trade_plan
from tests.test_paper_dashboard import START
trade_plan(SimpleNamespace(ticker="SPY", price_provider="Webull", preview=False, now=START,
                           session=START.date(), dte=0, journal=Journal(st.session_state["path"], dsn="")))
""", default_timeout=20)
    app.session_state["path"] = str(journal.path)
    app.run()
    assert not app.exception
    assert calls == [("contracts", True), "KLI", "ABC"]
    assert any("**ENTER LONG** · Key Level Intelligence" in m.value for m in app.markdown)
    assert set(_grid(app, "Profile strategy")["Profile strategy"]) == set(PROFILE_BOOKS)
    assert any(node.proto.label == "Open Paper Trading ledger" for node in app.get("link_button"))
    calls.clear()
    insert("Original", exiting=False)
    app.run()
    assert not app.exception
    assert calls == [("contracts", False)]
    assert any("**MANAGE** · Original Strategy" in m.value for m in app.markdown)
    assert len(_grid(app, "Profile strategy")) == len(PROFILE_BOOKS)
