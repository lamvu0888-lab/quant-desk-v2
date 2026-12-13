import math
from datetime import datetime,timedelta,timezone
import numpy as np
import pytest
from market_session import rth_bounds


@pytest.fixture
def candles():
    rng=np.random.default_rng(447);rows=[];price=600.
    for day in ('2026-10-30','2026-11-02','2026-11-03'):
        start,close=rth_bounds(day)
        for i in range(390):
            o=price;price*=math.exp(float(rng.normal(0,.0007)))
            rows.append({'time_utc':(start+timedelta(minutes=i)).isoformat(),'open':o,
                         'high':max(o,price)*1.0001,'low':min(o,price)*.9999,'close':price,
                         'volume':10000.,'closed':True})
    return rows


@pytest.fixture
def overview_payload():
    import json

    def payload(app):
        component = next(node.proto for node in app.get("component_instance")
                         if node.proto.component_name.endswith(".market_board"))
        return json.loads(component.json_args)["data"]
    return payload


@pytest.fixture
def overview_spec(overview_payload):
    return lambda app: overview_payload(app)["priceFigure"]


@pytest.fixture
def chart_change(overview_payload):
    from market_board import apply_chart_change

    def change(app, interval=None, **filters):
        data = overview_payload(app)
        event = dict(ticker=data["ticker"], interval=interval or data["interval"])
        if filters:
            event["filters"] = filters
        state = {"desk_ticker": data["ticker"], "overview_timeframe": data["interval"]}
        apply_chart_change(state, event)
        for key, value in state.items():
            if key != "desk_ticker":
                app.session_state[key] = value
        app.run()
        assert not app.exception
        return overview_payload(app)
    return change
