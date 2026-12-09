from datetime import timedelta

import pytest

from kli_engine import evaluate
from kli_worker import record_scan
from research_journal import Journal
from tests.test_kli_opening_worker import TARGETS, ZONE, opening_inputs
from tradytics_feed import Feed, Snapshot


@pytest.mark.parametrize("net,state", [(None, "missing"), (0, "flat"), (-100, "opposing"), (100, "aligned")])
def test_opening_price_evidence_does_not_override_available_uncalibrated_flow(monkeypatch, net, state):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED", "false")
    ctx, read, base = opening_inputs()
    base["flow"] = {}  # Five-minute floor has not warmed up.
    rows = [] if net is None else [{"time": (ctx.now - timedelta(minutes=1)).isoformat(), "net_premium_usd": net}]
    minute = Feed(Snapshot(rows, {"interval": "1m", "symbol": "SPY"}, ctx.now))
    plan = evaluate(ctx, read, base, [ZONE, *TARGETS], minute_flow=minute)
    evidence = plan["opening_diagnostics"]
    assert evidence["version"] == 1 and evidence["stage"] == "confirmation_evaluated"
    assert evidence["flow_1m"] == ["missing", "missing", state]
    assert evidence["flow_5m"] == "missing" and evidence["flow_floor"] is None
    assert evidence["price_only_confirmed"] and evidence["standard_confirmed"] is None
    assert evidence["fallback_confirmed"] is (net is None)
    assert evidence["all_flow_missing"] is (net is None)
    assert plan["status"] == ("GET READY" if net is None else "REVERSAL WATCH")
    assert plan["score"] < 60 and not plan["contract_recommendation"]


def test_prior_five_minute_opposition_recorded_independently(monkeypatch):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED", "false")
    ctx, read, base = opening_inputs()
    start = ctx.now - timedelta(minutes=9)
    read["flow"] = Feed(Snapshot([{"time": start.isoformat(), "net_premium_usd": -500}],
                                 {"symbol": "SPY", "interval": "5m"}, ctx.now))
    result = evaluate(ctx, read, base, [ZONE, *TARGETS], minute_flow=Feed())
    evidence = result["opening_diagnostics"]
    assert evidence["flow_1m"] == ["missing"] * 3 and evidence["flow_5m"] == "opposing"
    assert evidence["price_only_confirmed"] and not evidence["fallback_confirmed"]
    assert result["status"] == "REVERSAL WATCH"


def test_missing_price_and_no_reaction_do_not_assert_failed_confirmation():
    ctx, read, base = opening_inputs()
    stale = dict(base, quote_at=(ctx.now - timedelta(seconds=31)).isoformat())
    blocked = evaluate(ctx, read, stale, [ZONE, *TARGETS], minute_flow=Feed())
    assert blocked["opening_diagnostics"] == {"stage": "cash_inputs", "version": 1}
    quiet = evaluate(ctx, read, base, [ZONE, *TARGETS], frozen_zones=[], minute_flow=Feed())
    assert quiet["opening_diagnostics"] == {"stage": "looking_for_reaction", "version": 1}


def test_after_opening_window_keeps_standard_confirmation():
    ctx, read, base = opening_inputs(30)
    plan = evaluate(ctx, read, base, [ZONE, *TARGETS], minute_flow=Feed())
    assert "opening_diagnostics" not in plan
    assert plan["status"] == "REVERSAL WATCH"
    assert "opening_broker" not in plan["confirmations"]


def test_scan_journals_diagnostics_and_exact_selected_quote_without_forcing_entry(tmp_path, monkeypatch):
    ctx, read, base = opening_inputs()
    ctx.scope = "0 DTE"
    journal = Journal(tmp_path / "desk.sqlite", dsn="")
    plan = evaluate(ctx, read, base, [ZONE, *TARGETS], frozen_zones=[], minute_flow=Feed())
    selected = dict(contract="SPY261124C00100000", source="Webull", quote_at=ctx.now.isoformat(),
                    received_at=ctx.now.isoformat(), bid=1.01, ask=1.04, bid_size=7, ask_size=3,
                    delay_minutes=0, multiplier=100)
    plan["contract_recommendation"] = {"status": "developing", "selected": selected}
    monkeypatch.setattr("kli_engine.build_kli", lambda *_: plan)
    record_scan(journal, ctx, read, base, {"history", "monitor"}, get_now=lambda: ctx.now)
    row, = journal.records("SPY", "kli_scan")
    result = row["payload"]
    assert result["opening_diagnostics"] == plan["opening_diagnostics"]
    assert result["contract_recommendation"]["selected"] == selected
    # Older payloads lack diagnostics. Re-reading one must not add a measurement.
    older = dict(plan)
    older.pop("opening_diagnostics")
    monkeypatch.setattr("kli_engine.build_kli", lambda *_: older)
    again = record_scan(journal, ctx, read, base, {"history", "monitor"}, get_now=lambda: ctx.now)
    assert "opening_diagnostics" not in again
    assert len(journal.records("SPY", "kli_scan")) == 1
    assert not journal.records("SPY", "kli_paper_entry")


def test_each_scan_keeps_its_opening_observation_when_the_kli_id_repeats(tmp_path, monkeypatch):
    from paper_scan_health import save, summary
    ctx, read, base = opening_inputs()
    ctx.scope = "0 DTE"
    base["flow"] = {}
    closed = ctx.now
    journal = Journal(tmp_path / "opening.sqlite", dsn="")
    for seconds, premium in [(0, 100), (3, -200)]:
        ctx.now = closed + timedelta(seconds=seconds)
        minute = Feed(Snapshot([{"time": (closed - timedelta(minutes=1)).isoformat(), "net_premium_usd": premium}],
                               {"symbol": "SPY", "interval": "1m"}, ctx.now))
        current = evaluate(ctx, read, base, [ZONE, *TARGETS], minute_flow=minute)
        current["opening_diagnostics"]["provider_message"] = "private-diagnostic"
        monkeypatch.setattr("kli_engine.build_kli", lambda *_: current)
        kli = record_scan(journal, ctx, read, base, {"monitor", "history"}, get_now=lambda: ctx.now)
        event = summary("evaluated", plan=base, kli=kli, source="Webull", now=ctx.now)
        save(journal, [("SPY", ctx.now, dict(event, scan_grants=["paper"]))])
    assert len(journal.records("SPY", "kli_scan")) == 1
    events = sorted(journal.records("SPY", "paper_scan_event"), key=lambda r: r["origin"])
    evidence = [r["payload"]["kli_opening_diagnostics"] for r in events]
    assert [r["net_1m"] for r in evidence] == [[None, None, 100], [None, None, -200]]
    assert [r["flow_1m"][-1] for r in evidence] == ["aligned", "opposing"]
    assert all("provider_message" not in r for r in evidence)
    assert not journal.records("SPY", "kli_paper_entry")


@pytest.mark.parametrize("case", ["legacy", "demo", "outside_window", "other_ticker", "other_scan", "unknown_version"])
def test_scan_omits_unverified_opening_evidence(case):
    from paper_scan_health import summary
    ctx, _, base = opening_inputs(30 if case == "outside_window" else 9)
    kli = dict(source="Webull", session=str(ctx.session), scan_at=ctx.now.isoformat(), symbol="SPY",
               opening_diagnostics={"version": 1, "stage": "cash_inputs"})
    if case == "legacy":
        del kli["opening_diagnostics"]
    elif case == "demo":
        base["demo"] = True
    elif case == "other_ticker":
        kli["symbol"] = base["symbol"] = "AAPL"
    elif case == "other_scan":
        kli["scan_at"] = (ctx.now - timedelta(seconds=1)).isoformat()
    elif case == "unknown_version":
        kli["opening_diagnostics"]["version"] = 2
    event = summary("evaluated", plan=base, kli=kli, source="Webull", now=ctx.now)
    assert "kli_opening_diagnostics" not in event
