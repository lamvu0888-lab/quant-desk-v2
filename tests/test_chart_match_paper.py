"""Local closed-bar fixtures for the independent paper producer."""
from datetime import timedelta
from unittest.mock import Mock

import pytest

from market_session import rth_bounds
from tests.test_chart_match import bars, DAY
from tests.test_profile_context import feed, workspace
from research_journal import Journal


def chart_bars(journal, symbol="SPY", days=3):
    """A real match on both intervals. Only the synthetic OHLC inputs are prescribed."""
    current = bars(DAY, 60, wave=.05, slope=.01)
    current[-1].update(close=100.74, high=100.75)
    for day in ("2026-12-09","2026-12-10","2026-12-11")[:days]:
        prior = bars(day)
        for i, bar in enumerate(prior):
            if i < 51:
                bar.update({k:current[i+9][k] for k in ("open","high","low","close")})
            else:
                price = 100.74 + .1*min(i-50,9)
                bar.update(open=price, close=price, high=price+.02, low=price-.02)
        at = rth_bounds(day)[1] + timedelta(minutes=15)
        journal.insert(f"cash:{symbol}:{day}", symbol, "paper_cash_history", day, at,
                       dict(symbol=symbol, source="Schwab", session=day, complete=True,
                            label_only=True, received_at=at.isoformat(), bars=prior))
    return current


def setup_scan(tmp_path, monkeypatch, symbol="SPY", days=3):
    journal = Journal(tmp_path/"cash.sqlite",dsn="")
    ctx, read = workspace(symbol)
    ctx.now = rth_bounds(DAY)[0]+timedelta(minutes=60,seconds=3)
    ctx.session = ctx.now.date()
    ctx.journal = journal
    ctx.scope, ctx.expiry, ctx.expiry_waiting = "0 DTE", DAY, False
    ctx.chart_quote = {"price":100.74,"at":ctx.now,"source":"Schwab"}
    ctx.paper_atm_selection = True
    ctx.paper_risk_clock = lambda:ctx.now
    ctx.monitor_features = ("monitor","paper")
    read.update(bars=feed({},symbol,ctx.now),bars_ready=True,bars_usable=True,
                minute_close=ctx.now.replace(second=0),candles=chart_bars(journal,symbol,days),
                regime={"label":"Expanding","atr":.5})
    monkeypatch.setattr("terminal_views._current_cash_pair",lambda *_:True)
    monkeypatch.setenv("QD_CHART_MATCH_PAPER_ENTRIES","true")
    monkeypatch.setenv("QD_PAPER_TRADE_RISK","200")
    payload = dict(phase="evaluated", source=ctx.price_provider, scan_grants=["monitor","paper"],
                   _chart_context=dict(symbol=symbol))
    return journal,ctx,read,payload


def rank(worker,plan,read,*,mode,track):
    assert not worker.paper_atm_selection and mode=="risk_adjusted"
    assert track=="Chart Match Breakout" and plan["status"]=="ENTER LONG"
    times = [r["time_utc"] for r in read["candles"]]
    assert times==sorted(set(times)) and 120<=len(times)<=2400
    assert times[-1] == (read["minute_close"]-timedelta(minutes=1)).isoformat()
    now, symbol = worker.now, worker.ticker
    t = now.isoformat()
    root = "SPXW" if symbol=="SPX" else symbol
    row = dict(symbol=symbol, contract=root+"261214C00101000",strike=101.,expiry=DAY,
               type="call",multiplier=100, standard=True, bid=1.,ask=1.01,bid_size=2.,ask_size=2.,
               source="Schwab",quote_at=t,received_at=t,delay_minutes=0,eligible=True,quantity=2,
               risk_per_contract=33.,risk_reward=1.6,expected_net=30.)
    rec = dict(selected=row,status="qualified",origin=t,expires_at=(now+timedelta(seconds=30)).isoformat(),
               capacity_track=track,daily_capacity=1000.,capacity_checked_at=t,daily_capacity_verified=True,
               mode=mode,symbol=symbol,direction=1,stop=plan["stop"],target=plan["tp1"],hold=15,
               spot=100.74,spot_at=t,simulated=False)
    return dict(plan,contract_recommendation=rec)


@pytest.mark.parametrize("symbol",["SPY","QQQ","SPX"])
def test_live_breakout_is_independent_and_deduplicated(tmp_path,monkeypatch,symbol):
    import chart_match_paper as cm
    j,ctx,read,payload = setup_scan(tmp_path,monkeypatch,symbol)
    monkeypatch.setattr("decision_flow.finalize_contract",rank)
    other_scan = payload.copy()
    cm._observe(j,ctx,read,payload,lambda:ctx.now,lambda:True)
    assert payload["families"][cm.KEY]=="candidate queued", payload
    assert payload["chart_match_review"]["status"]=="CONFIRMED"
    assert ctx.paper_atm_selection and len(read["candles"])==60
    cm.record(j,ctx,read,other_scan,clock=lambda:ctx.now,still_allowed=lambda:True)
    assert not other_scan.get("refs")
    row, = j.records(symbol,cm.KIND)
    assert row["id"]==payload["refs"][cm.KEY]
    plan = row["payload"]["plan"]
    assert plan["score"]==80 and plan["stop"]<plan["invalidation"]<plan["trigger"]<plan["entry"]
    assert cm.valid_chart_intent(symbol,cm.NAME,row["payload"],row["origin"])
    choice = plan["contract_recommendation"]["selected"]
    choice.update(ask=150., bid=149.99, risk_per_contract=7000.)
    assert cm.valid_chart_intent(symbol,cm.NAME,row["payload"],row["origin"])
    for update in (dict(ask=50.,bid=51.),dict(quantity=3),dict(risk_per_contract=0.),
                   dict(ask_size=1.),dict(eligible=False),dict(expected_net=-1.),dict(delay_minutes=15)):
        old = choice.copy()
        choice.update(update)
        assert not cm.valid_chart_intent(symbol,cm.NAME,row["payload"],row["origin"])
        choice.update(old)
    plan["chart_match"]["status"]="WATCH"
    assert not cm.valid_chart_intent(symbol,cm.NAME,row["payload"],row["origin"])


@pytest.mark.parametrize("fault",["preview","permission","watchlist","paused","grants","late","toggle",
                                  "history","unverified","price","clock","atr","minute","ready"])
def test_no_rank_or_entry_on_failed_gate(tmp_path,monkeypatch,fault):
    import chart_match_paper as cm
    j,ctx,read,payload = setup_scan(tmp_path,monkeypatch,days=2 if fault=="history" else 3)
    never = Mock()
    monkeypatch.setattr("decision_flow.finalize_contract",never)
    if fault=="preview": ctx.preview=True
    if fault=="watchlist": ctx.monitor_features=("monitor",)
    if fault=="paused": ctx.paused=True
    if fault=="grants": payload["scan_grants"]=["paper"]
    if fault=="late": ctx.chart_quote["at"]-=timedelta(seconds=31)
    if fault=="toggle": monkeypatch.setenv("QD_CHART_MATCH_PAPER_ENTRIES","false")
    if fault=="unverified": monkeypatch.setattr("terminal_views._current_cash_pair",lambda *_:False)
    if fault=="price": ctx.chart_quote["price"]=100.1
    if fault=="clock": ctx.paper_risk_clock=None
    if fault=="atr": read["regime"].pop("atr")
    if fault=="minute": read["minute_close"]-=timedelta(minutes=1)
    if fault=="ready": read["bars_ready"]=False
    cm._observe(j,ctx,read,payload,lambda:ctx.now,lambda:fault!="permission")
    never.assert_not_called()
    assert not payload.get("refs") and not j.records(ctx.ticker,cm.KIND)
    assert payload["chart_match_reasons"]


@pytest.mark.parametrize("fault",["missing","atm","revoke","expired"])
def test_no_substitute_or_stale_reservation(tmp_path,monkeypatch,fault):
    import chart_match_paper as cm
    j,ctx,read,payload = setup_scan(tmp_path,monkeypatch)
    def ranking(*args,**kwargs):
        result = rank(*args,**kwargs)
        rec = result["contract_recommendation"]
        if fault=="missing": rec.update(selected=None,status="unavailable")
        if fault=="atm": rec.update(strategy_only=True)
        return result
    ranked = Mock(side_effect=ranking)
    monkeypatch.setattr("decision_flow.finalize_contract",ranked)
    clock = lambda:ctx.now+timedelta(seconds=31 if ranked.called and fault=="expired" else 0)
    cm.record(j,ctx,read,payload,clock=clock,still_allowed=lambda:not ranked.called or fault!="revoke")
    ranked.assert_called_once()
    assert not payload.get("refs") and not j.records(ctx.ticker,cm.KIND)
