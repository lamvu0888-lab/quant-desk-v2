"""Broker-shaped chains and controlled common market paths for decision-time comparisons."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import numpy as np
import pytest

import contract_recommendation as engine
from tradytics_feed import Feed, Snapshot
from v3_options import YEAR, contract_spec, value

NOW = datetime(2026,11,24,16,0,tzinfo=timezone.utc)
SPOT = 100.
PLAN = {"status":"ENTER LONG","direction":1,"tp1":101., "stop":99.,"hold":10,"setup":"Breakout","regime":"Expanding",
        "movement_v3":{"state":"BULLISH IGNITION","side":1,"preview":False}}


def quote_feed(dte, ctx, side, *, source="Webull", spot=SPOT):
    expiry=(NOW.date()+timedelta(days=dte))
    exp=expiry.isoformat()
    rows=[]
    for strike in (99,100,101):
        code=f"SPY{expiry:%y%m%d}{'C' if side=='call' else 'P'}{strike*1000:08}"
        row=dict(contract=code,type=side,strike=strike,expiry=exp,symbol="SPY",multiplier=100,
                 standard=True,updated_at=ctx.now.isoformat(),delay_minutes=0,ask_size=5,iv=.24)
        spec=contract_spec(row,"SPY")
        fair=float(value(spec,spot,(spec.expires-ctx.now).total_seconds()/YEAR,.24,.04,0))
        mid=round(fair,3)
        row.update(bid=max(.005,mid-.005),ask=max(.015,mid+.005))
        rows.append(row)
    return Feed(Snapshot(rows,{"symbol":"SPY","expiry":exp,"delay_minutes":0,"source":source},ctx.now))


@pytest.fixture
def inputs(monkeypatch):
    ctx=SimpleNamespace(now=NOW,ticker="SPY",session=NOW.date(),dte=0,preview=False,paused=False,
                        chart_quote={"at":NOW,"price":SPOT},option_max_age=120,webull_store=None,journal=None)
    dtes=(0,1,7)
    dates=[{"symbol":"SPY","expiry":(ctx.session+timedelta(days=d)).isoformat()} for d in dtes]
    listing=Feed(Snapshot(dates,{"symbol":"SPY"},NOW))
    monkeypatch.setattr(engine,"contract_expirations",lambda ctx:listing)
    def get_chain(c,exp,right,*,broker_only=False,observe=None,cache_only=False):
        assert broker_only
        return quote_feed((datetime.fromisoformat(exp).date()-ctx.session).days,c,right),"Webull"
    monkeypatch.setattr(engine,"contract_chain",get_chain)
    def scenarios(candles,now,plan,spot,horizon,opened):
        side=plan["direction"]
        change=np.tile(np.linspace(0,1.1,horizon+1),(100,1))
        change[-10:]*=-1
        prices=spot+side*change
        return dict(close=prices,low=np.minimum(prices[:,1:],prices[:,:-1]),high=np.maximum(prices[:,1:],prices[:,:-1])),300,3
    monkeypatch.setattr(engine,"_market_paths",scenarios)
    monkeypatch.delenv('QD_CONTRACT_RANK_MODE',raising=False)
    return ctx,get_chain


def test_same_scenario_multi_dte_sources_risk_and_auditable_returns(inputs):
    ctx,_=inputs
    result=engine.recommend(ctx,PLAN,{})
    assert result["status"]=="qualified" and not result["simulated"]
    assert result["arrival"]==(NOW+timedelta(minutes=10)).isoformat()
    assert set(v["dte"] for v in result["candidates"])=={0,1,7}
    assert len(result["candidates"])==9 and len(result["alternatives"])==3
    item=result["selected"]
    assert item["entry"]==item["ask"]>item["bid"]
    assert item["target_premium"]>item["stop_premium"] and item["target_net"]>0>=item["stop_net"]
    assert item["cost"]==round((100*item["ask"]+.65)*item["quantity"],2) and item["cost"]<=1000
    assert item["max_loss"]==item["cost"] and item["quantity"]<=2 and item["expected_net"]>0
    assert all(0<=v<=1 for v in item["features"].values()) and item["score"]<=100
    assert item["probability"] is None and item["target_before_stop"]==.90
    assert item["premium_path"][-1]["spot"]==101 and item["premium_path"][0]["minutes"]==0
    assert result["expires_at"]==(NOW+timedelta(seconds=30)).isoformat()
    assert json.loads(json.dumps(result,allow_nan=False))["selected"]["contract"]==item["contract"]


@pytest.mark.parametrize("mode",["risk_adjusted","net_profit","net_return","conservative"])
def test_paired_bearish_mode_and_no_retroactive_probability(inputs,mode):
    ctx,_=inputs
    result=engine.recommend(ctx,{**PLAN,"direction":-1,"status":"ENTER SHORT","tp1":99,"stop":101,
                                "movement_v3":{"state":"BEARISH IGNITION","side":-1,"preview":False}}, {}, mode)
    assert result["selected"]["type"]=="put" and result["status"]=="qualified"
    assert result["selected"]["quantity"] in (1,2)
    assert engine.recommend(ctx,PLAN,{},"probability")["selected"] is None


def test_rejects_conflict_or_missing_scope_even_if_model_would_favor_it(inputs):
    ctx,_=inputs
    for changes in ({"direction":-1},{"status":"AVOID"},{"blocks":["Stale price"]},{"data_reasons":["Missing flow"]},
                    {"stop":101},{"tp1":99},{"hold":200},{"demo":True}):
        assert engine.recommend(ctx,{**PLAN,**changes},{})["selected"] is None
    developing=engine.recommend(ctx,{**PLAN,"status":"GET READY"},{})
    assert developing["status"]=="developing"
    ctx.chart_quote["at"]-=timedelta(seconds=31)
    assert engine.recommend(ctx,PLAN,{})["selected"] is None


def test_bad_quotes_unprofitable_paths_day_capacity_and_size(inputs,monkeypatch):
    ctx,get_chain=inputs
    assert engine.recommend(ctx,PLAN,{},remaining_loss=0)["selected"] is not None
    assert engine.recommend(ctx,PLAN,{},remaining_loss=.01)["selected"] is not None
    def invalid(c,e,r,**kw):
        feed,label=get_chain(c,e,r,**kw)
        feed.rows[0]["updated_at"]=(ctx.now-timedelta(minutes=2)).isoformat()
        feed.rows[1]["ask_size"]=0
        feed.rows[2]["delay_minutes"]=15
        return feed,label
    monkeypatch.setattr(engine,"contract_chain",invalid)
    result=engine.recommend(ctx,PLAN,{})
    reasons=result["diagnostics"]["rejected"]
    assert result["selected"] is None and "Stale quote" in reasons and "Delayed quote" in reasons
    monkeypatch.setattr(engine,"contract_chain",get_chain)
    def flat(c,now,p,s,m,o):
        close=np.full((100,m+1),s)
        return dict(close=close,low=close[:,1:],high=close[:,1:]),250,2
    monkeypatch.setattr(engine,"_market_paths",flat)
    assert engine.recommend(ctx,PLAN,{})["selected"] is None


def test_dual_touch_is_adverse_and_session_close_rejects(inputs):
    ctx,_=inputs
    paths=dict(close=np.array([[100,100.4,100.]]),low=np.array([[98.9,99.5]]),high=np.array([[101.2,100.5]]))
    minutes,spots,p=engine._terminal_market(paths,100,1,101,99)
    assert minutes.tolist()==[1] and spots.tolist()==[99] and p==0.
    ctx.now=NOW.replace(hour=20,minute=55)
    ctx.chart_quote.update(at=ctx.now)
    assert "session" in engine.recommend(ctx,PLAN,{})["reason"]


def test_live_selection_skips_unknown_delay_then_uses_verified_schwab(inputs):
    from unittest.mock import Mock
    from contract_sources import contract_chain
    ctx,_=inputs
    ctx.has_webull_options=True
    weak=quote_feed(0,ctx,"call")
    weak.snapshot.meta.pop("delay_minutes")
    for r in weak.rows:r.pop("delay_minutes")
    good=quote_feed(0,ctx,"call",source="Schwab")
    ctx.schwab_store=SimpleNamespace(get=Mock(return_value=good))
    ctx.option_chain=Mock(return_value=(weak,"Webull"))
    assert contract_chain(ctx,str(NOW.date()),"call",broker_only=True)==(good,"Schwab")
    assert ctx.option_chain.call_count==1


def test_schwab_supplements_limited_webull_window_with_unique_series(inputs,monkeypatch):
    ctx,get_chain=inputs
    def limited(c,exp,right,**kw):
        full,_=get_chain(c,exp,right,**kw)
        return Feed(Snapshot(full.rows[:1],{**full.snapshot.meta,"discovered":70,"requested":20},NOW)),"Webull"
    def additional(name,*,symbol,expiry,right,paused):
        return get_chain(ctx,expiry,right,broker_only=True)[0]
    ctx.schwab_store=SimpleNamespace(get=additional)
    monkeypatch.setattr(engine,"contract_chain",limited)
    result=engine.recommend(ctx,PLAN,{})
    assert {r["source"] for r in result["candidates"]}=={"Webull","Schwab"}
    assert len(result["candidates"])==len({r["contract"] for r in result["candidates"]})==9
    assert len(result["diagnostics"]["listings"])==6


def test_probability_ranking_uses_only_prior_validated_cohort(inputs,monkeypatch):
    import rank_research
    ctx,_=inputs
    ctx.journal=object()
    calls=[]
    def lookup(j,s,t,v,*,dte,regime,setup):
        calls.append((dte,regime,setup))
        return .67 if dte==7 else None
    monkeypatch.setattr(rank_research,"probability",lookup)
    result=engine.recommend(ctx,PLAN,{},mode="probability")
    assert result["selected"]["dte"]==7 and result["selected"]["probability"]==.67
    assert len(calls)==len(set(calls)) and all((r,s)==("Expanding","Breakout") for _,r,s in calls)
    assert "cohort" in result["reason"]


def test_replay_excludes_late_receipts_even_with_earlier_quote_timestamps(inputs,monkeypatch):
    ctx,chain=inputs
    def late(*args,**kwargs):
        f,source=chain(*args,**kwargs)
        return Feed(Snapshot(f.rows,f.snapshot.meta,NOW+timedelta(seconds=5))),source
    monkeypatch.setattr(engine,"contract_chain",late)
    result=engine.recommend(ctx,PLAN,{})
    assert not result["selected"] and not result["candidates"]
    assert all("decision timestamp" in s["issue"] for s in result["diagnostics"]["listings"])



def test_complete_primary_with_invalid_receipts_uses_secondary(inputs, monkeypatch):
    ctx, get_chain = inputs
    def primary(c, expiry, right, **kwargs):
        full, source = get_chain(c, expiry, right, **kwargs)
        return Feed(Snapshot(full.rows, {**full.snapshot.meta, "discovered":3, "requested":3},
                             NOW-timedelta(seconds=1))), source
    def secondary(name, *, symbol, expiry, right, paused):
        return get_chain(ctx, expiry, right, broker_only=True)[0]
    ctx.schwab_store = SimpleNamespace(get=secondary)
    monkeypatch.setattr(engine, "contract_chain", primary)
    result = engine.recommend(ctx, PLAN, {})
    assert result["status"] == "qualified"
    assert result["selected"]["source"] == "Schwab"
    assert all(r["reason"] == "Quote timestamp follows its receipt."
               for r in result["candidates"] if r["source"] == "Webull")


@pytest.mark.parametrize("case,expected", [
    ("eligible secondary", "Schwab"), ("eligible primary", "Webull"),
    ("stale secondary", None), ("secondary arrived late", None), ("both rejected", None),
    ("other ticker", None), ("dashboard", None), ("A/B/C", None), ("standalone A/B/C", "Schwab"), ("history only", None),
])
def test_standalone_rank_same_exact_series_at_either_broker(inputs, monkeypatch, case, expected):
    ctx, _ = inputs
    ctx.paper_risk_clock = None if case == "dashboard" else lambda: NOW
    ctx.monitor_features = ("monitor", "history") if case == "history only" else ("monitor", "paper")
    ctx.ticker = "AAPL" if case == "other ticker" else "SPY"
    plan = {**PLAN, "tp1":101.4, "structural_risk":True}
    if case in ("A/B/C", "standalone A/B/C"):
        plan["gemini"] = {"plan_id":"comparison"}
        if case == "standalone A/B/C":
            plan["standalone_abc"] = True
    expiry = NOW.date().isoformat()
    listing = Feed(Snapshot([{"symbol":ctx.ticker, "expiry":expiry}], {"symbol":ctx.ticker}, NOW))
    monkeypatch.setattr(engine, "contract_expirations", lambda _: listing)
    code = f"{ctx.ticker}261124C00099000"
    def chain(source):
        secondary = source == "Schwab"
        narrow = (case != "both rejected" and secondary) or (case == "eligible primary" and not secondary)
        bid, ask = (1.00, 1.02) if narrow else (.95, 1.07)
        market = NOW - timedelta(seconds=40) if secondary and case == "stale secondary" else NOW
        receipt = NOW + timedelta(seconds=1) if secondary and case == "secondary arrived late" else NOW
        row = dict(contract=code, symbol=ctx.ticker, type="call", strike=99., expiry=expiry,
                   multiplier=100, standard=True, bid=bid, ask=ask, bid_size=3, ask_size=2, iv=.24,
                   updated_at=market.isoformat(), delay_minutes=0)
        return Feed(Snapshot([row], {"symbol":ctx.ticker, "expiry":expiry, "source":source, "delay_minutes":0}, receipt))
    monkeypatch.setattr(engine, "contract_chain", lambda *args, **kwargs: (chain("Webull"), "Webull"))
    ctx.schwab_store = SimpleNamespace(get=lambda *args, **kwargs: chain("Schwab"))
    result = engine.recommend(ctx, plan, {}, remaining_loss=1000.)
    assert result["mode"] == "risk_adjusted"
    item, = result["candidates"]
    assert item["contract"] == code
    assert (result["selected"] or {}).get("source") == expected
    assert not result["alternatives"]
    if expected:
        assert item["risk_reward"] == pytest.approx(1.587, abs=.001)
        assert item["ask"] == 1.02 and item["fee_per_side"] == .65
        assert item["quantity"] <= item["ask_size"] == 2
        primary, secondary = result["diagnostics"]["listings"]
        if expected == "Schwab":
            assert primary["rejected"] == {"Target reward is below 1.35 times stressed stop loss after costs.":1}
            assert secondary["eligible"] == 1 and not result["diagnostics"]["rejected"]
        else:
            assert primary["eligible"] == 1 and secondary["returned"] == 0
    else:
        assert item["risk_reward"] == pytest.approx(1.283, abs=.001)
        assert result["reason"] == "Target reward is below 1.35 times stressed stop loss after costs."


@pytest.mark.parametrize("clock_case", ["repricing elapsed", "time before ranking", "cash expires", "all options expire"])
def test_paper_ranks_only_books_still_live_at_completion(inputs, monkeypatch, clock_case):
    ctx, chain = inputs
    ctx.monitor_features = ("monitor", "paper")
    ctx.paper_risk_clock = lambda: NOW + timedelta(seconds=2 if clock_case != "repricing elapsed" else 0)
    initial = engine.recommend(ctx, PLAN, {}, remaining_loss=1000)
    winner = initial["selected"]["contract"]
    assert initial["alternatives"]
    if clock_case == "cash expires":
        ctx.chart_quote["at"] = NOW - timedelta(seconds=28)

    def aging_chain(c, expiry, right, **kwargs):
        feed, venue = chain(c, expiry, right, **kwargs)
        for row in feed.rows:
            if row["contract"] == winner or clock_case == "all options expire":
                row["updated_at"] = (NOW-timedelta(seconds=28)).isoformat()
        return feed, venue

    elapsed = iter([100, 102 if clock_case == "repricing elapsed" else 100])
    monkeypatch.setattr(engine, "time", SimpleNamespace(monotonic=lambda: next(elapsed)))
    monkeypatch.setattr(engine, "contract_chain", aging_chain)
    ranked = engine.recommend(ctx, PLAN, {}, remaining_loss=1000)
    if clock_case in ("cash expires", "all options expire"):
        expected = engine.CASH_EXPIRED_DURING_RANK if clock_case == "cash expires" else engine.EXPIRED_DURING_RANK
        assert ranked["selected"] is None and ranked["reason"] == expected
        assert all(not row["eligible"] for row in ranked["candidates"])
    else:
        assert ranked["status"] == "qualified"
        assert ranked["selected"]["contract"] == initial["alternatives"][0]["contract"] != winner
        assert ranked["selected"]["quote_at"] == NOW.isoformat()
        assert all(row["quote_at"] == NOW.isoformat() for row in ranked["alternatives"])
        skipped = next(row for row in ranked["candidates"] if row["contract"] == winner)
        assert not skipped["eligible"] and skipped["reason"] == engine.EXPIRED_DURING_RANK


@pytest.mark.parametrize("secondary_age, elapsed, expected", [(0, 1, "Schwab"), (0, 0, "Webull"), (29, 1, None)])
def test_same_series_primary_ageout_preserves_venue_priority(inputs, monkeypatch, secondary_age, elapsed, expected):
    ctx, _ = inputs
    ctx.monitor_features = ("monitor", "paper")
    ctx.paper_risk_clock = lambda: NOW + timedelta(seconds=elapsed)
    expiry = NOW.date().isoformat()
    listing = Feed(Snapshot([{"symbol":"SPY", "expiry":expiry}], {"symbol":"SPY"}, NOW))
    monkeypatch.setattr(engine, "contract_expirations", lambda _: listing)
    def book(source, age):
        base = quote_feed(0, ctx, "call", source=source)
        row = dict(base.rows[0], updated_at=(NOW-timedelta(seconds=age)).isoformat())
        return Feed(Snapshot([row], base.snapshot.meta, NOW))
    monkeypatch.setattr(engine, "contract_chain", lambda *a, **kw: (book("Webull", 29), "Webull"))
    ctx.schwab_store = SimpleNamespace(get=lambda *a, **kw: book("Schwab", secondary_age))
    rated = engine.recommend(ctx, PLAN, {}, remaining_loss=1000)
    row, = rated["candidates"]
    assert row["contract"] == "SPY261124C00099000"
    assert (rated["selected"] or {}).get("source") == expected
    assert not rated["alternatives"]
    if expected == "Schwab":
        assert rated["diagnostics"]["listings"][0]["rejected"] == {engine.EXPIRED_DURING_RANK:1}


@pytest.mark.parametrize("atm_has_size, selected_strike", [(True, 100), (False, 101)])
def test_paper_near_money_selects_despite_negative_path_expectancy(inputs, monkeypatch, atm_has_size, selected_strike):
    ctx, get_chain = inputs
    ctx.paper_atm_selection = True
    ctx.paper_risk_clock = lambda: NOW
    ctx.monitor_features = ("monitor", "paper")
    def sized_chain(*args, **kwargs):
        feed, source = get_chain(*args, **kwargs)
        for row in feed.rows:
            row["bid_size"] = 5 if row["strike"] != 100 or atm_has_size else 0
        return feed, source
    def flat(candles, now, plan, spot, minutes, opened):
        paths = np.full((100, minutes + 1), spot)
        return dict(close=paths, low=paths[:, 1:], high=paths[:, 1:]), 250, 2
    monkeypatch.setattr(engine, "contract_chain", sized_chain)
    monkeypatch.setattr(engine, "_market_paths", flat)
    plan = {**PLAN, "structural_risk": True, "tp1": 102.}
    old = engine.recommend(ctx, plan, {}, remaining_loss=1000)
    assert old["selected"] is None
    assert any(r.get("expected_net", 0) < 0 for r in old["candidates"])
    new = engine.recommend(ctx, plan, {}, "paper_atm", remaining_loss=1000)
    assert new["selected"]["strike"] == selected_strike
    assert new["selected"]["dte"] == min(row["dte"] for row in new["candidates"] if row["eligible"])
    assert new["selected"]["risk_reward"] >= 1.35


@pytest.mark.parametrize("budget,capacity,gate", [
    (1., 5000., "debit_budget"), (10000., .01, "remaining_daily_risk"),
])
def test_atm_ranking_ignores_legacy_dollar_limits(inputs, monkeypatch, budget, capacity, gate):
    ctx, chain = inputs
    ctx.paper_atm_selection = True
    ctx.paper_risk_clock = lambda: NOW
    ctx.monitor_features = ("monitor", "paper")

    def sized_chain(*args, **kwargs):
        feed, source = chain(*args, **kwargs)
        for row in feed.rows:
            row["bid_size"] = 5
        return feed, source

    monkeypatch.setattr(engine, "contract_chain", sized_chain)
    plan = {**PLAN, "structural_risk": True, "tp1": 102.}
    rec = engine.recommend(ctx, plan, {}, "paper_atm", remaining_loss=capacity, buying_power=(budget, 1))
    assert rec["selected"]["quantity"] == 1
    assert rec["available_contracts"] == 1 and rec["available_debit"] is None
    assert not any(row["reason"] == engine.SIZE_REASONS[gate] for row in rec["candidates"])


@pytest.mark.parametrize("age, expected", [(18, engine.BELOW_STRUCTURAL_FLOOR), (31, "Stale quote")])
def test_paper_gate_uses_priced_near_money_book_over_stale_tail(inputs, monkeypatch, age, expected):
    """Replicate the Dec 15 mix of fresh puts and many stale longer-dated listings."""
    from paper_rank_audit import RankAttempt
    from paper_scan_health import _reasons
    ctx, get_chain = inputs
    ctx.paper_atm_selection = True
    ctx.paper_risk_clock = lambda: NOW
    ctx.monitor_features = ("monitor", "paper")
    plan = {**PLAN, "direction": -1, "status": "ENTER SHORT", "structural_risk": True, "tp1": 99.7,
            "stop": 101., "movement_v3": {"state": "BEARISH IGNITION", "side": -1}}
    def priced_front(c, expiry, right, **kw):
        feed, source = get_chain(c, expiry, right, **kw)
        elapsed = age if expiry == c.session.isoformat() else 180
        for row in feed.rows:
            row.update(bid_size=5, updated_at=(NOW - timedelta(seconds=elapsed)).isoformat())
            if row["strike"] == 99:
                row.update(bid=.13, ask=.14)
        return feed, source
    monkeypatch.setattr(engine, "contract_chain", priced_front)
    trace = RankAttempt(plan, None, ctx)
    trace.start(NOW)
    result = engine.recommend(ctx, plan, {}, "paper_atm", remaining_loss=5000, trace=trace)
    trace.finish(result)
    record = trace.record()
    assert not result["selected"] and result["reason"] == record["gate"] == expected
    assert _reasons({"missing": [result["reason"]]}, ("missing",)) == [expected]
    assert record["near_money_gates"]["Stale quote"] >= 4
    assert record["listings"][-1]["cache_only"] and not record["listings"][0]["cache_only"]
    priced = [r["risk_reward"] for r in record["evaluated"] if r["risk_reward"] is not None]
    if age < 30:
        assert record["best_rejected_reward_risk"] == max(priced) < 1.35
        assert record["near_money_gates"][expected] == 2
    else:
        assert not priced and record["best_rejected_reward_risk"] is None


@pytest.mark.parametrize("scoped,late", [(0, False), (7, False), (0, True)])
def test_paper_longer_dates_cached_only_but_still_eligible_before_cutoff(inputs, monkeypatch, scoped, late):
    from contract_sources import contract_chain
    from terminal_views import Desk
    ctx, _ = inputs
    calls = []
    def options(symbol, expiry, spot, now, *, paused):
        calls.append(("Webull", expiry, paused))
        return Feed()
    def secondary(name, *, symbol, expiry, right, paused):
        calls.append(("Schwab", expiry, paused))
        day = (datetime.fromisoformat(expiry).date() - ctx.session).days
        if day != 7:
            return Feed()
        base = quote_feed(day, ctx, right, source="Schwab")
        for row in base.rows:
            row.update(bid_size=5)
        return Feed(Snapshot(base.rows, base.snapshot.meta, NOW + timedelta(seconds=int(late))))
    ctx.dte = scoped
    ctx.paper_atm_selection = True
    ctx.paper_risk_clock = lambda: NOW
    ctx.monitor_features = ("monitor","paper")
    ctx.has_webull_options = True
    ctx.webull_store = SimpleNamespace(options=options)
    ctx.schwab_store = SimpleNamespace(get=secondary)
    ctx.quote = lambda: ctx.chart_quote
    ctx.option_chain = lambda *a, **kw: Desk.option_chain(ctx, *a, **kw)
    monkeypatch.setattr(engine, "contract_chain", contract_chain)
    result = engine.recommend(ctx, {**PLAN, "structural_risk": True, "tp1": 103.}, {},
                              "paper_atm", remaining_loss=5000)
    for source in ("Webull", "Schwab"):
        assert [(day, paused) for broker, day, paused in calls if broker == source] == [
            ("2026-11-24", False), ("2026-11-25", False), ("2026-12-01", scoped != 7)]
    assert ctx.paused is False
    if late:
        assert not result["selected"]
        assert "decision timestamp" in result["diagnostics"]["listings"][-1]["issue"]
    else:
        assert result["selected"]["dte"] == 7 and result["selected"]["source"] == "Schwab"
