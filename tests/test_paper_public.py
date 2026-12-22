import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from futures_lab.control import report
from futures_lab.engine import STRATEGIES
from futures_lab.paper_public import performance, prior_realized, cards
from futures_lab.worker import blank, KIND

NOW=datetime(2026,12,18,14,tzinfo=timezone.utc)
DAY="2026-12-18"
A,B=STRATEGIES[:2]


def session(root="MES"):
    s=blank(DAY)
    code=f"/{root}H27"
    s["contract"]=code
    s["trades"][A]=[dict(pnl=10.25),dict(pnl=-3.50)]
    s["positions"][A]=dict(qty=1,side=1,fill=6000.,contract=code,filled_at=(NOW-timedelta(minutes=1)).isoformat())
    s["quote"]=dict(source="Schwab",contract=code,at=NOW.isoformat(),observed=NOW.isoformat(),
                    bid=6001.,ask=6001.25,bid_size=3,ask_size=3)
    s["replay"]=dict(pnl=99999)
    s["pending"][B]=dict(pnl=99999)
    return s


def test_snapshot_freshness_overnight():
    from futures_lab.paper_public import snapshot_label
    from futures_lab.sessions import phase
    at = datetime(2026, 12, 22, 10, 35, 6, tzinfo=timezone.utc)
    for now in (at, at - timedelta(hours=10)):
        day = "2026-12-22"
        market = phase(now)
        assert market.startswith("Overnight")
        assert snapshot_label(day, now, now, market) == "Current session"
        assert snapshot_label(day, now - timedelta(seconds=91), now, market) == "Stale snapshot"
        assert snapshot_label("2026-12-21", now, now, market) == "Historical snapshot"
        assert snapshot_label(day, now, now, "Closed") == "Historical snapshot"
        assert snapshot_label(day, now + timedelta(seconds=1), now, market) != "Current session"


def test_session_only_card_keeps_unknown_totals():
    s = session()
    s["quote"].update(bid=6001.25, ask=6001.50)
    s["trades"][A] = [dict(pnl=-762.50)]
    p = performance("MES", s, NOW, None)
    assert p.total is None and p.realized is None
    html = cards(p, cumulative=True)
    assert "Session P/L" in html and "−$758.75" in html and "+$3.75" in html
    assert "Total P/L" not in html
    stale = cards(performance("MES", s, NOW+timedelta(seconds=46), None), cumulative=True)
    assert "−$762.50" in stale and "−$758.75" not in stale and stale.count("—") == 2


@pytest.mark.parametrize("issue", ["duplicate", "position", "invalid", "unresolved"])
def test_incomplete_history_session_only(tmp_path, monkeypatch, issue):
    from streamlit.testing.v1 import AppTest
    from futures_lab.paper_public import HistoryError
    path = tmp_path / "journal.sqlite"
    old = "2026-12-17"
    with sqlite3.connect(path) as db:
        db.execute("create table qd25_observation(symbol,kind,scope,origin,payload)")
        for root in ("MES", "MNQ"):
            for date in (old, DAY):
                s = blank(date)
                s["trades"][A] = [dict(pnl=-762.50 if date == DAY else 10)]
                if date == old:
                    if issue == "position":
                        s["positions"][A] = {"qty": 1}
                    if issue == "invalid":
                        s["real_trading"] = True
                    if issue == "unresolved":
                        s["status"] = "prior session unresolved"
                count = 2 if date == old and issue == "duplicate" else 1
                db.executemany("insert into qd25_observation values(?,?,?,?,?)",
                               [(root, KIND, date, NOW.isoformat(), json.dumps(s))]*count)
    monkeypatch.setenv("MONITOR_JOURNAL_PATH", str(path))
    monkeypatch.setenv("MONITOR_JOURNAL_DSN", "")
    app = AppTest.from_file("../paper_dashboard.py", default_timeout=30).run()
    for root in ("MES", "MNQ"):
        with pytest.raises(HistoryError, match=old):
            prior_realized(lambda: sqlite3.connect(path), root, DAY)
        app.segmented_control(key="paper_market").set_value(root).run()
        assert not app.exception
        assert any("Session P/L" in x.proto.body and "−$762.50" in x.proto.body for x in app.get("html"))
        assert any("Session only" in c.value and old in c.value for c in app.caption)


def test_public_app_two_roots_synthetic_history(tmp_path,monkeypatch):
    """Synthetic allocations match previously verified aggregate values only."""
    from streamlit.testing.v1 import AppTest
    path = tmp_path / 'synthetic.sqlite'
    fixture = [('MES',541,-194625,1525,'−$1,931.00','+$15.25'),
               ('MNQ',351,-48450,-200,'−$486.50','−$2.00')]
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE qd25_observation(symbol,kind,scope,origin,payload)")
        for root,n,prior,session_net,_,_ in fixture:
            unit,rem=divmod(prior,n)
            fills=[dict(pnl=(unit+int(i<rem))/100) for i in range(n)]
            for day,rows in [('2026-12-18',fills[:20]),('2026-12-21',fills[20:]),
                             ('2026-12-22',[dict(pnl=session_net/100)])]:
                s=blank(day)
                s['trades'][A]=rows
                db.execute('INSERT INTO qd25_observation VALUES(?,?,?,?,?)',
                           (root,KIND,day,day+'T13:30:00+00:00',json.dumps(s)))
    before=path.read_bytes()
    monkeypatch.setenv('MONITOR_JOURNAL_PATH',str(path))
    monkeypatch.setenv('MONITOR_JOURNAL_DSN','')
    app=AppTest.from_file('../paper_dashboard.py',default_timeout=40).run()
    for root,_,prior,_,total,label in fixture:
        assert prior_realized(lambda:sqlite3.connect(path.as_uri()+'?mode=ro',uri=True),root,'2026-12-22')==prior
        app.segmented_control(key='paper_market').set_value(root).run()
        assert not app.exception
        assert any('Total P/L' in h.proto.body and total in h.proto.body and label in h.proto.body for h in app.get('html'))
    assert path.read_bytes()==before
