"""Closed-bar hypotheses are distinct from permissioned, executable reservations."""
from copy import deepcopy
from datetime import timedelta

import pytest

from profile_books import PROFILE_KINDS
from profile_paper import reserve
from profile_shadow import observe
from research_journal import Journal
from tests.test_profile_shadow import snapshot


@pytest.fixture
def sample(tmp_path, monkeypatch):
    ctx, read, original, gate = snapshot()
    ctx.journal = Journal(tmp_path / "profile.sqlite3", dsn="")
    ctx.paper_atm_selection = True
    ctx.monitor_features = ("monitor", "paper", "history", "ai")
    ctx.paper_risk_clock = lambda: ctx.now
    ctx.chart_quote = dict(price=original["price"], at=ctx.now.replace(second=0), source=ctx.price_provider)
    obs = observe(ctx, read, original, gate, clock=ctx.paper_risk_clock)
    assert obs["signals"][0]["setup"] == "Breakout retest"
    monkeypatch.setenv("QD_PROFILE_PAPER_ENTRIES", "true")
    return ctx, read, obs


def check(sample, allowed=True):
    ctx, read, obs = sample
    return reserve(ctx.journal, ctx, read, obs, clock=ctx.paper_risk_clock, still_allowed=lambda:allowed)


@pytest.mark.parametrize("fault", ["simulated","revoked","no_monitor","no_paper","paused","mismatch","stale",
                                   "future","cash","bad_profile","bad_trigger","room","wrong_session","no_basis"])
def test_unqualified_never_ranks(sample, monkeypatch, fault):
    ctx, read, obs = sample
    signal = obs["signals"][0]
    if fault == "simulated":
        ctx.preview = True
    if fault == "no_monitor":
        ctx.monitor_features = ("paper",)
    if fault == "no_paper":
        ctx.monitor_features = ("monitor",)
    if fault == "paused":
        monkeypatch.setenv("QD_PROFILE_PAPER_ENTRIES", "false")
    if fault == "mismatch":
        obs["symbol"] = "QQQ"
    if fault == "stale":
        ctx.paper_risk_clock = lambda: ctx.now+timedelta(seconds=31)
    if fault == "future":
        obs["bar_received_at"] = (ctx.now+timedelta(seconds=1)).isoformat()
    if fault == "cash":
        ctx.chart_quote["price"] += .01
    if fault == "bad_profile":
        obs["developing"]["through"] = obs["through"]
    if fault == "bad_trigger":
        signal["trigger"] = signal["entry"] + .1
    if fault == "room":
        signal["tp1"] = signal["entry"]+.01
    if fault == "wrong_session":
        ctx.session += timedelta(days=1)
    if fault == "no_basis":
        obs["symbol"] = ctx.ticker = "SPX"
        obs["instrument"] = "ESZ26"
        obs["basis_at"] = None
    monkeypatch.setattr("decision_flow.finalize_contract", lambda *a, **kw:pytest.fail("unexpected ranking"))
    result = check(sample, allowed=fault!="revoked")
    assert not any(row.get("ref") for row in result)
    assert not any(ctx.journal.records(ctx.ticker, kind) for kind in PROFILE_KINDS)


def test_signal_and_replay_remain_independent(sample, monkeypatch):
    ctx, _, obs = sample
    untouched = deepcopy(obs)
    ranked = []
    def reject(ctx, plan, read, *, track):
        ranked.append((track, plan))
        return dict(plan, status="WAIT", contract_recommendation={"status":"unavailable", "reason":"Stale quote"})
    monkeypatch.setattr("decision_flow.finalize_contract", reject)
    row, = check(sample)
    assert row["phase"] == "option ranking rejected"
    assert obs == untouched
    (book, plan), = ranked
    assert book == plan["setup"] == "Breakout retest"
    assert plan["score"] == sum(plan["component_scores"].values())
    assert set(plan["monitor_features"]) == {"monitor","paper"}
    assert plan["trigger"] == obs["signals"][0]["level"]
    assert plan["structural_risk"]["stop"] == plan["stop"]


def test_isolated_failure_does_not_drop_next_signal(sample, monkeypatch):
    ctx, _, obs = sample
    obs["signals"].insert(0, {"setup":"Value area reversal"})
    checked = []
    def interrupt(ctx, plan, read, *, track):
        checked.append(track)
        raise ValueError("private broker error")
    monkeypatch.setattr("decision_flow.finalize_contract", interrupt)
    results = check(sample)
    assert checked == ["Breakout retest"] and len(results) == 2
    assert "private broker error" not in str(results)
    assert not any(ctx.journal.records(ctx.ticker, kind) for kind in PROFILE_KINDS)


@pytest.mark.parametrize("fault, phase", [(None, "filled"), ("wide_quote", "fill rejected")])
def test_independent_worker_evidence_and_session_trail(tmp_path, monkeypatch, fault, phase):
    from tests.test_profile_paper_path import run_profile, REVERSALS
    from paper_scan_health import worker_status
    from paper_evidence import session_report
    from terminal_data import time_or_none
    from v3_daily import paper_results
    trades, _, journal, worker = run_profile(tmp_path, monkeypatch, fault=fault)
    trade = trades[0]
    now = max(worker.get_now(), time_or_none(trade["origin"])+timedelta(minutes=2))
    state = worker_status(journal, "SPY", now)
    for key, book in PROFILE_KINDS.items():
        current = state["families"][key]
        if book in REVERSALS:
            assert current["last_intent"]["phase"] == current["phase"] == phase
        else:
            assert current["phase"] == "no confirmed setup"
    with journal.connection() as db:
        report = session_report(db, journal.sql, "SPY", trade["session"])
    assert {r["family"] for r in report["rankings"] if r["family"] in REVERSALS} == REVERSALS
    intents = [r for r in report["intents"] if r["family"] in REVERSALS]
    assert {r["reservation_id"] for r in intents} == {t["id"] for t in trades}
    for row in intents:
        assert row["state"] == phase
        assert row["first_book_gate"] == ("wide_spread" if fault else "passed")
        assert row["setup_to_queue_s"] >= 0
    assert not set(paper_results(journal, trade["session"]).get("SPY", {})).intersection(REVERSALS)
