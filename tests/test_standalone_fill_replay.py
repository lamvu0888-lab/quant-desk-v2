"""Controlled replay through the standalone scan, real journal, ranker and fill worker.

The provider reads, roll calendars, reference level map, and price-path simulation
are fixtures. An evaluation result, strategy status, contract winner or fill is
never injected. Each test owns an empty SQLite book and runs without paid APIs.
"""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pytest

import contract_recommendation as ranking
import monitor_engine
import paper_abc_scheduler as scheduler
import paper_engine
from early_flow import EARLY
from paper_engine import BASELINE, KLI, PaperLedger, PaperWorker
from paper_watchlist import PaperWatchlist
from research_journal import Journal
from paper_scan_health import worker_status
from desk_analytics import price_levels
from terminal_data import chart_buckets, time_or_none
from terminal_views import Desk
from tests.test_kli_engine import ZONE, TARGETS, inputs as bounce_inputs
from tests.test_v25 import synthetic_inputs
from tradytics_feed import Feed, FeedError, Snapshot
from v3_options import YEAR, contract_spec, value


def feed(data, now, **meta):
    return Feed(Snapshot(data, meta, now))


def replay(tmp_path, monkeypatch, symbol, family, fault=None, *, native_reads=None, footprint=True,
           fill_quotes=None, finish_window=False):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED", "true" if footprint else "false")
    args = synthetic_inputs()
    candles = deepcopy(args["candles"])
    now = args["now"]
    cache_replaced = fault in ("cache_replaced", "cache_replaced_stale_prior")
    spx_cache = symbol == "SPX" and cache_replaced
    atr = 1. if family == KLI else .5
    if spx_cache:
        # Keep the synthetic trend and pullbacks, in index points, ending at 7,050.
        for candle in candles:
            for field in ("open", "high", "low", "close", "vwap"):
                candle[field] = round(7050 + 25 * (candle[field] - args["spot"]), 3)
        args["levels"] = price_levels(chart_buckets(candles, 5), args["session"])
        atr *= 25
    if family == KLI:
        kli_ctx, workspace, _, _ = bounce_inputs()
        now = kli_ctx.now
        candles = workspace["candles"]
        for index, (opening, low, close) in enumerate(((100.2,100.01,100.30),
                                                        (100.30,100.26,100.35),
                                                        (100.35,100.33,100.40)), -3):
            candles[index].update(open=opening, low=low, high=close+.02, close=close)
    elif family == EARLY:
        # Third completed minute accelerates; the last five-minute flow is
        # non-directional, allowing Early to demonstrate its independent path.
        candles[-1]["close"] += .02
        candles[-1]["high"] += .02

    if fault == "cash_gap":
        # The first minute of the most recent fully elapsed 5m bucket is absent,
        # while subsequent contiguous minutes can still produce a KLI/Early reaction.
        boundary = now.replace(minute=now.minute - now.minute % 5, second=0, microsecond=0)
        missing = boundary - timedelta(minutes=5)
        candles = [row for row in candles if time_or_none(row["time_utc"]) != missing]

    spot = candles[-1]["close"]
    # Positive SPX transport replays use a tight structural stop and wider target.
    # Keep the original wider-stop scenario available for the budget rejection test.
    if symbol == "SPX" and fault != "premium_risk":
        import decision_flow
        finalize = decision_flow.finalize_contract

        def spx_scenario(ctx, plan, read, **kwargs):
            if plan.get("direction") == 1 and plan.get("structural_risk"):
                distance = 1. if spx_cache else .10
                plan = {**plan, "stop": spot-distance, "tp1": spot+10*distance,
                        "tp2": spot+15*distance}
            return finalize(ctx, plan, read, **kwargs)

        monkeypatch.setattr(monitor_engine, "finalize_contract", spx_scenario)
        monkeypatch.setattr(decision_flow, "finalize_contract", spx_scenario)
    source = "Schwab" if symbol == "SPX" else "Webull"
    expiry = now.date().isoformat()
    minute = timedelta(minutes=1)
    journal = Journal(tmp_path / "replay.sqlite", dsn="")
    book = PaperLedger(journal)
    book.start(now-timedelta(seconds=5))
    ticks = [1.]
    monitor_config = {"enabled":True, "symbols":[symbol], "features":{symbol:["monitor","paper"]}}
    watch = PaperWatchlist(journal, SimpleNamespace(token="", repo="replay/project", branch="main", watchlist=lambda:(monitor_config,"replay-revision")),
                           ticking=lambda:ticks[0])
    assert watch.refresh(lambda: now)
    if fault == "stale_watchlist":
        ticks[0] += 91

    quoted_at = now - timedelta(minutes=2) if fault == "stale_cash" else now
    minute_at = now - minute if fault == "late_flow" else now
    signed = -1 if fault == "opposing_flow" else 1
    one = feed([{"time":(minute_at-i*minute).isoformat(), "net_premium_usd":100000*signed, "closed":True}
                for i in (3,2,1)], now, symbol=symbol, interval="1m", delay_minutes=0)
    buckets = chart_buckets(candles,5)
    five = [{"time":b["time_utc"], "net_premium_usd":signed*(100000 if i < len(buckets)-3 else 500000)}
            for i,b in enumerate(buckets)]
    if family == EARLY:
        five[-2]["net_premium_usd"] = 0
    if fault == "late_flow":
        five.pop()
    five = feed(five, now, symbol=symbol, interval="5m", delay_minutes=0)
    points = [] if fault == "missing_pressure" else [
        {"time":(now-i*minute).isoformat(),"delta":100+i,"volume":1000,"closed":True}
        for i in reversed(range(15))]
    if family == BASELINE and points:
        points[-2]["delta"] = -1  # Standard may enter, three aligned footprint deltas cannot.
    rows = {}
    requested = []

    def chain(ctx, exp, right):
        root = "SPXW" if symbol=="SPX" else symbol
        strike = 7055 if spx_cache else round(spot)
        code = f"{root}{now:%y%m%d}{'C' if right=='call' else 'P'}{strike*1000:08d}"
        row = dict(contract=code,type=right,strike=strike,expiry=exp,symbol=symbol,multiplier=100,
                   standard=True,updated_at=now.isoformat(),delay_minutes=0,bid_size=2,ask_size=2,iv=.24)
        spec = contract_spec(row,symbol)
        fair = float(value(spec,spot,(spec.expires-now).total_seconds()/YEAR,.24,.04,0))
        if spx_cache:
            # Two displayed contracts on each side of a nickel-wide SPXW book.
            row.update(bid=7.95, ask=8.00)
        elif symbol == "SPX" and fault != "premium_risk":
            row.update(bid=.79, ask=.80)
        elif symbol in ("SPY", "QQQ"):
            bid = max(.01, round(fair - .005, 2))
            row.update(bid=bid, ask=round(bid + .01, 2))
        else:
            row.update(bid=max(.005,round(fair,3)-.005),ask=round(fair,3)+.005)
        rows[code] = row
        return feed([row],now,symbol=symbol,expiry=exp,delay_minutes=0,source="Webull")

    class Broker:
        settings = SimpleNamespace(option_max_age=30, quote_max_age=30)
        def prices(self, symbols):
            return {s:{"quote":feed({"last_price":spot, "price_time_utc":quoted_at.isoformat()}, now, symbol=s, source=source)} for s in symbols}
        def stock_footprint(self, s, *, paused=False):
            return feed({"points":points},now,symbol=s,delay_minutes=0)
        def futures_activity(self, root, *a, **kw):
            contract = root+"Z6"
            return feed({"contract":contract, "footprint_received_at":now.isoformat(),
                         "points":[{**p, "close":6000+i} for i,p in enumerate(points)]},
                        now,symbol=contract,delay_minutes=0)
        def get(self, name, **kwargs):
            if name == "paper_option_quotes" and fill_quotes:
                quotes = []
                for code in kwargs["symbol"].split(","):
                    book_quote = fill_quotes("Schwab", code, rows[code], now)
                    quotes.append({**book_quote, "contract":code})
                return feed(quotes, now + timedelta(seconds=2), source="Schwab", delay_minutes=0)
            return Feed()
        def _client(self):
            return SimpleNamespace(data=SimpleNamespace(option_market_data=SimpleNamespace(get_option_snapshot=None)))
        def _option_request(self, *a, symbols, **kw):
            requested.extend(symbols.split(","))
            if fill_quotes:
                quotes = []
                for code in symbols.split(","):
                    book_quote = fill_quotes("Webull", code, rows[code], now)
                    quotes.append({**book_quote, "symbol":code, "quote_time":book_quote["at"], "delay_minutes":0})
                return quotes
            return [{"symbol":code,"bid":.01 if fault=="wide_quote" else rows[code]["bid"],
                     "ask":rows[code]["ask"], "quote_time":(now+timedelta(seconds=2)).isoformat(),
                     "ask_size":2,"bid_size":2,"delay_minutes":0} for code in symbols.split(",")]

    class ReplayDesk(Desk):
        def quote(self):
            return {"price":spot, "price_at":quoted_at.isoformat(),"realtime":True}
        @property
        def webull_quality(self):
            return {"quote_ready":fault!="missing_cash","bars_ready":True,"price_kind":"Last","delay_minutes":0}
        @property
        def schwab_quote(self):
            return (Feed(error=FeedError("ACCESS DENIED","fixture entitlement denied")) if fault=="denied_cash"
                    else feed({"realtime":True},now,symbol=symbol))
        @property
        def schwab_quote_state(self):
            return "ACCESS DENIED" if fault=="denied_cash" else "FRESH QUOTE"
        def history(self,*a,**kw):
            data = [] if fault=="missing_cash" else candles
            return data,feed({"candles":data,"delay_minutes":0},now,symbol=symbol,source=source)
        def timeline(self,*,interval="5m",**kw):
            if native_reads is not None:
                native_reads.append((interval, self.paused))
            return one if interval=="1m" else five
        def option_chain(self,exp,*,right=None,**kw):
            observed = chain(self, exp, right or "call")
            if cache_replaced:
                # The display read already returned an as-of snapshot when a
                # background refresh replaced it before the ranker's read.
                after_cutoff = kw.get("near") is False
                age = -1 if after_cutoff else 45 if fault == "cache_replaced_stale_prior" else 0
                received = now + timedelta(seconds=int(after_cutoff))
                observed = Feed(Snapshot([dict(row, updated_at=(now-timedelta(seconds=age)).isoformat())
                                          for row in observed.rows], observed.snapshot.meta, received))
            return observed, "Webull"

    def read(ctx,*,prices,**kw):
        # Join already-normalized observations. Production quote/candle freshness,
        # 5m confirmation, setup and OCC gates run downstream on these values.
        return {**prices,"buckets":chart_buckets(prices["candles"],5),"flow":five,
                "flow_stamp":now-(5*minute if fault=="late_flow" else timedelta()),
                "flow_state":"Flow late" if fault=="late_flow" else "Aligned",
                "gamma_feed":Feed(),"vol":Feed(),"regime":dict(atr=atr,label="Expanding"),
                "gex":None,"levels":[] if family==KLI else args["levels"],
                "reasons":[] if prices["bars_ready"] else ["Cash candles unavailable."]}

    broker = Broker()
    monkeypatch.setattr(scheduler,"Desk",ReplayDesk)
    monkeypatch.setattr(paper_engine,"Desk",ReplayDesk)
    monkeypatch.setattr(scheduler,"monitor_dte",lambda *args:0)
    pick = scheduler._pick_pair
    monkeypatch.setattr(scheduler,"_pick_pair",lambda ctx,pref,clock:pick(ctx,pref,clock,pause=lambda _:None))
    monkeypatch.setattr(scheduler,"read_workspace",read)
    monkeypatch.setattr(ranking,"contract_expirations",lambda ctx:feed([{"symbol":symbol,"expiry":expiry}],now,symbol=symbol))
    if not cache_replaced:
        monkeypatch.setattr(ranking,"contract_chain",lambda ctx,exp,right,**kw:(chain(ctx,exp,right),"Webull"))
    # Deterministic forecast paths isolate scan -> ranking -> fill mechanics.
    def paths(candles,now,plan,start,horizon,opened):
        if symbol in ("SPY", "SPX", "QQQ"):
            pytest.fail("Standalone near-money selection requested a profit forecast")
        steps = np.tile(np.linspace(0, max(.8, abs(plan["tp1"]-start)*1.5),horizon+1),(100,1))
        steps[-10:] *= -1
        price = start + steps
        return dict(close=price,low=np.minimum(price[:,1:],price[:,:-1]),
                    high=np.maximum(price[:,1:],price[:,:-1])),300,3
    monkeypatch.setattr(ranking,"_market_paths",paths)
    monkeypatch.setattr(monitor_engine,"model_summary",lambda *a:{
        "version":"controlled", "p_tp1":.55,"baseline_p_tp1":.51,"stress_p_tp1":.50,
        "ev_ci":(-.1,.3),"baseline_ev_ci":(-.1,.2)})
    monkeypatch.setattr("kli_levels.discover_levels",lambda *a,**kw:deepcopy([ZONE,*TARGETS]) if family==KLI else [])
    worker = PaperWorker(book, broker, None, lambda: now, permission_check=watch.allows,
                         schwab=broker if source=="Schwab" or fill_quotes else None)
    with book.lock() as held:
        worker.poll(held)
        scheduler.scan_plans(None,broker if native_reads is not None else None,broker,broker if source=="Schwab" else None,preference=source,
                             now_fn=lambda:now,review_journal=journal,watchlist=watch)
        worker.get_now = lambda: now+timedelta(seconds=2)
        worker.poll(held)
        if finish_window:
            worker.get_now = lambda: now+timedelta(seconds=paper_engine.ENTRY_WINDOW)
            worker.poll(held)
    with journal.connection() as db:
        positions = book.rows(db)
    return positions,requested,journal


@pytest.mark.parametrize("symbol", ["SPY","SPX","QQQ"])
@pytest.mark.parametrize("family", [BASELINE, EARLY, KLI])
def test_standalone_scan_opens_ranked_series(tmp_path,monkeypatch,symbol,family):
    positions,requested,journal = replay(tmp_path,monkeypatch,symbol,family)
    opens = [r for r in positions if r["state"]=="OPEN" and r["track"]==family]
    assert len(opens)==1, (positions,journal.records(symbol,"paper_scan_health"))
    assert len([r for r in positions if r["state"]=="OPEN"]) == 1
    family_key = {BASELINE: "original", EARLY: "early", KLI: "kli"}[family]
    health = journal.records(symbol, "paper_scan_health")[0]["payload"]
    assert opens[0]["plan"]["contract_recommendation"]["mode"] == "paper_atm"
    assert health["families"][family_key] == "candidate queued"
    p=opens[0]
    status = worker_status(journal, symbol, time_or_none(p["opened"]) + timedelta(seconds=1))
    family_status = status["families"][family_key]
    assert family_status["phase"] == "filled"
    assert family_status["last_intent"]["contract"] == p["contract"]
    assert family_status["last_intent"]["entry_ask"] == p["entry_ask"]
    selected=p["plan"]["contract_recommendation"]["selected"]
    assert p["contract"]==selected["contract"] and p["contract"] in requested
    assert p["symbol"]==symbol and p["entry_ask"]==selected["ask"] and p["qty"] in (1,2)
    assert p["plan"]["source"]==("Schwab" if symbol=="SPX" else "Webull")
    if symbol == "SPX":
        assert p["risk_limit"] == pytest.approx(.30*p["entry_ask"]*p["multiplier"]*p["qty"])
    assert p["cost"]<=5000 and p["estimated_risk"]<=p["risk_limit"]


@pytest.mark.parametrize("symbol,family,fault",[
    ("SPY",BASELINE,"stale_watchlist"),("SPY",BASELINE,"stale_cash"),("SPX",BASELINE,"missing_cash"),
    ("SPX",BASELINE,"denied_cash"),("QQQ",BASELINE,"late_flow"),("SPY",BASELINE,"opposing_flow"),
    ("QQQ",EARLY,"missing_pressure"),("SPY",BASELINE,"wide_quote")])
def test_nonqualifying_scan_does_not_fill(tmp_path,monkeypatch,symbol,family,fault):
    positions,requested,journal=replay(tmp_path,monkeypatch,symbol,family,fault)
    assert not [r for r in positions if r["state"]=="OPEN"]
    health = journal.records(symbol, "paper_scan_health")[0]["payload"]
    if fault == "stale_watchlist":
        assert health["phase"] == fault
        assert set(health["families"].values()) == {"not scanned"}
    elif fault in {"stale_cash", "missing_cash", "denied_cash"}:
        assert set(health["families"].values()) == {"data not ready"}
        reason = {
            "stale_cash": "Quote precedes setup close",
            "missing_cash": "Recent completed one-minute candles missing",
            "denied_cash": "Schwab cash source did not pass verification",
        }[fault]
        assert reason in health["original_reasons"]
    elif fault in {"late_flow", "opposing_flow"}:
        assert health["flow"] == ("Flow late" if fault == "late_flow" else "Aligned")
        assert "Two completed options-flow intervals did not confirm" in health["original_reasons"]
        assert health["families"]["original"] == "setup rejected"
    elif fault == "missing_pressure":
        assert "Three matching directional footprint minutes required" in health["early_reasons"]
        assert health["families"]["early"] == "setup rejected"
    if fault=="wide_quote":
        assert health["families"]["original"] == "candidate queued"
        assert requested and any("spread" in row["reason"].lower() for row in positions)
    else:
        assert not requested


@pytest.mark.parametrize(("symbol", "family"), [("SPX", BASELINE), ("QQQ", EARLY), ("SPY", KLI)])
def test_selected_but_gapped_pair_never_creates_a_paper_candidate(tmp_path, monkeypatch, symbol, family):
    positions, requested, journal = replay(tmp_path, monkeypatch, symbol, family, "cash_gap")
    health = journal.records(symbol, "paper_scan_health")[0]["payload"]
    assert any(row["candle_state"] == "BAR GAP" for row in health["cash"])
    assert health["families"] == dict.fromkeys(("original", "early", "kli"), "data not ready")
    assert not requested and not positions
    for kind in ("candidate", "early_paper_entry", "kli_paper_entry"):
        assert not journal.records(symbol, kind)


@pytest.mark.parametrize("primary_fault", ["pre-alert", "wide", "over limit", "zero size", "bid only"])
def test_eligible_alternate_fills_the_same_queued_contract(tmp_path, monkeypatch, primary_fault):
    receipts = {}

    def fill_quotes(source, code, selected, now):
        quote = dict(at=(now + timedelta(seconds=2)).isoformat(), bid=selected["bid"], ask=selected["ask"],
                     bid_size=2, ask_size=1)
        if source == "Webull":
            if primary_fault == "pre-alert":
                quote["at"] = (now - timedelta(seconds=1)).isoformat()
            elif primary_fault == "wide":
                quote["bid"] = .01
            elif primary_fault == "over limit":
                quote["ask"] += .01
            elif primary_fault == "zero size":
                quote["ask_size"] = 0
            else:
                quote["ask"] = None
        receipts[source] = (code, quote)
        return quote

    positions, requested, journal = replay(tmp_path, monkeypatch, "SPY", BASELINE, fill_quotes=fill_quotes)
    candidate, = journal.records("SPY", "candidate")
    position, = positions
    assert position["state"] == "OPEN", position["reason"]
    assert position["id"] == candidate["payload"]["entry_alert_id"]
    code, quote = receipts["Schwab"]
    assert code == receipts["Webull"][0] == position["contract"]
    assert requested == [code]
    assert position["entry_quote_source"] == "Schwab"
    assert position["entry_bid"] == quote["bid"]
    assert position["entry_ask"] == quote["ask"]
    assert position["qty"] == position["entry_ask_size"] == quote["ask_size"] == 1
    assert position["entry_bid_size"] == quote["bid_size"] == 2
    assert time_or_none(position["entry_quote_at"]) == time_or_none(quote["at"])
    assert position["spread"] == pytest.approx(paper_engine.spread_fraction(quote))
    assert position["cost"] == round(100 * quote["ask"] + paper_engine.FEE, 2)
    assert 0 < position["estimated_risk"] <= position["risk_limit"]
    scan, = journal.records("SPY", "paper_scan_event")
    status = worker_status(journal, "SPY", time_or_none(position["opened"]))
    assert scan["payload"]["families"]["original"] == "candidate queued"
    assert scan["payload"]["refs"]["original"] == position["id"]
    assert status["families"]["original"]["phase"] == "filled"


def test_stale_alternate_never_fills_post_alert_candidate(tmp_path, monkeypatch):
    sources = []

    def fill_quotes(source, code, selected, now):
        sources.append((source, code))
        return dict(at=(now + timedelta(seconds=2 if source == "Webull" else -45)).isoformat(),
                    bid=.01 if source == "Webull" else selected["bid"], ask=selected["ask"],
                    bid_size=2, ask_size=2)

    positions, _, journal = replay(tmp_path, monkeypatch, "QQQ", BASELINE,
                                   fill_quotes=fill_quotes, finish_window=True)
    candidate, = journal.records("QQQ", "candidate")
    position, = positions
    assert position["id"] == candidate["payload"]["entry_alert_id"]
    assert sources == [(source, candidate["payload"]["plan"]["contract_recommendation"]["selected"]["contract"])
                       for source in ("Webull", "Schwab")]
    assert position["state"] == "SKIPPED" and not position.get("opened")
    assert position["reason"] == "Fill window elapsed · Executable spread exceeds the 20% maximum"
    assert not position["fills"]


@pytest.mark.parametrize("usable_primary", [False, True])
def test_other_tickers_keep_first_available_exact_quote(tmp_path, monkeypatch, usable_primary):
    sources = []

    def fill_quotes(source, code, selected, now):
        sources.append((source, code))
        return dict(at=(now + timedelta(seconds=2)).isoformat(), ask=selected["ask"],
                    bid=selected["bid"] if usable_primary else .01, ask_size=2, bid_size=2)

    positions, _, journal = replay(tmp_path, monkeypatch, "AAPL", BASELINE, fill_quotes=fill_quotes)
    candidate, = journal.records("AAPL", "candidate")
    position, = positions
    selected = candidate["payload"]["plan"]["contract_recommendation"]["selected"]
    assert position["id"] == candidate["payload"]["entry_alert_id"]
    assert sources == [("Webull", selected["contract"])]
    if usable_primary:
        assert position["state"] == "OPEN" and position["entry_quote_source"] == "Webull"
    else:
        assert position["state"] == "PENDING"
        assert position["reason"] == "Executable spread exceeds the 20% maximum"


@pytest.mark.parametrize("symbol", ["SPY", "SPX"])
@pytest.mark.parametrize("fault, fills", [("cache_replaced", 1), ("cache_replaced_stale_prior", 0)])
def test_display_and_rank_use_only_the_current_scans_timely_book(tmp_path, monkeypatch, symbol, fault, fills):
    positions, requested, journal = replay(tmp_path, monkeypatch, symbol, BASELINE, fault=fault)
    assert len([t for t in positions if t["state"] == "OPEN"]) == fills
    assert len(journal.records(symbol, "candidate")) == fills
    for position in positions:
        ranked = position["plan"]["contract_recommendation"]
        selected = ranked["selected"]
        assert time_or_none(selected["quote_at"]) <= time_or_none(selected["received_at"]) <= time_or_none(ranked["origin"])
        assert position["contract"] == selected["contract"]
        if symbol == "SPX":
            assert position["contract"] == "SPXW261106C07055000"
            assert requested == [position["contract"]]
            assert (position["entry_bid"], position["entry_ask"]) == (7.95, 8.00)
            assert (position["entry_bid_size"], position["entry_ask_size"]) == (2, 2)
            assert position["spread"] == pytest.approx(.05 / 7.975)
            assert 0 < position["estimated_risk"] <= position["risk_limit"]

@pytest.mark.parametrize("symbol,spot,side,expected", [
    ("SPY", 709.65, -1, {709, 710}),
    ("SPY", 709.35, -1, {708, 709}),
    ("QQQ", 650.5, 1, {651, 652}),
    ("SPX", 7061.98, -1, {7055, 7060}),
])
def test_near_money_strikes(symbol, spot, side, expected):
    strikes = range(int(spot) - 20, int(spot) + 21)
    assert {k for k in strikes if ranking._near_money_strike(symbol, spot, k, side)} == expected


def test_near_money_fill_requires_two_sided_size(tmp_path, monkeypatch):
    def fill_quotes(source, code, selected, now):
        return dict(at=(now + timedelta(seconds=2)).isoformat(), bid=selected["bid"],
                    ask=selected["ask"], ask_size=2, bid_size=None)
    positions, _, _ = replay(tmp_path, monkeypatch, "SPY", BASELINE, fill_quotes=fill_quotes)
    assert len(positions) == 1 and positions[0]["state"] == "PENDING"



def test_spx_rejects_modeled_loss_above_thirty_percent(tmp_path, monkeypatch):
    positions, _, journal = replay(tmp_path, monkeypatch, "SPX", BASELINE, fault="premium_risk")
    assert not positions
    attempt = journal.records("SPX", "paper_rank_attempt")[0]["payload"]["attempts"][BASELINE]
    book = attempt["evaluated"][0]
    assert book["gate"] == "Per-trade modeled loss limit cannot cover one contract."
    assert book["risk_per_contract"] > .30 * book["ask"] * book["multiplier"]


@pytest.mark.parametrize("ask,size,expected_state", [(.78, 1, "OPEN"), (.78, 2, "OPEN"), (.15, 2, "PENDING")])
def test_spx_budget_uses_executable_premium_and_filled_size(tmp_path, monkeypatch, ask, size, expected_state):
    def fill_quotes(source, code, selected, now):
        return dict(at=(now + timedelta(seconds=2)).isoformat(), bid=ask-.01,
                    ask=ask, bid_size=2, ask_size=size)

    positions, _, _ = replay(tmp_path, monkeypatch, "SPX", BASELINE, fill_quotes=fill_quotes)
    position, = positions
    assert position["state"] == expected_state
    if expected_state == "OPEN":
        assert position["qty"] == size
        assert position["risk_limit"] == pytest.approx(.30 * ask * 100 * size)
    else:
        assert "Dollar-risk" in position["reason"]
