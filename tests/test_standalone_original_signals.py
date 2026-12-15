from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest

import monitor_engine as monitor
from decision_engine import make_trade_plan
from early_flow import EARLY
from paper_engine import BASELINE, PaperLedger
from research_journal import Journal
from tests.test_ranked_paper_path import ranked
from tests.test_v25 import synthetic_inputs
from tradytics_feed import Feed


@pytest.fixture()
def scenario(tmp_path, monkeypatch):
    args = synthetic_inputs()
    now = args["now"]
    journal = Journal(tmp_path / "standalone.sqlite", dsn="")
    book = PaperLedger(journal)
    book.start(now)
    ctx = SimpleNamespace(now=now, ticker="SPY", session=args["session"], preview=False,
                          paused=False, price_provider=args["source"], journal=journal,
                          monitor_features=("monitor", "paper", "discord"))
    plan = make_trade_plan(**args)
    plan.update(symbol="SPY", rank_contracts=True, option_quote={"ready": True},
                data_reasons=[], price_context_ready=True, dealer_note="Gamma snapshot unavailable")
    read = {**args, "bars": Feed(), "gamma_feed": Feed()}
    monkeypatch.setattr(monitor, "model_summary", lambda *_: {
        "version": "test-model", "p_tp1": .55, "baseline_p_tp1": .5, "stress_p_tp1": .46,
        "ev_ci": (-.08, .25), "baseline_ev_ci": (-.13, .19),
    })
    monkeypatch.setattr(monitor, "get_hedge", lambda *_: (None, {}))
    monkeypatch.setattr("contract_recommendation.recommend", lambda *a, **kw: ranked())
    monkeypatch.setattr("paper_engine.ranking_capacity", lambda *a: (500., "", (10_000, 2)))
    return ctx, read, plan, journal, book


def test_standalone_creates_original_and_early_without_delivery(scenario, monkeypatch):
    ctx, read, plan, journal, book = scenario
    monkeypatch.setattr(monitor, "build_decision", lambda *_a, **_k: pytest.fail("prebuilt plan must be reused"))
    monkeypatch.setattr(monitor, "price_alert", lambda *_a, **_k: pytest.fail("paper-only must not trigger alerts"))
    plan["confirmation_modes"] = {"status":"EARLY PAPER CANDIDATE","reasons":[]}
    prior = deepcopy(plan)
    for _ in range(2):
        monitor.process_paper_scan(journal, ctx, read, flags=ctx.monitor_features, plan=plan)
    assert plan == prior  # Original-worker state must not change the independent KLI/A/B/C evidence.
    candidate, = journal.records("SPY", "candidate")
    assert candidate["payload"]["paper_only"] is True
    assert candidate["payload"]["paper_producer"] == "standalone"
    assert candidate["payload"]["entry_alert_id"]
    assert "discord" not in candidate["payload"]["plan"]["monitor_features"]
    assert len(journal.records("SPY", "early_paper_entry")) == 1
    assert not journal.records("SPY", "move_watch")
    with journal.connection() as db:
        book.ingest(db)
        book.ingest(db)
        rows = book.rows(db)
        assert {(row["track"], row["state"]) for row in rows} == {(EARLY, "PENDING"), (BASELINE, "PENDING")}
        assert db.execute("SELECT count(*) FROM qd25_delivery").fetchone()[0] == 0


@pytest.mark.parametrize("flags", [(), ("monitor",), ("paper",), ("monitor", "discord")])
def test_paper_worker_requires_explicit_monitor_and_paper_permissions(scenario, flags):
    ctx, read, plan, journal, _ = scenario
    plan["confirmation_modes"] = {"status":"EARLY PAPER CANDIDATE","reasons":[]}
    assert monitor.process_paper_scan(journal, ctx, read, flags=flags, plan=plan) is plan
    assert not journal.records("SPY", "candidate")
    assert not journal.records("SPY", "early_paper_entry")


def test_paper_worker_keeps_flow_gate_and_records_exit_pressure(scenario):
    ctx, read, plan, journal, _ = scenario
    plan["flow_confirmation"]["confirmed"] = False
    assert plan["status"] == "ENTER LONG"
    plan["movement_v3"] = {"preview": False, "at": ctx.now.isoformat(), "price":plan["entry"],
                           "source":ctx.price_provider, "state":"FAILED MOVE",
                           "features":{"footprint_pressure":-.85}}
    out = monitor.process_paper_scan(journal, ctx, read, flags=ctx.monitor_features, plan=plan)
    assert out["status"] == "GET READY"
    assert not journal.records("SPY", "candidate")
    pressure, = journal.records("SPY", "exit_pressure")
    assert pressure["payload"]["failed"] and pressure["payload"]["footprint_pressure"] == -.85
    assert not journal.records("SPY", "v3_transition")


@pytest.mark.parametrize("paper_first",[True,False])
def test_resumed_discord_shares_entry_and_early_dedup(scenario, monkeypatch, paper_first):
    ctx, read, plan, journal, book = scenario
    plan["confirmation_modes"] = {"status":"EARLY PAPER CANDIDATE","reasons":[]}
    monkeypatch.setattr(monitor,"build_decision",lambda *_a,**_k:(deepcopy(plan),{}))
    if paper_first:
        monitor.process_paper_scan(journal, ctx, read, flags=ctx.monitor_features, plan=plan)
    alerts,_ = monitor.process_scan(journal, ctx, read, check_move=False)
    monitor.process_paper_scan(journal, ctx, read, flags=ctx.monitor_features, plan=plan)
    candidate, = journal.records("SPY","candidate")
    assert bool(alerts) is not paper_first
    assert candidate["payload"]["paper_only"] is paper_first
    assert len(journal.records("SPY","early_paper_entry")) == 1
    with journal.connection() as db:
        book.ingest(db)
        names=[t["track"] for t in book.rows(db)]
        assert names.count(EARLY)==1 and names.count(BASELINE)==int(paper_first)


@pytest.mark.parametrize("standalone_close",[True,False])
def test_standalone_tracked_exit_is_saved_but_not_delivered(scenario, monkeypatch, standalone_close):
    ctx, read, plan, journal, _ = scenario
    new = monitor.process_paper_scan(journal, ctx, read, flags=ctx.monitor_features, plan=plan)
    assert new["status"] == "ENTER LONG"
    start = ctx.now
    stop_bar = {"time_utc": start.isoformat(), "open":new["entry"],"close":new["stop"],
                "high":new["entry"],"low":new["stop"] - .05,"closed":True}
    ctx.now += timedelta(minutes=1)
    read = {**read,"candles":[*read["candles"],stop_bar]}
    if standalone_close:
        monitor.process_paper_scan(journal, ctx, read, flags=ctx.monitor_features, plan=plan)
    else:
        monkeypatch.setattr(monitor,"build_decision",lambda *_a,**_k:(deepcopy(plan),{}))
        alerts,_=monitor.process_scan(journal,ctx,read,check_move=False)
        assert not alerts
    settled, = journal.records("SPY", "candidate", settled=True)
    assert settled["outcome"]["state"] == "STOP"
    exits = [r for r in journal.records("SPY","decision") if r["payload"]["status"] == "EXIT"]
    assert len(exits) == 1
