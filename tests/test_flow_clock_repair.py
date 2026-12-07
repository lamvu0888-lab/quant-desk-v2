from datetime import date,timedelta
from types import SimpleNamespace

import pytest

from flow_diagnostics import flow_health
from futures_proxy import pressure_health
from kli_engine import _flow_values
from market_session import rth_bounds
from terminal_data import scope_timeline
from tradytics_feed import Feed, FeedError, Snapshot

DAY = date(2026,12,4)
OPEN, _ = rth_bounds(DAY)
MINUTE = timedelta(minutes=1)
NOW = OPEN + 45*MINUTE
CTX = SimpleNamespace(now=NOW,ticker="SPX",expiry=str(DAY),session=DAY,paused=False)


def timeline(nets, *, received=NOW, step=5, lag=0, metadata=None):
    rows = [{"time":(NOW-(lag+(len(nets)-i)*step)*MINUTE).isoformat(),"net_premium_usd":value}
            for i,value in enumerate(nets)]
    raw = Feed(Snapshot(rows,metadata or {"interval":f"{step}m","symbol":"SPX"},received))
    return scope_timeline(lambda *a,**k:raw,NOW,0,symbol="SPX",interval=f"{step}m")


def test_independent_clocks_and_signed_confirmation():
    ok = flow_health(timeline([100,200]),CTX,5,NOW,1,100,2)
    assert (ok["status"],ok["confirmation"],ok["available"])==("fresh","confirmed",2)
    assert flow_health(timeline([-200,-400]),CTX,5,NOW,1,100,2)["confirmation"]=="contrary"
    assert flow_health(timeline([-1000,3000]),CTX,5,NOW,1,100,2)["confirmation"]=="mixed"
    assert flow_health(timeline([10,200]),CTX,5,NOW,1,100,2)["confirmation"]=="below_floor"
    assert flow_health(timeline([100,200],lag=5),CTX,5,NOW,1,100,2)["status"]=="late"
    assert flow_health(Feed(),CTX,1,NOW,1,20,3)["status"]=="missing"
    assert flow_health(timeline([100,200]),CTX,5,NOW-MINUTE,1,100,2)["status"]=="mismatched"


@pytest.mark.parametrize("step,count", [(1, 3), (5, 2)])
def test_all_native_bins_without_cash_close_leave_direction_unevaluated(step, count):
    feed = timeline([200] * count, step=step)
    mismatch = flow_health(feed, CTX, step, None, 1, 100, count)
    assert mismatch["available"] == mismatch["required"] == count
    assert (mismatch["status"], mismatch["confirmation"]) == ("mismatched", "not_evaluated")

    incomplete = flow_health(timeline([200], step=step), CTX, step, NOW, 1, 100, count)
    assert (incomplete["available"], incomplete["confirmation"]) == (1, "missing_bins")


def test_forming_at_http_receipt_is_never_a_completed_bin():
    feed = timeline([500,900],received=NOW-timedelta(seconds=1))
    assert len(feed.rows)==1
    assert flow_health(feed,CTX,5,NOW,1,100,2)["status"]=="late"
    assert timeline([500],metadata={"timeframe":"1m"}).error
    rows=[{"time":(NOW-5*MINUTE).isoformat(),"net_premium_usd":600}]
    raw=Feed(Snapshot(rows*2,{"interval":"5m"},NOW))
    assert not scope_timeline(lambda *a,**k:raw,NOW,0,symbol="SPX",interval="5m").rows


def test_synchronized_bin_ages_on_own_clock_and_is_not_synthesized():
    now=OPEN+9*MINUTE
    close=OPEN+5*MINUTE
    ctx=SimpleNamespace(now=now,ticker="SPX",expiry=str(DAY))
    feed=Feed(Snapshot([{"time":OPEN.isoformat(),"net_premium_usd":-500}],
                        {"interval":"5m","symbol":"SPX"},close))
    assert _flow_values(feed,ctx,close,5,1)==[-500]
    assert _flow_values(feed,ctx,now,1,3)==[None]*3


def test_cloud_footprint_entitlement_and_contract_precede_pressure_label():
    points = [{"time":(NOW-i*MINUTE).isoformat(),"delta":200-i} for i in (2,1,0)]
    def feed(contract="MESZ6",**extra):
        data=dict(points=points,contract=contract,footprint_status="Aligned footprint available",
                  footprint_received_at=NOW.isoformat(),**extra)
        return Feed(Snapshot(data,{"symbol":contract,"delay_minutes":0},NOW))
    assert pressure_health(feed(),"MES",NOW,NOW,future=True)["status"]=="aligned"
    assert pressure_health(feed(),"ES",NOW,NOW,future=True)["status"]=="unverified"
    denied=Feed(Snapshot({"contract":"ESZ6","points":[],"footprint_status":"FOOTPRINT ACCESS DENIED"},
                         {"symbol":"ESZ6","delay_minutes":0},NOW))
    assert pressure_health(denied,"ES",NOW,NOW,future=True)["status"]=="denied"
    assert pressure_health(Feed(error=FeedError("WEBULL UNAVAILABLE","HTTP 403")),"SPY",NOW,NOW)["status"]=="denied"
    assert pressure_health(feed(),"MES",NOW+MINUTE,NOW+MINUTE,future=True)["status"]=="late"


@pytest.mark.parametrize("impersonator",["ES sampled-price estimate","TradingView ES footprint","SPY proxy footprint"])
def test_kli_opening_exception_rejects_unverified_pressure_label(impersonator, monkeypatch):
    monkeypatch.setenv("QD_FOOTPRINT_ENABLED", "true")
    from tests.test_kli_opening_worker import opening_inputs, ZONE, TARGETS
    from kli_engine import evaluate
    ctx,read,plan=opening_inputs()
    plan["movement_v3"]["quality"]["cvd"]=impersonator
    out=evaluate(ctx,read,plan,[ZONE,*TARGETS],minute_flow=Feed())
    assert not out.get("opening_fallback") and out["status"]=="REVERSAL WATCH"
