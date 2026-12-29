import os
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch

from orb_observer import MIN, futures, observe
from orb_shadow import SYMBOLS, evaluate, replay, simulate


def sample(n, side=1):
    return [[i,100,101,99,100,100,0] for i in range(n-1)] + [
        [n-1,100,103,97,100+2*side,151,side]]


class TestOrbShadow(unittest.TestCase):
    def test_boundary(self):
        for symbol in SYMBOLS:
            for side in (-1,1):
                for w in (5,15,30):
                    key = f"orb{w}"
                    self.assertNotIn(key, evaluate(symbol, sample(w, side))[0])
                    self.assertEqual(evaluate(symbol, sample(w+1, side))[0][key], side)
        for n in (16,21,22,75,76):
            signals, _ = evaluate("MES", sample(n))
            self.assertEqual("legacy22" in signals, 22 <= n <= 75)
            self.assertEqual("orb15" in signals, n <= 75)

    def test_filters(self):
        for side in (1,-1):
            events, _ = evaluate("QQQ", sample(16,side), -1)
            for k in ("gex","cvd","volume","vwap"):
                self.assertEqual(events[k], side)
        bars = sample(16)
        bars[-1][5:] = [None,None]
        signals, coverage = evaluate("SPX", bars)
        self.assertFalse(any(coverage.values()))
        self.assertTrue(coverage.keys().isdisjoint(signals))
        self.assertIn("orb15", signals)
        self.assertNotIn("gex", evaluate("MES",sample(16),1)[0])

    def test_reversals(self):
        for side in (1,-1):
            bars = sample(16, side)
            bars.append([16,100+side*2,104,96,100,1,0])
            self.assertEqual(evaluate("SPX",bars)[0]["failed"],-side)
            bars[-1][4] += side*3
            self.assertEqual(evaluate("SPY",bars)[0]["retest"],side)
            bars[-1][3 if side==1 else 2] = 100+side*2
            self.assertNotIn("retest",evaluate("SPY",bars)[0])

    def test_gap(self):
        bars = sample(16)
        del bars[4]
        self.assertEqual(evaluate("MES",bars), ({},{}))
        with self.assertRaises(ValueError):
            replay(dict(symbol="MES",scope="2026-12-29",bars=bars),{})

    def test_conservative_fill(self):
        bars = sample(16)+[[16,103,150,90,100,1,0]]
        t = simulate("MES",bars,16,1)
        self.assertEqual(t["entry"],103.25)
        self.assertEqual(t["reason"],"stop")
        self.assertLess(t["R"],-1)

    def test_observation(self):
        start = datetime(2026,12,29,14,30,tzinfo=timezone.utc)
        end = start+16*MIN
        rows = {start+i*MIN:dict(open=o,high=h,low=l,close=c,volume=v,delta=d)
                for i,o,h,l,c,v,d in sample(16)}
        j = Mock()
        day = "2026-12-29"
        observe(j,"SPY",day,start,end,rows,allowed=lambda: False)
        state = dict(contract="/MESH27",bars=[dict(time=(t+MIN).isoformat(),**r) for t,r in rows.items()])
        with patch.dict(os.environ,QD_ORB_SHADOW="0"):
            futures(j,"MES",day,start,end,state)
        j.insert.assert_not_called()
        with patch.dict(os.environ,QD_ORB_SHADOW="1"), patch("orb_observer.gamma_at",return_value=-1):
            futures(j,"MES",day,start,end,state)
            futures(j,"MES",day,start,end,state)
        first, second = j.insert.call_args_list
        self.assertEqual(first,second)
        self.assertEqual(first.args[2],"orb_shadow_v1")
        self.assertEqual(first.args[-1]["signals"]["gex"],1)
        self.assertFalse(first.args[-1]["real_trading"])

    def test_gex_age(self):
        from orb_shadow import report
        bars = sample(16)+[[i,102,103,101,102,1,0] for i in range(16,105)]
        day = "2026-12-29"
        data = {day:dict(rows=[dict(symbol="MES",scope=day,bars=bars)],
                         gamma=[dict(symbol="SPX",m=16,gex=-1,age=120)])}
        for age in (90,180):
            summary, ledger, _ = report(data, age)
            self.assertEqual(any(t["variant"]=="gex" for t in ledger),age==180)

    def test_cash(self):
        from types import SimpleNamespace
        from orb_observer import cash
        start = datetime(2026,12,29,14,30,tzinfo=timezone.utc)
        now = start+16*MIN
        ctx = SimpleNamespace(ticker="SPY", session="2026-12-29", now=now, paused=False)
        rows = {start+i*MIN:dict(open=o,high=h,low=l,close=c,volume=v)
                for i,o,h,l,c,v,d in sample(16)}
        read = dict(bars_usable=True, bars=SimpleNamespace(snapshot=SimpleNamespace(received_at=now)), candles=[])
        j = Mock()
        with patch.dict(os.environ,QD_ORB_SHADOW="1"), patch.dict("sys.modules",{
                "market_session":SimpleNamespace(rth_bounds=lambda d:(start,None)),
                "kli_levels":SimpleNamespace(_minutes=lambda *a:rows),
                "v3_provenance":SimpleNamespace(simulated_context=lambda *a:False)}), patch("orb_observer.gamma_at",return_value=None):
            cash(j,ctx,read,lambda:True)
            self.assertEqual(j.insert.call_args.args[-1]["signals"]["orb15"],1)
            ctx.paused=True
            cash(j,ctx,read,lambda:True)
            j.insert.assert_called_once()
