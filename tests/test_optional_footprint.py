"""No-subscription entries retain every independent execution and risk check."""
from unittest.mock import Mock

import pytest

from early_flow import confirmation
from footprint_policy import DISABLED, footprint_enabled
from kli_engine import evaluate
from paper_learning import _futures_probe
from research_journal import Journal
from settings import Settings
from tests.test_entry_modes import NOW, sample
from tests.test_kli_engine import CLOSE, MINUTE, TARGETS, ZONE, inputs, makebar
from tests.test_kli_opening_worker import opening_inputs
from tradytics_feed import Feed, Snapshot
from webull_feed import WebullFeedStore


@pytest.fixture(autouse=True)
def no_subscription(monkeypatch):
    monkeypatch.delenv("QD_FOOTPRINT_ENABLED", raising=False)


def test_disabled_by_default_never_calls_paid_endpoints():
    assert footprint_enabled() is False
    client = Mock(side_effect=AssertionError("Unexpected paid API request"))
    store = WebullFeedStore(Settings(), adapter_factory=client)
    try:
        assert store.stock_footprint("SPY").error.status == "FOOTPRINT DISABLED"
        assert store._read_footprint("QQQ")["QQQ"].status == "FOOTPRINT DISABLED"
        key = ("ESZ6", str(CLOSE.date()))
        assert store._read_futures_footprint(key)[key].status == "FOOTPRINT DISABLED"
        price_key = ("ES", str(CLOSE.date()))
        entry = store._entry("futures", price_key)
        entry.feed = Feed(Snapshot({"contract":"ESZ6","points":[{"time":CLOSE.isoformat(),"delta":None}]},
                                   {"symbol":"ESZ6","delay_minutes":0}, CLOSE))
        entry.due = float("inf")
        store._futures_contracts[price_key] = "ESZ6"
        feed = store.futures_activity("ES", CLOSE, CLOSE.date())
        assert feed.snapshot and feed.obj["footprint_status"] == "FOOTPRINT DISABLED"
        assert not store._entries["futures_footprint"]
        assert not client.called
    finally:
        store.close()


@pytest.mark.parametrize("side", [-1, 1])
def test_early_can_confirm_without_footprint_using_price_and_premium(side):
    plan, flow, _, bars = sample(side)
    result = confirmation(plan, NOW, flow, [], "Unavailable", bars)
    assert result["status"] == "EARLY PAPER CANDIDATE" and result["reasons"] == []
    assert result["early"]["CVD"] == "Disabled" and result["early"]["CVD source"] == DISABLED
    # Previously cached opposing footprint must also be ignored when the product is off.
    points = [{"time":(NOW-i*MINUTE).isoformat(),"delta":-side*100} for i in (2,1,0)]
    assert confirmation(plan, NOW, flow, points, "Old footprint", bars) == result


@pytest.mark.parametrize("fault", ["flow", "delayed", "quote", "score", "risk", "momentum", "reward"])
def test_no_footprint_still_rejects_other_entry_failures(fault):
    plan, flow, _, bars = sample()
    if fault == "flow": flow = Feed()
    if fault == "delayed": flow.snapshot.meta["delay_minutes"] = 15
    if fault == "quote": plan["option_quote"] = {"ready":False}
    if fault == "score": plan["score"] = 59
    if fault == "risk": plan["blocks"] = ["Stop too wide"]
    if fault == "momentum": bars[-1]["close"] = bars[-2]["close"]
    if fault == "reward": plan["rr"] = .5
    result = confirmation(plan, NOW, flow, [], "Unavailable", bars)
    assert result["status"] != "EARLY PAPER CANDIDATE" and result["reasons"]
    assert not any("footprint" in r.lower() for r in result["reasons"])


def ranker(monkeypatch):
    rank = Mock(side_effect=lambda c,p,r,track: dict(p,contract_recommendation={
        "status":"qualified","selected":{"cost":250},"simulated":False,"daily_capacity_verified":True}))
    monkeypatch.setattr("decision_flow.finalize_contract", rank)
    return rank


def test_kli_uses_two_completed_price_closes_without_awarding_cvd(monkeypatch):
    rank = ranker(monkeypatch)
    ctx, read, base, one = inputs()
    read["candles"][-2] = makebar(CLOSE-2*MINUTE,100.2,100.01,100.45,100.4)
    read["candles"][-1] = makebar(CLOSE-MINUTE,100.4,100.32,100.55,100.46)
    ctx.chart_quote["price"] = 100.46
    base["movement_v3"]["features"]["footprint_pressure"] = -.99
    plan = evaluate(ctx, read, base, [ZONE,*TARGETS], minute_flow=one)
    assert plan["status"] == "ENTER LONG" and plan["confirmation_mode"] == "2x1m"
    assert plan["footprint_enabled"] is False and plan["evidence"]["cvd"] == 0
    assert plan["score"] >= 60 and plan["rule_version"] == "KLI.1-no-footprint"
    assert rank.call_count == 1


def test_opening_exception_uses_price_but_keeps_score_and_time_limits(monkeypatch):
    rank = ranker(monkeypatch)
    ctx, read, base = opening_inputs()
    # Strong independent dealer evidence gets this candidate over the existing score floor.
    base.update(gex=20, gamma_at=ctx.now.isoformat())
    plan = evaluate(ctx, read, base, [ZONE,*TARGETS], minute_flow=Feed())
    assert plan["status"] == "ENTER LONG" and plan["opening_fallback"]
    assert plan["rule_version"] == "KLI.1-opening-price" and plan["evidence"]["cvd"] == 0
    base.update(gex=None, gamma_at=None)
    weak = evaluate(ctx, read, base, [ZONE,*TARGETS], minute_flow=Feed())
    assert weak["status"] == "GET READY" and weak["score"] < 60
    ctx, read, base = opening_inputs(30)
    base.update(gex=20, gamma_at=ctx.now.isoformat())
    assert evaluate(ctx, read, base, [ZONE,*TARGETS], minute_flow=Feed())["status"] == "REVERSAL WATCH"
    assert rank.call_count == 1


def test_daily_probe_reports_footprint_disabled_and_checks_price_independently(tmp_path):
    provider = Mock()
    provider._read_futures.side_effect = lambda key: {key:Snapshot(
        {"contract":key[0]+"Z6","points":[{"time":CLOSE.isoformat(),"close":7220}]},
        {"symbol":key[0]+"Z6","delay_minutes":0},CLOSE+16*MINUTE)}
    provider._read_futures_footprint.side_effect = AssertionError("Footprint is unsubscribed")
    journal = Journal(tmp_path/"desk.sqlite", dsn="")
    result = _futures_probe(journal, provider, str(CLOSE.date()), CLOSE+16*MINUTE)
    for root in ("ES", "MES"):
        assert result[root]["price"] == "verified" and result[root]["footprint"] == DISABLED
    assert provider._read_futures.call_count == 2 and not provider._read_futures_footprint.called


@pytest.mark.parametrize("symbol", ["SPY", "SPX", "QQQ"])
def test_standalone_no_footprint_replay_reaches_real_ranker_and_fill_worker(tmp_path, monkeypatch, symbol):
    from tests.test_standalone_fill_replay import replay
    from early_flow import EARLY
    positions, requested, journal = replay(tmp_path, monkeypatch, symbol, EARLY,
                                          "missing_pressure", footprint=False)
    opened = [r for r in positions if r["state"]=="OPEN" and r["track"]==EARLY]
    assert len(opened) == 1 and requested
    assert opened[0]["plan"]["footprint_enabled"] is False


def test_disabled_footprint_is_not_a_missing_confirmation_in_checklist():
    from movement_command import checklist
    from tests.test_movement_command import signal
    # A previously cached opposite CVD must not create a conflict after opting out.
    item = checklist(signal(), {"footprint_enabled":False,"status":"WAIT","direction":1})[2]
    assert item.status == "Supportive" and "Footprint disabled" in item.value
    assert "not an entry requirement" in item.meaning
    assert "both" not in item.next_check and "Footprint disabled" in item.observed
