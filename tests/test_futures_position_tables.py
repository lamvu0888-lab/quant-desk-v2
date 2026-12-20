"""Inline paper tables: root isolation, real recorded values, no invented marks."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3
from pathlib import Path

import pytest

from futures_lab.control import (
    history_dates, latest, open_position_rows, pending_order_rows, trade_history_rows,
    _render_positions, _render_history,
)
from futures_lab.engine import STRATEGIES
from futures_lab.worker import blank, KIND
from futures_lab.performance import performance

NOW = datetime(2026, 12, 18, 15, tzinfo=timezone.utc)
DAY = "2026-12-18"
A, B = STRATEGIES[:2]

def sample(root):
    s = blank(DAY)
    code = f"/{root}H27"
    s["contract"] = code
    s["closed"] = (NOW+timedelta(minutes=30)).isoformat()
    s["positions"][A] = dict(
        contract=code, side=1, qty=1, fill=6000., stop=5990., target=6020.,
        score=80, filled_at=(NOW-timedelta(minutes=8)).isoformat(), fill_source="Schwab",
    )
    s["pending"][B] = dict(
        side=-1, entry=6002., stop=6012., target=5980., score=70,
        reason="VWAP rejection", seen_at=(NOW-timedelta(seconds=10)).isoformat(),
    )
    s["quote"] = dict(source="Schwab", contract=code, at=NOW.isoformat(), observed=NOW.isoformat(),
                      bid=6001., ask=6001.25, bid_size=3, ask_size=3)
    s["trades"][A] = [dict(**s["positions"][A], exit=6005., exit_at=NOW.isoformat(),
                           exit_reason="target", pnl=22.5)]
    return s

@pytest.mark.parametrize("root", ["MES", "MNQ"])
def test_inline_rows(root):
    s = sample(root)
    p = performance(root,s,NOW)
    opened = open_position_rows(s,p.marks,NOW)
    assert len(opened)==1 and opened[0]["Contract"]==f"/{root}H27"
    assert opened[0]["Entry"]==6000 and opened[0]["Current (exit side)"]==6001
    assert opened[0]["Held (min)"]==8 and opened[0]["Unrealized P/L ($)"]==p.marks[A]/100
    assert opened[0]["Side"]=="LONG" and opened[0]["Stop"]==5990.
    pending = pending_order_rows(s,NOW)
    assert pending[0]["Side"]=="SHORT" and pending[0]["Reference entry"]==6002
    assert "Pending" in pending[0]["Status"] and "P/L" not in pending[0]
    assert "Expired" in pending_order_rows(s,NOW+timedelta(seconds=60))[0]["Status"]
    assert trade_history_rows(s)[0]["Net P/L ($)"]==22.5

def test_stale_quote_and_legacy_history():
    s=sample("MES")
    q=performance("MES",s,NOW+timedelta(seconds=46))
    opened=open_position_rows(s,q.marks,NOW+timedelta(seconds=46))[0]
    assert opened["Current (exit side)"] is None and opened["Unrealized P/L ($)"] is None
    assert "unavailable" in opened["Status"]
    s["trades"][A].append(dict(pnl=-0.5))
    h=trade_history_rows(s)
    assert [r["Net P/L ($)"] for r in h]==[22.5,-0.5]
    assert h[1]["Closed (ET)"]=="—"

def test_history_is_root_scoped_and_sections_render(tmp_path):
    from streamlit.testing.v1 import AppTest
    path = tmp_path/"paper.sqlite"
    def connect(): return sqlite3.connect(path)
    with connect() as db:
        db.execute("create table qd25_observation(symbol,kind,scope,origin,payload)")
        for root,day in [("MES",DAY),("MES","2026-12-17"),("MNQ",DAY)]:
            s=sample(root)
            s["session"]=day
            db.execute("insert into qd25_observation values(?,?,?,?,?)",
                       (root,KIND,day,NOW.isoformat(),json.dumps(s)))
    assert history_dates(connect,"MES")==[DAY,"2026-12-17"]
    assert history_dates(connect,"MNQ")==[DAY]
    assert latest(connect,"MES","2026-12-17")[0]=="2026-12-17"
    app_code = f"""
import sqlite3
from datetime import datetime
import streamlit as st
from futures_lab.control import latest, _render_positions, _render_history, public_book
from futures_lab.performance import performance
connect=lambda: sqlite3.connect({str(path)!r})
root=st.radio("Market",["MES","MNQ"])
day,at,s=latest(connect,root)
now=datetime.fromisoformat({NOW.isoformat()!r})
_render_positions(st,s,performance(root,s,now).marks,now)
_render_history(st,connect,root,day,s)
"""
    app=AppTest.from_string(app_code).run()
    for root in ("MES","MNQ"):
        app.radio[0].set_value(root).run()
        assert not app.exception
        assert [x.value for x in app.subheader]==["Open positions","Pending orders","Trade history"]
        assert len(app.dataframe)==3
        assert app.dataframe[0].value.iloc[0]["Contract"]==f"/{root}H27"
        assert len(app.selectbox[0].options)==(2 if root=="MES" else 1)

    # Run the actual public MES/MNQ view; assert top-to-bottom UI order
    # (not just the presence of separate tables).
    full_code = f"""
import sqlite3
import streamlit as st
from futures_lab.control import public_book
connect=lambda: sqlite3.connect({str(path)!r})
root=st.radio("Market",["MES","MNQ"])
public_book(connect,root)
"""
    full=AppTest.from_string(full_code).run()
    for root in ("MES","MNQ"):
        full.radio[0].set_value(root).run()
        assert not full.exception
        layout=[(e.type, getattr(e,"value",None) if e.type=="subheader" else
                 getattr(e,"label",None) if e.type=="metric" else None) for e in full]
        cards=layout.index(("html",None))
        positions=layout.index(("subheader","Open positions"))
        pending=layout.index(("subheader","Pending orders"))
        bars=layout.index(("metric","Closed bars"))
        history=layout.index(("subheader","Trade history"))
        assert cards < positions < pending < bars < history
        assert full.dataframe[0].value.iloc[0]["Contract"]==f"/{root}H27"
        assert full.dataframe[1].value.iloc[0]["Contract"]==f"/{root}H27"
