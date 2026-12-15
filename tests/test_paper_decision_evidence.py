"""Offline evidence tests. Fixtures use the ordinary standalone decision and fill paths."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from kli_engine import evaluate
from paper_engine import BASELINE, EARLY, KLI
from paper_evidence import session_report
from paper_rank_audit import RankAttempt
from paper_scan_health import summary
from tests.test_contract_recommendation import NOW, PLAN
from tests.test_kli_opening_worker import TARGETS, ZONE, opening_inputs
from tests.test_standalone_fill_replay import replay
from terminal_data import time_or_none
from tradytics_feed import Feed, Snapshot


def test_execution_sample_prioritizes_near_money_gates_and_venues():
    ctx = SimpleNamespace(now=NOW, ticker="SPY", option_max_age=30, paused=False,
                          monitor_features=("paper", "monitor"))
    audit = RankAttempt(PLAN, None, ctx)
    audit.rows = [dict(contract=f"SPY261124C{int(strike*1000):08d}", strike=strike, source=venue,
                       eligible=False, reason=reason, received_at=NOW, quote_at=NOW)
                  for strike,reason in ((95,"Stale quote"),(96,"Stale quote"),(100,"Missing executable two-sided size."),
                                        (101,"Quoted spread exceeds the paper ranking limit."))
                  for venue in ("Schwab", "Webull")]
    audit.start(NOW)
    audit.finish(dict(mode="paper_atm", spot=100, status="unavailable", reason="Stale quote"))
    record = audit.record()
    assert record["near_money_gates"] == {"Missing executable two-sided size.":2,
                                          "Quoted spread exceeds the paper ranking limit.":2}
    assert record["evaluated_gates"]["Stale quote"] == 4
    assert record["omitted_evaluated_count"] == 2
    assert [(b["strike"], b["source"]) for b in record["evaluated"] if b["near_money"]] == [
        (100, "Schwab"), (100, "Webull"), (101, "Schwab"), (101, "Webull")]


@pytest.mark.parametrize("symbol,family", [("SPY",BASELINE), ("SPX",KLI), ("QQQ",EARLY)])
def test_first_rejected_and_qualified_book_saved_per_reservation(tmp_path,monkeypatch,symbol,family):
    def quotes(source, code, selected, now):
        return {"at":(now+timedelta(seconds=2)).isoformat(), "bid":selected["bid"], "ask":selected["ask"],
                "ask_size":0 if source == "Webull" else 1, "bid_size":4, "message":"private broker details"}
    rows, _, journal = replay(tmp_path,monkeypatch,symbol,family,fill_quotes=quotes)
    order = next(r for r in rows if r["track"] == family)
    assert order["state"] == "OPEN" and order["entry_quote_source"] == "Schwab"
    history = {event["payload"]["stage"]:event["payload"] for event in journal.records(symbol,"paper_entry_event")
               if event["payload"]["ref"] == order["id"]}
    assert set(history) == {"reserved", "first_book", "qualified_book", "opened"}
    assert "private broker details" not in str(history)
    assert history["first_book"]["book"]["source"] == "Webull"
    assert history["first_book"]["book"]["gate"] == "missing_size"
    assert history["qualified_book"]["book"]["source"] == "Schwab"
    assert history["qualified_book"]["book"]["contract"] == order["contract"]
    assert history["qualified_book"]["book"]["ask"] == order["entry_ask"]
    assert history["opened"]["quantity"] == 1
    with journal.connection() as db:
        report = session_report(db, journal.sql, symbol, time_or_none(order["origin"]).date())
    intent = next(i for i in report["intents"] if i["family"] == family)
    assert intent["first_book_gate"] == "missing_size" and intent["entry_source"] == "Schwab"
    assert intent["quantity"] == 1 and intent["entry_ask"] == order["entry_ask"]
    assert any(row["family"] == family and row["selected"] == order["contract"] for row in report["rankings"])


def test_wide_book_never_claims_a_qualifying_price(tmp_path,monkeypatch):
    rows, _, journal = replay(tmp_path,monkeypatch,"SPY",BASELINE,"wide_quote",finish_window=True)
    assert rows[0]["state"] == "SKIPPED"
    history = {event["payload"]["stage"]:event["payload"] for event in journal.records("SPY","paper_entry_event")}
    assert set(history) == {"reserved", "first_book", "skipped"}
    assert history["first_book"]["book"]["gate"] == "wide_spread"
    assert history["skipped"]["reason"] == rows[0]["reason"]


@pytest.mark.parametrize("premium,expected", [(None,"missing"), (-100,"opposing"), (100,"uncalibrated")])
def test_opening_counterfactual_keeps_other_gates(monkeypatch,premium,expected):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED","false")
    ctx, read, base = opening_inputs()
    base["flow"] = {}
    rows = [] if premium is None else [{"time":(ctx.now-timedelta(minutes=1)).isoformat(),"net_premium_usd":premium}]
    plan = evaluate(ctx,read,base,[ZONE,*TARGETS],minute_flow=Feed(Snapshot(rows,dict(symbol="SPY",interval="1m"),ctx.now)))
    plan["scan_at"] = ctx.now.isoformat()
    saved = summary("evaluated", plan=base,kli=plan,source="Webull",now=ctx.now)["kli_opening_diagnostics"]
    assert saved["flow_condition"] == expected and saved["price_only_confirmed"]
    assert not saved["shadow_setup_passed"] and "score" in saved["independent_blocks"]
    assert not plan["contract_recommendation"] and plan["status"] in {"GET READY","REVERSAL WATCH"}


def test_dec15_archived_spy_rejections_preserve_the_best_priced_near_money_ratio():
    from paper_evidence import _best_rejected_ratio
    item = {"near_money": True, "eligible": False}
    row = dict(rank_mode="paper_atm", status="unavailable", gate="Stale quote",
               evaluated=[dict(item, risk_reward=1.040706), dict(item, risk_reward=.963),
                          dict(item, risk_reward=2, near_money=False), dict(item, risk_reward=None)])
    assert _best_rejected_ratio(row) == 1.0407
    assert _best_rejected_ratio(dict(row, best_rejected_reward_risk=1.11815)) == round(1.11815, 4)
    assert _best_rejected_ratio(dict(row, status="qualified")) is None
    assert _best_rejected_ratio(dict(row, evaluated=[dict(item, risk_reward="NaN")])) is None


def test_archived_spx_risk_does_not_disappear_behind_stale_or_leak_raw_books(tmp_path):
    from contract_recommendation import OUTSIDE_NEAR_MONEY
    from paper_engine import PaperLedger
    from paper_scan_health import save, worker_status
    from research_journal import Journal
    from structural_risk import SIZE_REASONS

    journal = Journal(tmp_path/"audit.sqlite", dsn="")
    PaperLedger(journal).start(NOW)
    risk = SIZE_REASONS["per_trade_risk"]
    old = dict(version=3, entry_status="ENTER SHORT", status="unavailable", evaluated_count=30,
               selected_contract=None, gate="Stale quote", omitted_evaluated_count=29,
               evaluated_gates={"Stale quote":20, OUTSIDE_NEAR_MONEY:8, risk:2},
               evaluated=[{"contract":"private broker details"}])
    scan = dict(phase="evaluated", scan_grants=["paper"], families={"kli":"setup rejected"},
                _paper_rank_attempts={KLI:old})
    save(journal, [("SPX", NOW, scan)])
    with journal.connection() as db:
        record, = session_report(db, journal.sql, "SPX", NOW.date())["rankings"]
    assert record["near_money_rejections"] is None
    assert "20 × Stale quote" in record["all_rejections"] and f"2 × {risk}" in record["all_rejections"]
    assert record["evaluated"] == 30 and record["omitted"] == 29
    current = dict(old, near_money_gates={"Missing executable two-sided size.":2, "private broker details":4})
    later = NOW + timedelta(seconds=1)
    save(journal, [("SPX", later, dict(scan, _paper_rank_attempts={KLI:current}))])
    data = worker_status(journal, "SPX", later)
    assert "private broker details" not in str(data)
    assert "2 × Missing executable two-sided size." in data["families"]["kli"]["near_money_rejections"]


def test_trend_opening_removes_only_flow_wait_with_no_synthetic_score():
    ctx, _, base = opening_inputs()
    base.update(detected=ctx.now.isoformat(), session=str(ctx.session), source="Webull", symbol="SPY", score=44,
                entry_minimum=60, missing=["Directional options-flow confirmation."], blocks=["Price and options flow disagree."],
                flow_diagnostics={"5m":{"status":"fresh","confirmation":"contrary"}},
                confirmation_modes={"status":"WAIT","reasons":[
                    "Three consecutive aligned 1m net premium bins above the participation floor required.",
                    "Three synchronized observed footprint deltas in the setup direction required."]})
    result = summary("evaluated", plan=base, early=base, source="Webull", evaluated=True, now=ctx.now)
    views = result["opening_trend_diagnostics"]
    assert views["original"]["flow_wait"] and views["original"]["confirmation"] == "contrary"
    assert views["original"]["score"] == views["early"]["score"] == 44
    assert views["early"]["flow_wait"] and views["early"]["other_gate_count"] == views["original"]["other_gate_count"] == 1
    assert "footprint" in views["early"]["other_gates"][0]
    assert "disagree" in views["original"]["other_gates"][0]
    assert len(base["confirmation_modes"]["reasons"]) == 2 and base["missing"]
    later = ctx.now + timedelta(minutes=21)
    base["detected"] = later.isoformat()
    assert "opening_trend_diagnostics" not in summary(
        "evaluated", plan=base, early=base, source="Webull", evaluated=True, now=later)
