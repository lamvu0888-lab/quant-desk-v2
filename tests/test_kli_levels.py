from datetime import date, timedelta
from types import SimpleNamespace

from kli_levels import Level, MINUTE, _profile, _receipt, price_zones
from market_session import rth_bounds
from webull_feed import footprint_distribution

DAY = date(2026, 11, 18)
OPEN = rth_bounds(DAY)[0]


def bars(count=30, start=OPEN):
    return [{"symbol":"NVDA", "time_utc":(start+i*MINUTE).isoformat(),"open":100,"close":101,
             "high":102, "low":99,"volume":10,"vwap":100.5} for i in range(count)]


def labels(zones):
    return {c["label"]: c for z in zones for c in z["constituents"]}


def test_ranges_vwap_and_scope_are_point_in_time():
    candles = bars()
    at = OPEN+15*MINUTE
    candles[15]["high"] = 1000
    before = labels(price_zones(candles,"NVDA",DAY,at-MINUTE,101,1))
    assert "Opening range (15m) high" not in before
    levels = labels(price_zones(candles,"NVDA",DAY,at,101,1))
    assert levels["Opening range (15m) high"]["price"] == 102
    assert levels["Session VWAP"]["price"] == 100.5
    assert labels(price_zones(candles,"SPX",DAY,at,101,1)) == {}
    candles[8]["received_at"] = (at+MINUTE).isoformat()
    assert "Opening range (15m) high" not in labels(price_zones(candles,"NVDA",DAY,at,101,1))


def test_complete_prior_day_and_holiday_close():
    # Friday after Thanksgiving is a shortened session.
    day = date(2026,11,30)
    start, close = rth_bounds(date(2026,11,27))
    data = bars((close-start)//MINUTE, start)
    at = rth_bounds(day)[0]+MINUTE
    assert labels(price_zones(data,"NVDA",day,at,101,1))["Previous close"]["price"]==101
    assert "Previous day high" not in labels(price_zones(data[1:],"NVDA",day,at,101,1))


def test_related_dealer_levels_do_not_amplify_strength_and_future_is_excluded():
    now = OPEN+10*MINUTE
    ref = Level("Call wall",110,"modeled dealer",OPEN,65,"Tradytics")
    near = Level("GEX concentration",110.01,"modeled dealer",OPEN,65,"Tradytics")
    future = Level("future",120,"traded volume",now+MINUTE,60,"Webull")
    def zones(extras):
        return price_zones([],"TSLA",DAY,now,100,1,extras=extras)
    assert len(zones([ref,near,future]))==1
    assert zones([ref,near])[0]["strength"]==zones([ref])[0]["strength"]
    swing = Level("Confirmed swing high",110,"price structure",OPEN,50,"Webull")
    assert zones([ref,near,swing])[0]["strength"]>zones([ref,near])[0]["strength"]
    late = SimpleNamespace(snapshot=SimpleNamespace(received_at=now+MINUTE,meta={}),error=None)
    assert _receipt(late,now) is None


def test_profile_requires_reconciled_details_and_consecutive_completed_minutes():
    raw = {"buy_detail":{"100":10,"101":2},"sell_detail":{"100":5,"99":3}}
    bins = footprint_distribution(raw,12,8)
    assert bins=={"100.0":15,"101.0":2,"99.0":3}
    assert footprint_distribution(raw,15,8)=={}
    end = OPEN+5*MINUTE
    points = [{"time":(OPEN+i*MINUTE).isoformat(),"volume_at_price":bins} for i in range(1,6)]
    records = _profile(points,end,end,OPEN)
    assert next(r.price for r in records if r.label.endswith("POC"))==100
    assert _profile(points[1:],end,end,OPEN)==[]


def test_history_starts_only_after_stamped_level_and_reports_reaction():
    data = bars(12)
    for b in data:
        b.update(open=102,close=102,high=102.1,low=101.9)
    data[2].update(low=100)
    data[8].update(low=100)
    ref = Level("Put wall",100,"modeled dealer",OPEN+5*MINUTE,65,"Tradytics")
    z = next(z for z in price_zones(data,"NVDA",DAY,OPEN+12*MINUTE,102,1,extras=[ref])
             if "modeled dealer" in z["families"])
    for e in z["history"]:
        assert e["at"] >= ref.at.isoformat()
    # Strip updated nearby technical zones to test this historical reference in isolation.
    from kli_levels import _history, _minutes
    hist = _history(_minutes(data,"NVDA",OPEN+12*MINUTE),100,.12,ref.at,1)
    assert [e["at"] for e in hist] == [(OPEN+8*MINUTE).isoformat()]
    assert hist[0]["outcome"]=="held"


def test_provider_strikes_are_scoped_and_never_precede_receipt():
    from kli_levels import _dealer
    from tradytics_feed import Feed, Snapshot
    now = OPEN + 30*MINUTE
    stamp = now-MINUTE
    obj = dict(symbol="AMD",greek="gamma",spot=125,expiry="2026-11-20",unit="usd_per_1pct_move",
               time=stamp.isoformat(),total=5,rows=[{"strike":120,"net":100},{"strike":130,"net":-95}],
               levels={"flip":125.2})
    feed = Feed(Snapshot(obj,{"symbol":"AMD","expiry":obj["expiry"]},now))
    ctx = SimpleNamespace(ticker="AMD",expiry=obj["expiry"],now=now,session=DAY,paused=False)
    assert {r.price for r in _dealer(ctx,{"gamma_feed":feed},now,False)} == {120,125.2,130}
    assert _dealer(ctx,{"gamma_feed":feed},stamp,False)==[]
    ctx.ticker="SPY"
    assert _dealer(ctx,{"gamma_feed":feed},now,False)==[]


def test_extended_session_levels_are_verified_inputs_only(tmp_path):
    from kli_levels import _sessions
    from gemini_advisor import AdvisorQueue
    from research_journal import Journal
    journal=Journal(tmp_path/"test.sqlite",dsn="")
    queue=AdvisorQueue(journal)
    queue.start()
    ctx=SimpleNamespace(ticker="QQQ",session=DAY,journal=journal)
    window=dict(end=OPEN.isoformat(),coverage="complete",ticker="QQQ",source="Webull",
                attempts={"Webull M5":{"status":"verified"}},high=510,low=505)
    payload=dict(symbol="QQQ",session=str(DAY),sessions={"PRE":window,"OVN":dict(window,coverage="partial")})
    with journal.connection() as db:
        queue.enqueue(db,"kli-test-plan","plan","QQQ",str(DAY),OPEN,payload,(OPEN+60*MINUTE).timestamp())
    assert _sessions(ctx,OPEN-MINUTE)==[]
    levels=_sessions(ctx,OPEN+MINUTE)
    assert {(l.label,l.price) for l in levels}=={("Premarket high",510),("Premarket low",505)}
