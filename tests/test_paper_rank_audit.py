from datetime import timedelta
from types import SimpleNamespace

import pytest

import contract_recommendation as ranking
from decision_flow import finalize_contract
from paper_engine import BASELINE, EARLY, KLI
from paper_rank_audit import KIND
from paper_scan_health import save
from research_journal import Journal
from tests.test_contract_recommendation import NOW, PLAN, inputs
from tests.test_standalone_fill_replay import replay
from tradytics_feed import Feed, FeedError, Snapshot


def test_rejected_and_accepted_broker_books_survive_deduplication(inputs, monkeypatch):
    ctx, _ = inputs
    ctx.paper_rank_attempts = {}
    ctx.monitor_features = ("monitor", "paper")
    ctx.paper_risk_clock = lambda: NOW
    exp = NOW.date().isoformat()
    code = "SPY261124C00099000"
    listing = Feed(Snapshot([{"symbol":"SPY", "expiry":exp}], {"symbol":"SPY"}, NOW))
    monkeypatch.setattr(ranking, "contract_expirations", lambda _: listing)
    def chain(source, bid, ask):
        row = dict(contract=code, symbol="SPY", type="call", strike=99, expiry=exp, multiplier=100,
                   standard=True, bid=bid, ask=ask, bid_size=4, ask_size=3, iv=.24,
                   updated_at=NOW.isoformat(), delay_minutes=0)
        return Feed(Snapshot([row], {"symbol":"SPY", "expiry":exp, "delay_minutes":0}, NOW))
    monkeypatch.setattr(ranking, "contract_chain", lambda *a, **kw:(chain("Webull",.95,1.07),"Webull"))
    ctx.schwab_store = SimpleNamespace(get=lambda *a, **kw:chain("Schwab",1.00,1.02))
    monkeypatch.setattr("paper_engine.ranking_capacity", lambda *a:(1000.,None))
    displayed = dict(source="Webull", contract="SPY261124C00100000", bid=1.10, ask=1.15, ask_size=None,
                     quote_at=(NOW-timedelta(seconds=3)).isoformat(), received_at=NOW.isoformat())
    plan = {**PLAN, "tp1":101.4, "rank_contracts":True, "structural_risk":True, "option_quote":displayed}
    final = finalize_contract(ctx, plan, {})
    assert final["option_quote"]["source"] == "Schwab" and len(final["contract_recommendation"]["candidates"]) == 1
    trace = ctx.paper_rank_attempts[BASELINE].record()
    assert trace["displayed"]["contract"] == displayed["contract"] and trace["displayed"]["ask_size"] is None
    assert trace["evaluated_count"] == 2 and trace["universe_coverage"] == "unverified"
    first, second = trace["evaluated"]
    assert first["contract"] == second["contract"] == code
    assert (first["source"], first["eligible"], first["bid"], first["ask"]) == ("Webull", False, .95, 1.07)
    assert first["risk_reward"] < 1.35 and "1.35" in first["gate"]
    assert (second["source"], second["eligible"], second["bid"], second["ask"]) == ("Schwab", True, 1., 1.02)
    assert second["risk_reward"] > 1.35 and second["gate"] is None
    assert second["bid_size"] == 4 and second["ask_size"] == 3
    assert second["quote_at"] == second["received_at"] == NOW.isoformat()
    assert trace["selected_contract"] == code and trace["status"] == "qualified"
    assert trace["elapsed_ms"] >= 0 and trace["started_at"] <= trace["finished_at"]


def test_no_listing_or_failed_chain_identified_separately(inputs, monkeypatch):
    ctx, _ = inputs
    ctx.paper_risk_clock = lambda: NOW
    ctx.paper_rank_attempts = {}
    ctx.schwab_store = None
    monkeypatch.setattr("paper_engine.ranking_capacity", lambda *a:(1000.,None))
    plan = {**PLAN, "rank_contracts":True}
    secret = "sensitive broker details"
    monkeypatch.setattr(ranking, "contract_chain", lambda *a, **kw:(Feed(error=FeedError("COOLDOWN", secret)), "Webull"))
    finalize_contract(ctx, plan, {})
    trace = ctx.paper_rank_attempts[BASELINE].record()
    assert trace["evaluated"] == [] and trace["gate"] == "No usable broker option chain for the listed expirations."
    assert len(trace["listings"]) == 3 and all(row["issue"] == "COOLDOWN" for row in trace["listings"])
    assert secret not in str(trace)
    monkeypatch.setattr(ranking, "contract_expirations", lambda _:Feed())
    finalize_contract(ctx, plan, {})
    trace = ctx.paper_rank_attempts[BASELINE].record()
    assert trace["listings"] == [] and trace["gate"] == "Waiting for a verified listing of expirations."


@pytest.mark.parametrize("symbol,family", [("SPX",KLI), ("SPY",BASELINE), ("QQQ",EARLY)])
def test_immutable_rank_trace_matches_paper_event_but_stays_out_of_status(tmp_path, monkeypatch, symbol, family):
    positions, _, journal = replay(tmp_path, monkeypatch, symbol, family)
    opened = next(r for r in positions if r["state"] == "OPEN" and r["track"] == family)
    event, = journal.records(symbol,"paper_scan_event")
    audit, = journal.records(symbol,KIND)
    health, = journal.records(symbol,"paper_scan_health")
    assert "rank_attempt_id" not in health["payload"] and "_paper_rank_attempts" not in health["payload"]
    assert event["payload"]["rank_attempt_id"] == audit["id"] and audit["payload"]["scan_id"] == event["id"]
    trace = audit["payload"]["attempts"][family]
    assert trace["entry_status"].startswith("ENTER") and trace["selected_contract"] == opened["contract"]
    assert trace["capacity_verified"] and trace["evaluated_count"] >= 1
    assert all("quote_at" in row and "received_at" in row for row in trace["evaluated"])


def test_stale_or_unpermitted_scan_cannot_save_books(tmp_path):
    journal = Journal(tmp_path/"q.sqlite", dsn="")
    payload = {"scan_grants":["paper", "monitor"], "phase":"stale_watchlist", "_paper_rank_attempts":{"Original":{}}}
    save(journal, [("SPX",NOW,payload), ("SPY",NOW,{**payload, "phase":"evaluated", "scan_grants":["monitor"]})])
    for symbol in ("SPX", "SPY"):
        assert not journal.records(symbol,KIND)
        assert "_paper_rank_attempts" not in journal.records(symbol,"paper_scan_health")[0]["payload"]


def test_fresh_display_does_not_supply_a_new_market_time_to_stale_ranked_rows(inputs, monkeypatch):
    ctx, get_chain = inputs
    ctx.paper_rank_attempts = {}
    ctx.paper_risk_clock = lambda: NOW
    ctx.schwab_store = None
    monkeypatch.setattr("paper_engine.ranking_capacity", lambda *a:(1000.,None))
    def stale_chain(*args, **kwargs):
        chain, source = get_chain(*args, **kwargs)
        for row in chain.rows:
            row["updated_at"] = (NOW-timedelta(seconds=41)).isoformat()
        return chain, source
    monkeypatch.setattr(ranking, "contract_chain", stale_chain)
    code = "SPY261124C00100000"
    display = dict(contract=code, source="Webull", quote_at=(NOW-timedelta(seconds=4)).isoformat(),
                   received_at=NOW.isoformat(), bid=.81, ask=.85, bid_size=12, ask_size=4)
    result = finalize_contract(ctx, {**PLAN, "rank_contracts":True, "option_quote":display}, {})
    trace = ctx.paper_rank_attempts[BASELINE].record()
    assert result["contract_recommendation"]["selected"] is None and trace["gate"] == "Stale quote"
    matching, = [row for row in trace["evaluated"] if row["contract"]==code]
    assert (trace["displayed"]["quote_age_seconds"], matching["quote_age_seconds"]) == (4, 41)
    assert matching["gate"] == "Stale quote" and matching["received_at"] == NOW.isoformat()
    assert trace["evaluated_count"] == 9


@pytest.mark.parametrize("state", ["stale primary", "primary usable", "primary error", "pinned"])
def test_private_audit_reconciles_each_actual_router_read(inputs, monkeypatch, state):
    from contract_sources import contract_chain
    from tests.test_contract_recommendation import quote_feed
    ctx, _ = inputs
    ctx.paper_rank_attempts = {}
    ctx.monitor_features = ("monitor", "paper")
    ctx.has_webull_options = True
    ctx.paper_risk_clock = lambda: NOW
    exp = NOW.date().isoformat()
    listing = Feed(Snapshot([{"symbol":"SPY", "expiry":exp}], {"symbol":"SPY"}, NOW))
    monkeypatch.setattr(ranking, "contract_expirations", lambda _: listing)
    monkeypatch.setattr(ranking, "contract_chain", contract_chain)
    monkeypatch.setattr("paper_engine.ranking_capacity", lambda *a:(1000., None))
    primary = quote_feed(0, ctx, "call")
    for row in primary.rows:
        row.update(bid_size=7, ask_size=5)
    saved = primary
    if state == "stale primary":
        for row in primary.rows:
            row["updated_at"] = (NOW-timedelta(seconds=41)).isoformat()
    elif state == "primary error":
        primary = Feed(error=FeedError("COOLDOWN", "sensitive server body"))
    elif state == "pinned":
        ctx.paper_option_chain_at_cutoff = ("SPY", exp, NOW, saved)
        ctx.paper_display_chain_reads = [(saved, "Webull", exp, "decision read", "display input")]
        primary = Feed(Snapshot(saved.rows, saved.snapshot.meta, NOW+timedelta(seconds=1)))
    secondary = quote_feed(0, ctx, "call", source="Schwab")
    for row in secondary.rows:
        row["bid_size"] = 4
    calls = []
    def read_primary(*a, **kw):
        calls.append("Webull")
        return primary, "Webull"
    def read_secondary(*a, **kw):
        calls.append("Schwab")
        return secondary
    ctx.option_chain = read_primary
    ctx.schwab_store = SimpleNamespace(get=read_secondary)
    display = dict(contract=saved.rows[1]["contract"], source="Webull")
    result = finalize_contract(ctx, {**PLAN, "rank_contracts":True, "option_quote":display}, {})
    assert result["contract_recommendation"]["status"] == "qualified"
    trace = ctx.paper_rank_attempts[BASELINE].record()
    assert calls == ["Webull", "Schwab"]
    assert trace["detail_scope"] == "execution evidence"
    assert trace["evaluated_count"] == sum(r["assessed"] for r in trace["routing"])
    assert 3 == trace["listings"][0]["returned"] == trace["routing"][-1]["returned"]
    if state == "stale primary":
        first, second = trace["routing"]
        assert trace["selected_source"] == "Schwab" and second["assessed"] == 3
        assert first["snapshot_state"] == "snapshot" and first["assessed"] == first["duplicate_skips"] == 0
        assert first["books"] and all(b["routing_gate"] == "Stale quote" for b in first["books"])
        assert all((b["quote_age_seconds"], b["bid_size"], b["ask_size"]) == (41, 7, 5) for b in first["books"])
        assert all(b["received_at"] == NOW.isoformat() for b in first["books"])
    elif state == "primary error":
        assert trace["routing"][0]["snapshot_state"] == "provider error"
        assert trace["routing"][0]["issue"] == "COOLDOWN" and "sensitive" not in str(trace)
    else:
        secondary_read = trace["routing"][-1]
        assert secondary_read["duplicate_skips"] > 0
        assert trace["selected_contract"] in {book["contract"] for book in secondary_read["books"]}
        assert secondary_read["assessed"] + secondary_read["duplicate_skips"] == secondary_read["returned"]
        if state == "pinned":
            display_read, later_cache, pinned, _ = trace["routing"]
            assert display_read["stage"] == "decision read" and not display_read["sent_to_ranker"]
            assert later_cache["receipt_at"] > trace["decision_at"] and not later_cache["sent_to_ranker"]
            assert pinned["stage"] == "retained decision snapshot" and pinned["assessed"] == 3


def test_private_trace_distinguishes_cash_expiry_from_option_expiry(inputs, monkeypatch):
    ctx, _ = inputs
    ctx.paper_rank_attempts = {}
    ctx.monitor_features = ("monitor", "paper")
    ctx.paper_risk_clock = lambda: NOW + timedelta(seconds=2)
    ctx.chart_quote["at"] = NOW-timedelta(seconds=28)
    monkeypatch.setattr("paper_engine.ranking_capacity", lambda *a:(1000., None))
    final = finalize_contract(ctx, {**PLAN, "rank_contracts":True}, {})
    trace = ctx.paper_rank_attempts[BASELINE].record()
    assert final["missing"][0] == trace["gate"] == ranking.CASH_EXPIRED_DURING_RANK
    assert trace["cash_quote_at"] == ctx.chart_quote["at"].isoformat()
    assert trace["cash_expires_at"] == trace["quote_check_at"] == (NOW+timedelta(seconds=2)).isoformat()
    assert trace["cash_expired_at_completion"] and trace["option_lifetime_seconds"] == 30
    assert trace["evaluated"] and all(b["option_expired_at_completion"] is False for b in trace["evaluated"])


@pytest.mark.parametrize("status,history,record,expected", [
    ("ENTER LONG", False, False, False), ("ENTER LONG", False, True, False),
    ("ENTER LONG", True, False, False), ("ENTER LONG", True, True, True),
    ("GET READY", True, True, False),
])
def test_wide_books_are_bounded_and_essential_venues_survive(inputs, monkeypatch, status, history, record, expected):
    from paper_rank_audit import MAX_EVALUATED_BOOKS, MAX_ROUTING_BOOKS, RankAttempt
    ctx, _ = inputs
    monkeypatch.setenv("QD_V3_RECORD", str(record))
    ctx.monitor_features = ("monitor", "paper", "history") if history else ("monitor", "paper")
    exp = NOW.date().isoformat()
    rows = []
    for i in range(MAX_EVALUATED_BOOKS+20):
        code = f"SPY261124C{(i+100)*1000:08}"
        for venue in ("Webull", "Schwab"):
            rows.append(dict(contract=code, source=venue, expiry=exp, type="call", eligible=False,
                             quote_at=NOW.isoformat(), received_at=NOW.isoformat(), reason="Stale quote"))
    selected, displayed = rows[-1]["contract"], rows[-3]["contract"]
    trace = RankAttempt({**PLAN, "status":status}, {"contract":displayed, "source":"Webull"}, ctx)
    trace.rows = rows
    trace.result.update(selected_contract=selected, selected_source="Schwab")
    for venue in ("Webull", "Schwab"):
        feed = Feed(Snapshot([row for row in rows if row["source"] == venue], {"symbol":"SPY","expiry":exp}, NOW))
        trace.observe(feed, venue, exp, "broker read", "unusable")
    report = trace.record()
    retained = {(row["contract"],row["source"]) for row in report["evaluated"]}
    essential = {(code,venue) for code in (selected,displayed,rows[0]["contract"]) for venue in ("Webull","Schwab")}
    assert essential <= retained and report["evaluated_count"] == len(rows)
    assert report["omitted_evaluated_count"] == len(rows)-len(retained)
    assert len(retained) == (MAX_EVALUATED_BOOKS if expected else len(essential))
    routed = [row for source in report["routing"] for row in source["books"]]
    assert essential <= {(row["contract"],row["source"]) for row in routed}
    assert len(routed) == (MAX_ROUTING_BOOKS if expected else len(essential))
    assert sum(r["omitted_matching_books"] for r in report["routing"]) == len(rows)-len(routed)


def test_premium_hold_persists_exact_size_rejection_without_reserving(tmp_path, monkeypatch):
    import decision_flow
    normal_iv = decision_flow.read_iv

    def rich_premium(*args, **kwargs):
        return {**normal_iv(*args, **kwargs), "ratio":1.524, "rank30":.85}

    monkeypatch.setattr(decision_flow, "read_iv", rich_premium)
    monkeypatch.setenv("QD_PAPER_TRADE_RISK", "0.50")
    positions, requested, journal = replay(tmp_path, monkeypatch, "SPY", BASELINE)
    candidate, = journal.records("SPY", "candidate")
    plan = candidate["payload"]["plan"]
    assert plan["status"] == "GET READY" and plan["premium_review_required"]
    assert not positions and not requested and not candidate["payload"]["entry_alert_id"]
    event, = journal.records("SPY", "paper_scan_event")
    record, = journal.records("SPY", KIND)
    assert event["payload"]["rank_attempt_id"] == record["id"]
    trace = record["payload"]["attempts"][BASELINE]
    assert trace["entry_status"] == "GET READY" and trace["status"] == "unavailable"
    assert trace["detail_scope"] == "execution evidence" and trace["capacity"] == 5000
    book, = trace["evaluated"]
    assert book["contract"] == plan["option_quote"]["contract"] and book["source"] == "Webull"
    assert book["ask_size"] == 2 and book["quantity"] == 0
    sizing = book["size_rejection"]
    assert sizing["blocked_by"] == ["per_trade_risk"]
    assert sizing["limits"]["per_trade_risk"] == .5
    assert sizing["quantity_caps"]["per_trade_risk"] == 0
    assert sizing["quantity_caps"]["ask_size"] == 2
    assert sizing["quantity_caps"]["remaining_daily_risk"] >= 1
    assert sizing["debit_per_contract"] == pytest.approx(book["ask"] * 100 + .65)
    assert sizing["modeled_risk_per_contract"] > .5
    assert "per-trade" in event["payload"]["stages"]["original"]["rank_gate"].lower()


def test_multiple_zero_caps_are_preserved_on_the_same_book(inputs, monkeypatch):
    ctx, chain = inputs
    ctx.monitor_features = ("monitor", "paper")
    ctx.paper_risk_clock = lambda: NOW
    def empty_at_ask(*args, **kwargs):
        feed, label = chain(*args, **kwargs)
        for row in feed.rows:
            row["ask_size"] = 0
        return feed, label
    monkeypatch.setattr(ranking, "contract_chain", empty_at_ask)
    monkeypatch.setenv("QD_PAPER_TRADE_RISK", "0.25")
    result = ranking.recommend(ctx, PLAN, {}, remaining_loss=.5)
    assert result["selected"] is None
    size_rejects = [row for row in result["candidates"] if row.get("size_rejection")]
    assert size_rejects and all(row["reason"] == ranking.MULTIPLE_SIZE_LIMITS for row in size_rejects)
    assert len(size_rejects) == result["diagnostics"]["rejected"][ranking.MULTIPLE_SIZE_LIMITS]
    for row in size_rejects:
        rejection = row["size_rejection"]
        assert rejection["blocked_by"] == ["ask_size", "remaining_daily_risk", "per_trade_risk"]
        assert rejection["quantity_caps"]["debit_budget"] >= 1


def test_price_prescreen_distinguishes_spread_and_debit_before_modeling(inputs, monkeypatch):
    ctx, chain = inputs
    ctx.monitor_features = ("monitor", "paper")
    ctx.paper_risk_clock = lambda: NOW

    def expensive_or_wide(*args, **kwargs):
        feed, label = chain(*args, **kwargs)
        for row, (bid, ask) in zip(feed.rows, ((1.00, 1.25), (51.00, 51.01), (45.00, 57.00))):
            row.update(bid=bid, ask=ask)
        return feed, label

    monkeypatch.setattr(ranking, "contract_chain", expensive_or_wide)
    result = ranking.recommend(ctx, PLAN, {}, remaining_loss=1000)
    assert result["selected"] is None
    assert set(result["diagnostics"]["rejected"]) == {
        "Quoted spread exceeds the paper ranking limit.", "Single-contract debit exceeds the paper buying budget.",
        "Both quoted spread and single-contract debit exceed the paper limits."}
    assert all("risk_per_contract" not in row for row in result["candidates"])
    for row in result["candidates"]:
        checked = row["price_check"]
        assert checked["debit_per_contract"] == pytest.approx(row["ask"] * 100 + .65)
        assert checked["spread_limit"] == .20 and checked["debit_budget"] == 5000


@pytest.mark.parametrize("track,key", [(BASELINE, "original"), (KLI, "kli"), (EARLY, "early")])
def test_entry_rejected_by_ranker_is_not_reported_as_failed_setup(tmp_path, track, key):
    journal = Journal(tmp_path / "paper.sqlite", dsn="")
    trace = {"entry_status": "ENTER SHORT", "status": "unavailable", "selected_contract": None}
    payload = {"phase": "evaluated", "scan_grants": ["paper"], "families": {key: "setup rejected"},
               "_paper_rank_attempts": {track: trace}}
    save(journal, [("SPY", NOW, payload)])
    for kind in ("paper_scan_health", "paper_scan_event"):
        saved, = journal.records("SPY", kind)
        assert saved["payload"]["families"][key] == "option ranking rejected"
