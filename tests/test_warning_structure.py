from datetime import timedelta

from market_session import rth_bounds
from warning_engine import evaluate
from warning_structure import path, describe, _advance, _setup

DAY="2026-12-16"
START=rth_bounds(DAY)[0]


def trend(minutes=80):
    out=[]
    for i in range(minutes):
        p=100+i*.04
        out.append(dict(open=p,high=p+.045,low=p-.005,close=p+.04,
                        time_utc=(START+timedelta(minutes=i)).isoformat(),symbol="SPY"))
    return out


def read(bars,n,mode="Live"):
    now=START+timedelta(minutes=n,seconds=8)
    signal=evaluate(bars,DAY,now)
    signal.update(session=DAY,mode=mode)
    return describe(signal,bars,{},now)


def test_stable_and_prefix_only():
    rows=trend()
    assert read(rows,12) is None
    x=read(rows,45)
    assert x["trend"]=="Bullish" and x["spans"].endswith("60m —")
    rows[45].update(open=55,close=50,high=56,low=49)
    assert read(rows,45)==x==read(rows[:45],45)
    assert read(rows,46)["trend"]==x["trend"]
    assert read(rows,49)["since"]==x["since"]
    assert read(rows[:23]+rows[24:],45) is None


def test_persistence_and_reversal():
    s=(0,0,0,0)
    out=[]
    for x in (1,1,-1,1,-1,-1,-1,0,0,0):
        s=_advance(s,x)
        out.append(s[0])
    assert out==[0,1,1,1,1,0,-1,-1,-1,0]


def test_early_watch_has_fixed_levels_and_expires_on_touch():
    rows=trend(60)
    rows[39]["high"]=101.67
    for b in rows[40:45]:
        b.update(open=101.57,high=101.62,low=101.53,close=101.60)
    x=read(rows,45)
    assert "101.67" in x["watch"] and "101.53" in x["watch"]
    assert "10:20 ET" in x["watch"]
    assert not read(rows,45,"Historical")["watch"]
    assert not read(rows,45,"Preview")["watch"]
    assert not read(rows,46)["watch"]
    rows[45].update(open=101.57,high=101.62,low=101.52,close=101.56)
    assert not read(rows,46)["watch"]


def test_bearish_symmetry_and_freshness():
    rows=trend(70)
    for b in rows:
        b.update(open=200-b["open"],high=200-b["low"],low=200-b["high"],close=200-b["close"])
    assert read(rows,65)["trend"]=="Bearish"
    now=START+timedelta(minutes=65)
    signal=evaluate(rows,DAY,now)
    signal.update(session=DAY,mode="Live")
    assert not describe(signal,rows,{},now+timedelta(minutes=1))
    assert not describe(signal,rows,{},now-timedelta(seconds=1))
    assert not describe(signal,rows+[rows[0]],{},now)
