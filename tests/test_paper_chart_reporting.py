"""Read the saved Chart Match book without invoking a scanner or placing orders."""
from datetime import timedelta

import pytest
from streamlit.testing.v1 import AppTest

from chart_match_strategy import NAME
from paper_engine import PaperLedger, dump, stamp
from paper_evidence import session_report, stages
from paper_scan_health import chart_match_status, save, worker_status
from research_journal import Journal
from tests.test_paper_dashboard import PLAN, START, qualified
from v3_daily import paper_results


DAY = str(START.date())
AT = START + timedelta(seconds=1)
NOW = START + timedelta(seconds=20)
REF = "chart-match:SPY:test"
CODE = "SPY261113C00676000"


@pytest.fixture
def journal(tmp_path):
    j = Journal(tmp_path / "report.sqlite", dsn="")
    PaperLedger(j).start(START)
    return j


def record(j, state, *, with_scan=True, book=NAME, ident=REF):
    plan = qualified(dict(PLAN, setup=NAME, strategy_family="Chart Match", entry_bar=stamp(START)), AT, 676)
    plan["contract_recommendation"]["selected"]["source"] = "Webull"
    if book == NAME:
        j.insert(ident, "SPY", "chart_match_entry", DAY, AT,
                 dict(paper_producer="standalone", paper_only=True, plan=plan))
    if with_scan:
        row = dict(phase="evaluated", source="Webull", scan_grants=["paper"],
                   families={"chart_match":"candidate queued"}, refs={"chart_match":ident},
                   stages={"chart_match":stages(plan, "SPY", AT)}, chart_match="ENTER LONG",
                   chart_match_review=dict(status="CONFIRMED", direction=1, n=4),
                   queued_at={"chart_match":stamp(AT)})
        save(j, [("SPY", AT, row)])
    trade = dict(id=ident, session=DAY, origin=stamp(AT), symbol="SPY", track=book, state=state, plan=plan,
                 entry_audit=True, fills=[], reason="New chart match paper entries are paused"
                 if state=="SKIPPED" else "Waiting for a paper fill")
    if state in ("CLOSED", "OPEN", "UNRESOLVED"):
        trade.update(contract=CODE, opened=stamp(AT+timedelta(seconds=3)), entry_ask=2.38,
                     qty=2, cost=477.30, estimated_risk=175., risk_limit=200.,
                     entry_quote_source="Schwab", remaining=0 if state=="CLOSED" else 2)
    if state=="CLOSED":
        trade.update(closed=stamp(NOW), fills=[dict(at=stamp(NOW), qty=2, pnl=42.50)])
    with j.connection() as db:
        db.execute("INSERT INTO qd_paper_trade VALUES (?,?,?,?,?,?)",
                   (ident, stamp(AT), DAY, stamp(NOW), state, dump(trade)))


@pytest.mark.parametrize("state,phase",[
    ("PENDING","candidate queued"), ("SKIPPED","fill rejected"), ("OPEN","filled"),
    ("CLOSED","filled"), ("UNRESOLVED","filled")])
def test_same_reservation_across_worker_and_session_evidence(journal, state, phase):
    record(journal, state)
    view = chart_match_status(journal, "SPY", NOW)
    assert view["recent"] and view["chart_match_review"]["n"] == 4
    chart = view["families"]["chart_match"]
    assert worker_status(journal, "SPY", NOW)["families"]["chart_match"] == chart
    assert chart["phase"] == phase
    assert not chart_match_status(journal, "SPY", START)["families"]
    assert not chart_match_status(journal, "QQQ", NOW)["families"]
    with journal.connection() as db:
        report = session_report(db, journal.sql, "SPY", DAY)
    intent, = report["intents"]
    assert not report["comparison"] and not report["candidates"]
    assert intent["family"] == NAME and intent["state"] == phase and intent["reservation_id"] == REF
    assert report["setups"][0]["setup"] == NAME and report["setups"][0]["family"] == NAME
    assert intent["net_pnl"] == (42.50 if state=="CLOSED" else None)
    if phase == "filled":
        assert intent["quantity"] == 2 and intent["entry_debit"] == 477.30
        assert intent["estimated_risk"] == 175. and intent["risk_limit"] == 200.
        assert intent["entry_source"] == "Schwab" and intent["ledger"] == state
    else:
        assert intent["entry_ask"] is None and intent["entry_debit"] is None
    if state == "SKIPPED":
        assert chart["blockers"] == ["New chart match paper entries are paused"]
    assert not paper_results(journal, DAY)


def test_orphan_reservation_survives_a_missing_scan(journal):
    record(journal, "CLOSED", with_scan=False)
    with journal.connection() as db:
        report = session_report(db, journal.sql, "SPY", DAY)
    assert not report["scan_count"]
    assert [(i["family"], i["net_pnl"]) for i in report["intents"]] == [(NAME, 42.50)]


def test_gamma_uses_chart_stage_separately():
    from gamma_guide import capture
    from tests.test_gamma_guide import ladder
    from tests.test_standalone_fill_replay import bounce_inputs
    ctx, *_ = bounce_inputs()
    ctx.scope = "0 DTE"
    data = {"_profile_shadow":{"spot":100}, "stages":{
        "chart_match":dict(direction=-1, entry=99.95, stop=100.30, target=99.5)}}
    review = capture(ctx, {"gamma_feed":ladder(ctx,100)}, data)["gamma_review"]
    assert review["tracks"]["chart_match"]["room_r"] == 1
    assert not review["tracks"]["original"]


def test_dashboard_has_separate_trade_history_and_budget(journal, monkeypatch):
    record(journal, "CLOSED")
    record(journal, "PENDING", ident="pending", with_scan=False)
    record(journal, "CLOSED", book="Original", ident="original", with_scan=False)
    monkeypatch.setenv("MONITOR_JOURNAL_PATH", str(journal.path))
    monkeypatch.delenv("MONITOR_JOURNAL_DSN", raising=False)
    app = AppTest.from_string(
        "from paper_dashboard import dashboard\ndashboard('SPY', preview=False, paused=True)",
        default_timeout=20).run()
    assert not app.exception
    app.radio(key="paper_strategy_filter").set_value(NAME).run()
    app.toggle(key="show_paper_ledger").set_value(True).run()
    assert not app.exception
    assert app.metric[0].value == "$42.50" and app.metric[3].value == "1"
    history = next(d.value for d in app.dataframe if "Reserved contract" in d.value and len(d.value)==2)
    assert history.loc[history.State=="PENDING", "Realized $"].isna().all()
    closed = history.loc[history.State=="CLOSED"].iloc[0]
    assert closed["Qty"] == 2 and "30% stop bid" in closed and "Emergency limit $" not in closed
    assert closed["Rank venue"] == "Webull" and closed["Fill venue"] == "Schwab"
    assert set(paper_results(journal, DAY)["SPY"]) == {"Original"}
