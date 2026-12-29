"""Fixed-window saved-paper tests. No scans, broker calls, production writes."""
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import sqlite3
from pathlib import Path

import pytest

from futures_lab.engine import STRATEGIES, SPEC
from futures_lab.sessions import bounds, ET
from futures_lab.worker import blank, KIND
from futures_lab.time_performance import (analyze,clock_bin,bin_labels,label,coverage,windows,daily,
    exit_dates,reconciliation,open_snapshots,available_dates,load_records,choose_days,scheduled_days,
    best_worst,chronological,QUOTE_KIND)
from market_session import rth_bounds

DAY="2026-12-21"
A,B=STRATEGIES[:2]
OPEN,CLOSE=bounds(date.fromisoformat(DAY))
NOW=CLOSE+timedelta(minutes=5)
UTC=timezone.utc


def snapshot(root="MES",day=DAY,version="futures-paper.1-globex.1"):
    s=blank(day);s.update(version=version,contract="/"+root+"H27",status="closed",
                         bar_source="Schwab",opened=bounds(date.fromisoformat(day))[0].isoformat(),
                         closed=bounds(date.fromisoformat(day))[1].isoformat())
    return s


def trade(root,at,*,name=A,side=1,points=2,signal_time=None,source="Schwab",day=DAY):
    signal=signal_time or at-timedelta(seconds=15)
    multiplier=SPEC[root]
    return dict(signal_id=sha256(f"{root}|{day}|{name}|{signal.isoformat()}".encode()).hexdigest(),
          contract="/"+root+"H27",qty=1,side=side,entry=6000.,fill=6000.,exit=6000+side*points,
          stop=5990.,target=6020.,time=signal.isoformat(),seen_at=(at-timedelta(seconds=1)).isoformat(),
          filled_at=at.isoformat(),exit_at=(at+timedelta(seconds=12)).isoformat(),fill_source=source,
          exit_reason="target" if points>0 else "stop",pnl=round(points*multiplier-2.5,2))


def bar_quote(root,at):
    return (dict(time=(at+timedelta(minutes=1)).isoformat(),open=6000,high=6001,low=5999,close=6000,volume=100),
            dict(source="Schwab",contract="/"+root+"H27",at=(at+timedelta(seconds=2)).isoformat(),
                 observed=(at+timedelta(seconds=3)).isoformat(),bid=6000.,ask=6000.25,bid_size=2,ask_size=2))


def observed_window(s,root,start,minutes=30):
    q=[]
    for i in range(minutes):
        b,x=bar_quote(root,start+timedelta(minutes=i));s["bars"].append(b);q.append((root,s["session"],x))
    return q


def result(s,root="MES",quotes=(),days=(DAY,)):
    return analyze((root,),days,[(root,s["session"],NOW.isoformat(),s)],quotes)


def row(a,window,width=30,root="MES",strategy=None):
    return next(r for r in windows(a,width,strategy=strategy) if r["root"]==root and r["window"]==window)


def test_fixed_boundaries_and_overnight_exit_date():
    s=snapshot()
    at=OPEN+timedelta(minutes=29,seconds=59)
    s["trades"][A]=[trade("MES",at),trade("MES",OPEN+timedelta(minutes=30),points=-2)]
    # Trade crosses midnight; attribute complete result to previous-evening
    # entry clock while the ending trade date and booked exit date remain distinct.
    midnight=OPEN+timedelta(hours=6)
    s["trades"][B]=[trade("MES",midnight-timedelta(seconds=1),name=B),trade("MES",midnight,name=B)]
    a=result(s)
    assert clock_bin(at,30)==18*60 and clock_bin(OPEN+timedelta(minutes=30),30)==18*60+30
    assert clock_bin(midnight-timedelta(seconds=1),60)==23*60 and clock_bin(midnight,60)==0
    assert row(a,"18:00–18:30")["net"]==750
    assert row(a,"18:30–19:00")["net"]==-1250
    assert row(a,"23:30–00:00")["net"]==750 and row(a,"00:00–00:30")["net"]==750
    assert {r["day"] for r in exit_dates(a)}=={"2026-12-20",DAY}
    assert sum(r["net"] for r in windows(a,60) if r["net"] is not None)==1000
    assert reconciliation(a)[0]["difference"]==0
    assert sum(t.net for t in a.trades)==s["trades"][A][0]["pnl"]*100-1250+1500


def test_dst_and_maintenance_holiday_early_close():
    spring=bounds(date(2026,3,9));fall=bounds(date(2026,11,2))
    assert spring[0].hour==22 and fall[0].hour==23
    assert clock_bin(spring[0],60)==clock_bin(fall[0],60)==18*60
    assert clock_bin(spring[0]+timedelta(hours=6),30)==0
    assert clock_bin(fall[0]+timedelta(hours=6),30)==0
    assert len(bin_labels(60))==23 and len(bin_labels(30))==46
    assert 17*60 not in bin_labels(60)
    assert bounds(date(2026,12,25)) is None
    early=bounds(date(2026,12,24))
    assert early[1].astimezone(ET).hour<17
    assert "2026-12-25" not in scheduled_days("2026-12-24","2026-12-28")
    assert choose_days([DAY],DAY,"Last 5 sessions")==["2026-12-15","2026-12-16","2026-12-17","2026-12-18",DAY]
    # Explicit timezone conversion (two UTC instants at the repeated 01:00 ET
    # clock in fall). Real CMES sessions do not run through Sunday transition.
    assert clock_bin(datetime(2026,11,1,5,30,tzinfo=UTC),30)==90
    assert clock_bin(datetime(2026,11,1,6,30,tzinfo=UTC),30)==90


def test_missing_partial_verified_zero_and_observed_partial():
    s=snapshot()
    q=observed_window(s,"MES",OPEN)
    q+=observed_window(s,"MES",OPEN+timedelta(minutes=30),minutes=5)
    s["trades"][A]=[trade("MES",OPEN+timedelta(hours=1))]
    a=result(s,quotes=q,days=("2026-12-18",DAY))
    verified=row(a.subset(days=(DAY,)),"18:00–18:30")
    assert verified["coverage"]=="Verified" and verified["closed"]==verified["net"]==0
    partial=row(a,"18:00–18:30")
    assert partial["coverage"]=="Partial" and partial["net"] is None and partial["closed"] is None
    r=row(a,"18:30–19:00")
    assert r["coverage"]=="Partial" and r["net"] is None and r["verified_minutes"]==5
    r=row(a,"19:00–19:30")
    assert r["coverage"]=="Partial" and r["net"]==750 and r["closed"]==1
    missing=row(a,"20:00–20:30")
    assert missing["coverage"]=="Unavailable" and missing["net"] is None
    assert daily(a)[0]["net"] is None


def test_legacy_cash_version_not_overnight_and_costs():
    s=snapshot(version="futures-paper.1")
    # First engine verified only cash bars and had no bar source tag.
    s.pop("opened");s.pop("closed");s.pop("bar_source")
    cash_open,_=rth_bounds(date.fromisoformat(DAY))
    t=trade("MES",cash_open+timedelta(minutes=30));t.pop("signal_id")
    s["trades"][A]=[t]
    s["bars"]=[bar_quote("MES",cash_open)[0]]
    a=result(s)
    assert len(a.trades)==1 and a.trades[0].fees==250 and a.trades[0].gross==1000
    assert a.trades[0].signal_id is None
    assert row(a,"18:00–18:30")["coverage"]=="Unavailable"
    assert row(a,"09:30–10:00")["coverage"]=="Partial"
    assert row(a,"10:00–10:30")["net"]==750


@pytest.mark.parametrize("change",[
    {"qty":2},{"fill_source":"Webull"},{"pnl":999},{"contract":"/ESZ26"},{"fill":6000.1},
    {"filled_at":None},{"exit_at":None},{"side":True},
])
def test_bad_fill_kept_out_of_windows_and_raw_reconciled(change):
    s=snapshot();t=trade("MES",OPEN+timedelta(minutes=40));t.update(change);s["trades"][A]=[t]
    a=result(s)
    assert not a.trades and a.sessions["MES",DAY].excluded==1
    rec=reconciliation(a)[0]
    assert rec["status"]=="Partial / review" and rec["difference"]==0
    assert row(a,"18:30–19:00")["net"] is None


def test_unrecognized_engine_and_nonpaper():
    s=snapshot(version="future.engine");s["trades"][A]=[trade("MES",OPEN+timedelta(minutes=40))]
    a=result(s);assert not a.trades and a.sessions["MES",DAY].excluded==1
    s["real_trading"]=True
    a=result(s);assert not a.trades and reconciliation(a)[0]["ledger"] is None


def test_exact_dedup_and_cross_strategy_signal_cluster():
    s=snapshot();at=OPEN+timedelta(minutes=31);t=trade("MES",at)
    s["trades"][A]=[t,deepcopy(t)]
    s["trades"][B]=[trade("MES",at,name=B)]
    a=result(s)
    r=row(a,"18:30–19:00")
    assert r["closed"]==2 and r["signals"]==1 and r["net"]==1500
    assert r["ex_best_signal"]==0 and r["dominated"]
    assert r["research_status"]=="Collecting evidence"
    rec=reconciliation(a)[0]
    assert rec["ledger"]==2250 and rec["audited"]==1500 and rec["duplicate_net"]==750
    assert rec["difference"]==0 and rec["duplicates"]==1
    # A different outcome for the same strategy/signal/fill is a conflict.
    s["trades"][A][1]["pnl"]=-1250
    a=result(s)
    assert len(a.trades)==1 and a.sessions["MES",DAY].excluded==2
    assert reconciliation(a)[0]["difference"]==0


def test_conflicting_session_snapshots_not_summed():
    s=snapshot();other=deepcopy(s);other["trades"][A]=[trade("MES",OPEN+timedelta(minutes=40))]
    a=analyze(("MES",),(DAY,),[("MES",DAY,NOW.isoformat(),s),("MES",DAY,NOW.isoformat(),other)],[])
    assert not a.trades and not a.sessions["MES",DAY].observed
    a=analyze(("MES",),(DAY,),[("MES",DAY,NOW.isoformat(),other),("MES",DAY,NOW.isoformat(),other)],[])
    assert len(a.trades)==1 and reconciliation(a)[0]["ledger"]==750


def test_wins_losses_breakevens_and_sensitivity():
    s=snapshot();at=OPEN+timedelta(hours=1,minutes=1)
    # MNQ ticks are $0.50, 5 ticks gross equals the $2.50 modeled round trip.
    s["contract"]="/MNQH27"
    s["trades"][A]=[trade("MNQ",at,points=2.5),trade("MNQ",at+timedelta(minutes=1),points=1.25),
                    trade("MNQ",at+timedelta(minutes=2),points=-1.25)]
    a=result(s,"MNQ")
    r=row(a,"19:00–19:30",root="MNQ")
    assert (r["wins"],r["breakevens"],r["losses"],r["net"])==(1,1,1,-250)
    assert r["profit_factor"]==.5 and r["win_rate"]==pytest.approx(100/3)
    assert r["ex_best_trade"]==-500 and r["ex_best_signal"]==-500
    assert r["ex_best_day"] is None and r["worst_session"]==DAY
    assert best_worst([x for x in windows(a,30) if x["root"]=="MNQ"])[0]["window"]=="19:00–19:30"
    assert chronological(a) is None


def test_open_separate_and_stale_mark():
    s=snapshot();at=OPEN+timedelta(hours=2);now=at+timedelta(seconds=10)
    t=trade("MES",at)
    p={k:v for k,v in t.items() if k not in ("exit","exit_at","exit_reason","pnl")}
    s["positions"][A]=p;s["status"]="Schwab · verified bars and quote"
    s["quote"]=dict(source="Schwab",contract="/MESH27",at=now.isoformat(),observed=now.isoformat(),
                    bid=6001.,ask=6001.25,bid_size=2,ask_size=2)
    a=result(s)
    assert not a.trades and row(a,"20:00–20:30")["net"] is None
    latest=open_snapshots(a,now)[0];assert latest["unrealized"]==250 and latest["count"]==1
    assert open_snapshots(a,now+timedelta(seconds=46))[0]["unrealized"] is None


def create_fixture(path):
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE qd25_observation(id TEXT PRIMARY KEY,symbol TEXT,kind TEXT,scope TEXT,origin TEXT,payload TEXT,outcome TEXT)")
        for root in ("MES","MNQ"):
            s=snapshot(root);s["trades"][A]=[trade(root,OPEN+timedelta(hours=1,minutes=1))]
            for i,(r,d,q) in enumerate(observed_window(s,root,OPEN)):
                db.execute("INSERT INTO qd25_observation VALUES(?,?,?,?,?,?,NULL)",(f"{root}-q-{i}",r,QUOTE_KIND,d,q["observed"],json.dumps(q)))
            db.execute("INSERT INTO qd25_observation VALUES(?,?,?,?,?,?,NULL)",
              (f"{KIND}:{root}:{DAY}",root,KIND,DAY,NOW.isoformat(),json.dumps(s)))
            db.execute("INSERT INTO qd25_observation VALUES(?,?,?,?,?,?,NULL)",
              ("replay-"+root,root,"replay",DAY,NOW.isoformat(),json.dumps({"pnl":999999})))
    return path


def test_readonly_sqlite_replay_excluded(tmp_path):
    path=create_fixture(tmp_path/"journal.sqlite")
    connect=lambda:sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)
    assert available_dates(connect,("MES","MNQ"))==[DAY]
    snapshots,quotes=load_records(connect,("MES","MNQ"),[DAY])
    assert len(snapshots)==2 and len(quotes)==60
    a=analyze(("MES","MNQ"),[DAY],snapshots,quotes)
    assert len(a.trades)==2 and sum(t.net for t in a.trades)==900
    assert row(a,"18:00–18:30",root="MNQ")["net"]==0
    with connect() as db:
        with pytest.raises(sqlite3.OperationalError):db.execute("DELETE FROM qd25_observation")


def test_actual_apps(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    path=create_fixture(tmp_path/"journal.sqlite")
    monkeypatch.setenv("MONITOR_JOURNAL_PATH",str(path))
    monkeypatch.setenv("MONITOR_JOURNAL_DSN","")
    monkeypatch.setenv("PAPER_HIDE_DEMO","1")
    # Freeze the dashboard eligibility decision; calendar boundaries are
    # independently tested in test_research_schedule.py. Both phases must work
    # regardless of the time GitHub runs these UI tests.
    import research_schedule
    monkeypatch.setattr(research_schedule,"research_allowed",lambda now: True)
    root=Path(__file__).resolve().parents[1]
    public=AppTest.from_file(str(root/"paper_dashboard.py"),default_timeout=60).run()
    for symbol in ("MES","MNQ"):
        public.segmented_control(key="paper_market").set_value(symbol).run()
        assert not public.exception and any(x.value=="Performance by Time" for x in public.subheader)
        assert not any(x.key==f"futures_tod_paper_{symbol}_root" for x in public.selectbox)
        public.toggle(key="qd_tod_"+symbol).set_value(True).run()
        public.selectbox(key=f"futures_tod_paper_{symbol}_root").set_value("Both").run()
        assert not public.exception and len(public.get("plotly_chart"))>=4
        assert any("overlap" in str(x.value).lower() for x in public.caption)
    desk=AppTest.from_file(str(root/"terminal.py"),default_timeout=60).run()
    desk.selectbox(key="desk_page").set_value("Labs").run()
    desk.radio(key="lab_choice").set_value("Learning").run()
    desk.selectbox(key="learning_view").set_value("Time-of-Day Learning").run()
    desk.segmented_control(key="desk_mode").set_value("Live").run()
    assert not desk.exception and any(x.value=="Time-of-Day Learning" for x in desk.subheader)
    assert any("Collecting evidence" in x.value for x in desk.info)
    desk.selectbox(key="futures_tod_learning_root").set_value("MES").run()
    assert not desk.exception
    monkeypatch.setattr(research_schedule,"research_allowed",lambda now: False)
    public.run()
    assert not public.exception
    assert not any(x.key=="futures_tod_paper_MNQ_root" for x in public.selectbox)
    assert any("not refreshed during trading" in x.value for x in public.caption)
    desk.run()
    assert not desk.exception
    assert not any(x.key=="futures_tod_learning_root" for x in desk.selectbox)
    assert any("not refreshed during trading" in x.value for x in desk.caption)

def test_chronological_split_uses_only_earlier_dates():
    dates=scheduled_days("2026-10-01","2026-11-05")
    records=[]
    for i,d in enumerate(dates):
        start,end=bounds(date.fromisoformat(d))
        s=snapshot(day=d)
        s["trades"][A]=[trade("MES",start+timedelta(minutes=35+j),points=2 if i<18 else -2,day=d) for j in range(3)]
        records.append(("MES",d,end.isoformat(),s))
    a=analyze(("MES",),dates,records,[])
    dev,hold=chronological(a)
    assert len(dev.days)==int(len(dates)*.7)
    assert max(dev.days)<min(hold.days)
    assert set(dev.days).isdisjoint(hold.days)
    assert len(dev.trades)+len(hold.trades)==len(a.trades)
    assert sum(t.net for t in dev.trades)>0 and sum(t.net for t in hold.trades)<0
    assert chronological(analyze(("MES",),dates,records[:5]+records[-2:],[])) is None

def test_different_signal_id_same_saved_time_and_fill_is_conflict():
    s=snapshot()
    t=trade("MES",OPEN+timedelta(minutes=31))
    duplicate=deepcopy(t);duplicate.pop("signal_id")
    s["trades"][A]=[t,duplicate]
    a=result(s)
    assert not a.trades and a.sessions["MES",DAY].excluded==2
    assert reconciliation(a)[0]["difference"]==0
