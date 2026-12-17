from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from contract_sources import contract_chain
from futures_proxy import standalone_footprint_health
from market_session import rth_bounds
from paper_engine import BASELINE, PaperLedger, dump, ranking_capacity, stamp
from paper_evidence import EVENT, session_report
from paper_scan_health import save, summary
from paper_session_profile import capture, distribution, print_bins, profile_test
from research_journal import Journal
from tests.test_contract_sources import EXP, NOW as QUOTE_TIME, chain_feed
from tests.test_paper_scan_health import NOW
from tradytics_feed import Feed, FeedError, Snapshot

MINUTE = timedelta(minutes=1)


def test_scan_keeps_exact_displayed_quote_depth_without_implying_selection():
    from option_quotes import option_review
    from paper_evidence import stages

    receipt = QUOTE_TIME + timedelta(seconds=2)
    sample = dict(chain_feed().rows[0], bid_size=6, ask_size=2, delay_minutes=None)
    feed = Feed(Snapshot([sample], {"symbol":"SPX", "delay_minutes":0}, receipt))
    quote = option_review(feed, "Schwab", "SPX", EXP, 7000., 1, receipt)
    plan = {"option_quote":quote}
    stage = stages(plan, "SPX", receipt)
    assert stage["contract"] == "SPXW261127C07000000" and stage["selected"] is False
    assert stage["quote_within_window"] and stage["quote_book"] == {
        "bid":12.1, "ask":12.25, "bid_size":6, "ask_size":2, "multiplier":100,
        "received_at":receipt.isoformat(), "delay_minutes":None, "feed_delay_minutes":0}
    assert not stages(plan, "SPX", receipt+MINUTE)["quote_within_window"]
    assert stages(plan, "SPY", receipt)["quote_book"] is None

    # Never repair a sparse selected quote using the unrelated displayed book.
    plan["contract_recommendation"] = {"selected":{
        "contract":"SPXW261127C07005000", "source":"Webull", "bid":1.5, "ask":1.6, "quote_at":QUOTE_TIME.isoformat()}}
    ranked = stages(plan, "SPX", receipt)
    assert ranked["quote_book"]["ask"] == 1.6
    assert ranked["quote_book"]["ask_size"] is None and ranked["quote_book"]["received_at"] is None

    for observation in (quote, plan["contract_recommendation"]["selected"]):
        for received in (QUOTE_TIME-MINUTE, receipt+MINUTE):
            observation["received_at"] = received.isoformat()
            audited = stages({"option_quote":quote} if observation is quote else plan, "SPX", receipt)
            assert audited["quote_book"] is None and audited["quote_received_at"] == received.isoformat()


def test_scan_explains_model_veto_and_opening_fallback_without_footprint():
    result = summary("evaluated", evaluated=True, early={
        "blocks":["Both price-path models estimate negative expectancy after the modeled cost."]},
        kli={"reasons":["Tradytics flow unavailable. Opening exception needs two completed closes holding the level, "
                        "directional momentum and breakout participation."]})
    assert result["original_reasons"] == ["Both price-path models have negative upper expectancy bounds"]
    assert "footprint" not in result["kli_reasons"][0].lower()
    assert "two closes" in result["kli_reasons"][0]


def test_research_quote_samples_keep_missing_depth_and_enforce_receipt_clock():
    from option_quotes import observed_option_samples

    sample = dict(chain_feed().rows[0], bid_size=None, ask_size=4)
    now = QUOTE_TIME + timedelta(seconds=2)
    def samples(received, market):
        feed = Feed(Snapshot([dict(sample, updated_at=market.isoformat())],
                             {"symbol":"SPX", "delay_minutes":0}, received))
        return observed_option_samples(feed, "Schwab", "SPX", EXP, now, max_age=30, paused=False)
    book, = samples(now, QUOTE_TIME)
    assert (book["source"], book["bid_size"], book["ask_size"]) == ("Schwab", None, 4)
    assert book["received_at"] == now.isoformat() and book["updated_at"] == QUOTE_TIME.isoformat()
    assert samples(now+MINUTE, QUOTE_TIME) == []
    assert samples(QUOTE_TIME, now) == []


@pytest.mark.parametrize("age,receipt", [(65, 0), (30, 0), (1, 1)])
def test_stale_or_future_primary_falls_through_to_verified_broker(age, receipt):
    secondary = chain_feed()
    row = secondary.rows[0]
    now = QUOTE_TIME
    def feed(q, t):
        return Feed(Snapshot([{**row, "updated_at": q.isoformat()}], {"symbol": "SPX", "delay_minutes": 0}, t))
    primary = feed(now-timedelta(seconds=age), now+timedelta(seconds=receipt))
    good = feed(now, now)
    ctx = SimpleNamespace(ticker="SPX", now=now, option_max_age=120, preview=False, paused=False,
                          has_webull_options=True, option_chain=Mock(return_value=(primary, "Webull")),
                          schwab_store=Mock())
    ctx.schwab_store.get.return_value = good
    assert contract_chain(ctx, EXP, "call", broker_only=True) == (good, "Schwab")


def test_capacity_uses_independent_ledger_clock_but_rejects_genuine_stale_heartbeat(tmp_path):
    journal = Journal(tmp_path/"book", dsn="")
    book = PaperLedger(journal)
    book.start(NOW)
    with journal.connection() as db:
        book.set_meta(db, "heartbeat", stamp(NOW + timedelta(seconds=3)))
    assert ranking_capacity(journal, NOW, BASELINE)[1] == "Waiting for a current paper worker heartbeat"
    assert ranking_capacity(journal, lambda: NOW + timedelta(seconds=4), BASELINE) == (None, "", (None, 2))
    assert ranking_capacity(journal, lambda: NOW + timedelta(minutes=3), BASELINE)[1] == "Waiting for a current paper worker heartbeat"


def test_footprint_status_verifies_independent_contract_receipt_and_denial():
    rows = [{"time": (NOW-i*MINUTE).isoformat(), "delta": 1, "volume": 10} for i in (2,1,0)]
    data = Feed(Snapshot({"points": rows}, {"symbol": "ESZ6", "delay_minutes": 0}, NOW))
    assert standalone_footprint_health(data, "ES", "ESZ6", NOW, NOW)["status"] == "aligned"
    assert standalone_footprint_health(data, "MES", "ESZ6", NOW, NOW)["status"] == "unverified"
    denied = Feed(error=FeedError("FOOTPRINT ACCESS DENIED", "Rejected"))
    assert standalone_footprint_health(denied, "ES", "ESZ6", NOW, NOW)["status"] == "denied"


def test_rth_profile_requires_complete_coverage_and_never_uses_subsequent_volume():
    first = NOW - 3*MINUTE
    bars = {first+i*MINUTE: dict(open=100+i, high=100+i, low=100+i, close=100+i, vwap=None, volume=1)
            for i in range(3)}
    prints = {t: {str(b["close"]): 2} for t,b in bars.items()}
    prints[NOW] = {"900": 10000}
    exact = distribution(bars, prints, first, NOW, .25)
    assert exact["poc"] == 100 and exact["volume"] == 6 and exact["method"] == "volume at price"
    del prints[first]
    assert distribution(bars, prints, first, NOW, .25)["method"] == "minute-bar approximation"
    del bars[first]
    assert distribution(bars, prints, first, NOW, .25) is None
    hidden = Feed(Snapshot({"points": []}, {"symbol": "SPY", "delay_minutes": 0}, NOW+MINUTE))
    assert print_bins(hidden, "SPY", NOW) == {}


def test_spx_proxy_requires_same_minute_and_uses_native_reaction_prices(tmp_path):
    day = NOW.date()
    opened, _ = rth_bounds(day)
    journal = Journal(tmp_path/"book", dsn="")
    def bar(t, c):
        return dict(time_utc=t.isoformat(), open=c, high=c+1, low=c-1, close=c, volume=3)
    rows = [bar(opened+i*MINUTE, 100+i) for i in range(6)]
    at = opened+6*MINUTE
    ctx = SimpleNamespace(ticker="SPX", price_provider="Schwab", preview=False, paused=False,
                          session=day, now=at, journal=journal, webull_store=None)
    read = dict(bars_usable=True, bars=Feed(Snapshot([], {}, at)), candles=rows, minute_close=at)
    assert "unavailable" in capture(ctx, read, {})["coverage"]
    points = [{**bar(opened+i*MINUTE, 110+i), "time": (opened+(i+1)*MINUTE).isoformat()} for i in range(6)]
    def use(points):
        read.setdefault("paper_futures_bars", {})["ES"] = Feed(Snapshot({"contract":"ESZ6", "points":points},
                                     {"symbol":"ESZ6","delay_minutes":0}, at))
    use(points[:-1])
    assert "do not match" in capture(ctx, read, {})["coverage"]
    use(points)
    result = capture(ctx, read, {"original": {"direction":1, "setup":"Breakout and retest"}})
    assert result["instrument"] == "ESZ6" and result["basis"] == 10
    assert result["developing"]["minutes"] == 4 and result["prior"] is None
    read["paper_futures_bars"] = {"MES": Feed(Snapshot({"contract":"MESZ6", "points":points},
                                      {"symbol":"MESZ6","delay_minutes":0}, at))}
    assert capture(ctx, read, {})["instrument"] == "MESZ6"
    values = {"poc":108, "vah":110, "val":107, "nodes":[116]}
    test = profile_test(values, [dict(close=111),dict(close=112,low=110)], {"direction":1, "setup":"Breakout and retest"}, 10)
    assert test["supported"] and test["boundary"] == 100 and test["room_points"] == 4


def test_december_style_rejection_visible_without_fills_or_ml(tmp_path):
    journal = Journal(tmp_path/"book", dsn="")
    PaperLedger(journal).start(NOW)
    plan = {"symbol":"SPY", "status":"GET READY", "score":95, "setup":"Breakout close",
            "missing":["Probability estimates differ materially between the scenario models."],
            "option_quote":{"contract":"SPY261204P00728000", "quote_at":(NOW-timedelta(seconds=65)).isoformat()},
            "contract_recommendation":{"reason":"Stale quote","status":"unavailable", "daily_capacity_verified":False,
                                   "capacity_issue":"Waiting for a current paper worker heartbeat"}}
    data = {"plan": plan, "model": {"p_tp1":.034, "baseline_p_tp1":.334}, "decision_status":"GET READY",
            "paper_only":True, "paper_producer":"standalone", "entry_alert_id":None}
    journal.insert("dec4", "SPY", "candidate", "0 DTE", NOW, data)
    with journal.connection() as db:
        report = session_report(db, journal.sql, "SPY", NOW.date())
    assert report["scan_count"] == 0 and report["intents"] == []
    row, = report["candidates"]
    assert row["quote_age_s"] == 65 and row["capacity_verified"] is False and row["rank_gate"] == "Stale quote"
    assert row["model_tp1"] == .034 and row["baseline_tp1"] == .334 and not row["queued"]
    assert row["gates"] == ["Probability models disagree"]


def test_immutable_scans_exact_ledger_join_and_shadow_accounting(tmp_path):
    journal = Journal(tmp_path/"book",dsn="")
    PaperLedger(journal).start(NOW)
    ref = "entry:example"
    code = "SPY261204P00728000"
    plan = {"symbol":"SPY", "paper_intent_id":ref, "status":"ENTER SHORT", "entry_bar":NOW.isoformat(),
            "setup":"Breakout close", "direction":-1, "entry":100, "tp1":99, "stop":101, "hold":3}
    event = summary("evaluated", plan=plan, early=plan, evaluated=True, now=NOW, source="Schwab")
    event.update(scan_grants=["monitor","paper"], session_profile={"instrument":"SPY","prior":{"method":"volume at price"},
                 "tests":{"original":{"prior":{"supported":False}}}})
    later = summary("no_prices", now=NOW+MINUTE, source="Schwab")
    later.update(scan_grants=["monitor","paper"], bar_at=(NOW+MINUTE).isoformat(),
                 observed_bar={"open":100, "high":100, "low":98, "close":99})
    save(journal,[("SPY",NOW,event), ("SPY", NOW+MINUTE,later), ("SPY",NOW,event)])
    assert len(journal.records("SPY", EVENT)) == 2
    trade = {"symbol":"SPY", "track":BASELINE, "state":"CLOSED","opened":stamp(NOW+timedelta(seconds=3)),
             "entry_ask":3, "contract":code, "fills":[{"pnl":-15}]}
    with journal.connection() as db:
        db.execute("INSERT INTO qd_paper_trade VALUES (?,?,?,?,?,?)",
                   (ref, stamp(NOW), str(NOW.date()), stamp(NOW+MINUTE), "CLOSED", dump(trade)))
        report = session_report(db,journal.sql,"SPY",NOW.date())
        assert report["scan_count"] == 2 and report["setups"][0]["underlying_path"] == "target_first"
        intent, = report["intents"]
        assert (intent["state"],intent["contract"],intent["queue_to_fill_s"]) == ("filled",code,3)
        assert report["comparison"][0]["excluded_losers"] == 1 and report["comparison"][0]["baseline_net"] == -15
        assert report["comparison"][1]["matched_closed"] == 0
        trade.update(state="SKIPPED",reason="Executable ask exceeds the ranked entry limit")
        db.execute("UPDATE qd_paper_trade SET state='SKIPPED',body=? WHERE id=?", (dump(trade),ref))
        rejected, = session_report(db,journal.sql,"SPY",NOW.date())["intents"]
        assert rejected["state"] == "fill rejected" and rejected["reason"] == trade["reason"]


def test_partial_minute_cannot_turn_a_rejection_into_a_known_winner():
    from paper_evidence import setup_review
    at = NOW + timedelta(seconds=20)
    stage = dict(setup="Breakout close", entry_bar=NOW.isoformat(), direction=1, entry=100,
                 stop=99, target=101, hold=2)
    def scan(end, hi):
        return (end, {"source":"Schwab", "bar_at":end.isoformat(), "observed_bar":{
            "open":100, "close":100, "low":100, "high":hi}})
    first = (at, {"source":"Schwab","families":{"original":"setup rejected"}, "stages":{"original":stage}})
    rows = setup_review([first, scan(NOW+MINUTE, 101), scan(NOW+2*MINUTE, 102)])
    assert rows[0]["underlying_path"] == "ambiguous partial minute"
    assert rows[0]["complete_minutes"] == 0


def test_stale_watchlist_never_adds_to_permanent_scan_history(tmp_path):
    journal = Journal(tmp_path/"book", dsn="")
    data = summary("stale_watchlist")
    save(journal,[("SPY", NOW, {**data, "scan_grants":["monitor","paper"]})])
    assert not journal.records("SPY", EVENT)
