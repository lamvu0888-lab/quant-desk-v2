from datetime import datetime, timezone

from futures_proxy import activity, choose_contract, recent_pressure
from datetime import timedelta
from terminal_charts import futures_activity_figure


def test_contract_roll_and_cvd_entitlement():
    assert choose_contract([{'symbol':'ESZ6','code':'ES','status':'OC','last_trading_date':'2026-12-18'},
                            {'symbol':'ESH7','code':'ES','status':'OC','last_trading_date':'2027-03-19'}],
                           'ES','2026-11-13') == 'ESZ6'
    now=datetime(2026,11,13,15,32,tzinfo=timezone.utc)
    bars={'result':[{'symbol':'ESZ6','delay_minutes':0,'result':[
        {'time':'2026-11-13T15:29:00+00:00','volume':'100'},
        {'time':'2026-11-13T15:30:00+00:00','volume':'120'}]}]}
    footprint={'result':[{'symbol':'ESZ6','delay_minutes':0,'result':[
        {'time':'2026-11-13T15:29:00+00:00','buy_total':'60','sell_total':'40'},
        {'time':'2026-11-13T15:30:00+00:00','buy_total':'45','sell_total':'75'}]}]}
    points=activity(bars,footprint,'ESZ6',now,'2026-11-13')
    assert [p['volume'] for p in points]==[100,120]
    assert [p['cvd'] for p in points]==[20,-10]
    assert all(p['cvd'] is None for p in activity(bars,None,'ESZ6',now,'2026-11-13'))
    footprint['result'][0]['delay_minutes']=15
    assert all(p['cvd'] is None for p in activity(bars,footprint,'ESZ6',now,'2026-11-13'))


def test_es_proxy_draws_only_returned_contract_data():
    now = datetime(2026, 11, 13, 15, 31, tzinfo=timezone.utc)
    point = {"time": now.isoformat(), "volume": 120, "cvd": 30}
    fig = futures_activity_figure([point], "ESZ6")
    assert [trace.name for trace in fig.data] == ["ESZ6 volume", "ESZ6 footprint CVD"]
    volume_only = futures_activity_figure([{**point, "cvd": None}], "ESZ6")
    assert [trace.name for trace in volume_only.data] == ["ESZ6 volume"]


def test_pressure_requires_ten_matching_observed_footprint_minutes():
    end = datetime(2026, 11, 13, 15, 40, tzinfo=timezone.utc)
    rows = [{"time": (end - timedelta(minutes=9-i)).isoformat(), "volume": 100,
             "delta": 10, "cvd": (i+1)*10} for i in range(10)]
    assert recent_pressure(rows, end.isoformat()) == {"delta": 100, "volume": 1000,
                                                       "count": 10, "close": end.isoformat()}
    assert recent_pressure(rows, (end - timedelta(minutes=1)).isoformat()) is None
    assert recent_pressure([{**rows[0], "delta": None}, *rows[1:]], end.isoformat()) is None
    assert recent_pressure([*rows[:4], {**rows[4], "time": rows[3]["time"]}, *rows[5:]], end.isoformat()) is None


def test_minute_price_alignment_survives_missing_or_invalid_footprint():
    from futures_proxy import price_confirmation
    now = datetime(2026,11,13,15,32,tzinfo=timezone.utc)
    wrapper = {"symbol":"ESZ6","delay_minutes":0}
    bars = {**wrapper, "result":[
        {"time":"2026-11-13T15:30:00Z","volume":"100","close":"6500"},
        {"time":"2026-11-13T15:31:00Z","volume":"120","close":"6510"},
        {"time":"2026-11-13T15:32:00Z","volume":"20","close":"6550"},
    ]}
    bad_footprint = {**wrapper, "result":[
        {"time":"2026-11-13T15:30:00Z","buy_total":"70","sell_total":"30","forming":True},
        {"time":"2026-11-13T15:31:00Z","buy_total":"75","sell_total":"45","closed":False},
    ]}
    points = activity(bars,bad_footprint,"ESZ6",now,"2026-11-13")
    assert len(points) == 2 and all(p["delta"] is None for p in points)
    assert price_confirmation(points,now,"ESZ6")["direction"] == 1
    assert price_confirmation(points,now+timedelta(minutes=1),"ESZ6") is None


def test_store_reads_futures_prices_without_footprint_and_schedules_by_bar_clock():
    from types import SimpleNamespace
    from webull_feed import WebullFeedStore
    from tradytics_feed import Snapshot
    now = datetime(2026,11,13,15,32,10,tzinfo=timezone.utc)
    completed = {"time":now.replace(second=0).isoformat()}
    snap = Snapshot({"points":[completed]}, {}, now)
    assert WebullFeedStore._refresh_delay(None,"futures",snap) == 52
    assert WebullFeedStore._refresh_delay(None,"futures",Snapshot(snap.data,{},now+timedelta(seconds=55))) == 5

    class Adapter:
        data = SimpleNamespace(
            instrument=SimpleNamespace(get_futures_instrument=None),
            futures_market_data=SimpleNamespace(get_futures_history_bars=None),
        )
        def request(self, label, method, budget, **params):
            calls.append(label)
            if label == "Futures contracts":
                return [{"symbol":"ESZ6","code":"ES","status":"OC","last_trading_date":"2026-12-18"}]
            assert label == "Futures candles"
            assert params["symbols"] == "ESZ6" and params["real_time_required"] is True
            return {"symbol":"ESZ6","delay_minutes":0,"result":[]}

    calls = []
    sut = SimpleNamespace(_client=Adapter, _futures_contracts={}, budget=None,
                          settings=SimpleNamespace(endpoint="api.webull.com"))
    key = ("ES","2026-11-13")
    first = WebullFeedStore._read_futures(sut,key)[key]
    WebullFeedStore._read_futures(sut,key)
    assert first.meta["delay_minutes"] == 0
    assert calls == ["Futures contracts","Futures candles","Futures candles"]
