"""Frozen, paper-only movement evaluation: release gates and data provenance."""
from datetime import datetime, timedelta, timezone

from streamlit.testing.v1 import AppTest

from market_session import calendar, rth_bounds
from research_journal import Journal
from v3_forward_shadow import freeze, forward_result, independent_windows, track
from v3_movement import VERSION, active_mode

CFG = dict(version=VERSION,mode="Balanced")
S = "SPX"
FIRST = "2026-10-01"


def prepare_days(length):
    return [str(x.date()) for x in calendar().sessions_in_range(FIRST,calendar().session_offset(FIRST,length-1))]


def fixtures(days):
    values = []
    for day in days:
        opened = rth_bounds(day)[0]
        for i in range(22):
            start = opened+timedelta(minutes=i*10)
            label, score, side = ((1, 64, 1), (-1, 68, -1), (0, 51, 1))[i%3]
            values.append(dict(
                symbol=S,session=day,source="Schwab",scope="0 DTE",**CFG,
                at=start.isoformat(),end=(start+timedelta(minutes=5)).isoformat(),
                horizon=5,label=label,outcome={1:"up",-1:"down",0:"neither"}[label],
                ignition=score,side=side,state="UP PRESSURE"))
    return values


def test_independence_and_point_in_time_selection():
    day = FIRST
    base, next_window = fixtures([day])[:2]
    at=datetime.fromisoformat(base["at"])
    overlap = dict(base, at=(at+timedelta(minutes=3)).isoformat(),
                   end=(at+timedelta(minutes=8)).isoformat(), source="Tradytics",scope="7 DTE")
    same_time = dict(base,source="Webull",scope="7 DTE")
    ambiguous = dict(base,outcome="ambiguous",label=0)
    rows = [overlap,next_window,ambiguous,same_time,dict(next_window,source="Preview"),
            dict(next_window,mode="Aggressive"),dict(next_window,session=prepare_days(2)[-1])]
    # The earliest Schwab observation uses the window even if its eventual label is ambiguous.
    assert independent_windows(rows,S,CFG) == [next_window]
    assert len(independent_windows([same_time,base,overlap,next_window],S,CFG)) == 2


def test_forward_trial_is_frozen_and_uses_only_next_ten_exchange_sessions(tmp_path):
    days=prepare_days(35)
    dev, test=days[:20],days[20:30]
    j=Journal(tmp_path/"local-shadow-test",dsn="")
    def clock(day):return rth_bounds(day)[1]+timedelta(minutes=31)
    result=track(j,S,fixtures(dev),dev[-1],clock(dev[-1]),VERSION,"Balanced")
    assert result["candidate"]<result["baseline"]==65
    assert result["test_start"]==test[0] and result["test_end"]==test[-1]
    assert result["session_coverage"]==0 and not result["final"] and not result["promotion"]
    # Unseen rows in the fixture are not counted earlier than the data cut-off.
    whole=fixtures(days)
    seen=track(j,S,whole,test[0],clock(test[0]),VERSION,"Balanced")
    assert seen["session_coverage"]==1 and "candidate_f1" not in seen
    final=track(j,S,whole,test[-1],clock(test[-1]),VERSION,"Balanced")
    assert final["status"]=="Better in this fixed shadow test"
    assert final["session_coverage"]==10 and final["matched_windows"]==220
    assert final["paired_interval95"][0]>0 and final["promotion"] is False
    # Later changes to rows cannot rewrite the final day or silently promote.
    assert track(j,S,[],test[-1],clock(test[-1]),VERSION,"Balanced")==final
    assert len(j.records(S,"v3_shadow_result"))==1 and len(j.records(S,"v3_shadow_trial"))==1


def test_a_missing_test_session_cannot_be_replaced_by_a_later_session():
    days=prepare_days(31)
    through=days[19]
    now=rth_bounds(through)[1]+timedelta(minutes=30)
    trial,_=freeze(fixtures(days[:20]),through,now,CFG)
    result=forward_result(fixtures(days[:29]+days[30:]),trial,days[30])
    assert result["status"]=="Insufficient forward coverage"
    assert result["session_coverage"]==9 and result["final"] is True and not result["promotion"]
    assert "candidate_f1" not in result


def test_paper_worker_local_default_does_not_enable_generic_or_paid_learning(monkeypatch,tmp_path):
    import v3_daily as runner
    from test_v3 import DAY, CLOSE, fake_records
    monkeypatch.delenv("QD_V3_FORWARD_SHADOW",raising=False)
    monkeypatch.setenv("QD_V3_ML","false")
    monkeypatch.setenv("QD_V3_OPENAI","false")
    day=str(DAY)
    j=Journal(tmp_path/"worker-review",dsn="")
    j.insert("local-permissions","DESK","watch_permissions","watchlist",CLOSE,{
       "history":["SPY","SPX"],"ml":["SPY"],"ai":[]})
    for raw in fake_records():
        j.insert(raw["id"],"SPY","v3_scan",day,datetime.fromisoformat(raw["origin"]),raw["payload"])
    runner.paper_daily(j,CLOSE+timedelta(minutes=29))
    assert not j.records("DESK","v3_forward_shadow")
    monkeypatch.setenv("QD_V3_FORWARD_SHADOW","false")
    runner.paper_daily(j,CLOSE+timedelta(minutes=30))
    assert not j.records("DESK","v3_forward_shadow")
    monkeypatch.delenv("QD_V3_FORWARD_SHADOW")
    runner.paper_daily(j,CLOSE+timedelta(minutes=31))
    runner.paper_daily(j,CLOSE+timedelta(minutes=32))
    records=j.records("DESK","v3_forward_shadow")
    assert len(records)==1 and set(records[0]["payload"])=={"SPY"}
    assert records[0]["payload"]["SPY"]["status"]=="Collecting development evidence"
    assert not j.records("DESK","v3_training") and not j.records("DESK","v3_feedback")
    assert not j.records("SPY","candidate")

    app = AppTest.from_string(f"""
from datetime import datetime, timezone
from types import SimpleNamespace
from research_journal import Journal
from v3_views import learning
learning(SimpleNamespace(preview=False, journal=Journal({str(j.path)!r}, dsn=''), ticker='SPY', now=datetime.now(timezone.utc)))
""").run()
    assert not app.exception and any("Collecting development evidence" in v.value for v in app.markdown)
    assert any("Nothing is applied to entries" in v.value for v in app.caption)
