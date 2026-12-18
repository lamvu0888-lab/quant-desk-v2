"""Offline deterministic futures paper/replay tests, not a market performance claim."""
import unittest
from datetime import datetime,timedelta,timezone
from random import Random
from futures_lab.engine import *
from futures_lab.worker import blank,advance,quote
OPEN=datetime(2026,12,18,14,30,tzinfo=timezone.utc)
CLOSE=OPEN+timedelta(minutes=390)
def series(n=390,seed=71):
    rng=Random(seed);p=6000;bars=[]
    for i in range(n):
        c=p+rng.choice([-2,-1,-.5,0,.5,1,2]);v=rng.randrange(50,250)
        bars.append(dict(time=(OPEN+timedelta(minutes=i+1)).isoformat(),open=p,
           high=max(p,c)+rng.choice([.25,.5,1]),low=min(p,c)-rng.choice([.25,.5,1]),
           close=c,volume=v,delta=rng.randrange(-v,v+1)))
        p=c
    return bars
def signal(at):
    return dict(side=1,entry=6000,stop=5998,target=6004,score=70,reason="fixture",time=at.isoformat(),seen_at=at.isoformat())
def book(at,bid=5999.75,ask=6000):
    return dict(contract="/MESZ26",bid=bid,ask=ask,at=at.isoformat(),source="Schwab")
class Tests(unittest.TestCase):
    def test_specs(self):
        self.assertEqual(pnl("MES",dict(side=1,fill=6000),6002),7.5)
        self.assertEqual(pnl("MNQ",dict(side=-1,fill=6000),5998),1.5)
    def test_full_replay(self):
        for root in SPEC:
            r=replay(root,series(),OPEN,CLOSE)
            self.assertEqual(r["status"],"complete")
            self.assertEqual(set(r["metrics"]),set(STRATEGIES))
            self.assertEqual(r["open_unresolved"],0)
            self.assertGreater(sum(x["trades"] for x in r["metrics"].values()),0)
    def test_gap_and_duplicate(self):
        bars=series()
        self.assertIn("blocked",replay("MES",bars[:20]+bars[21:],OPEN,CLOSE)["status"])
        with self.assertRaises(ValueError): normalize_bars(bars+[dict(bars[0],volume=777)],OPEN,CLOSE,CLOSE)
    def test_price_risk(self):
        s=signal(OPEN)
        self.assertIsNone(entry("MES",s,6002))
        self.assertIsNone(entry("MES",dict(s,stop=5900),6000))
        self.assertIsNone(entry("MES",dict(s,score=59),6000))
        self.assertIsNotNone(entry("MES",s,6000))
    def test_paper_after_signal_only(self):
        s=blank("2026-12-18");name=STRATEGIES[0];at=OPEN+timedelta(minutes=23)
        s["pending"][name]=signal(at)
        advance("MES",s,[],book(at),at,OPEN,CLOSE)
        self.assertFalse(s["positions"])
        later=at+timedelta(seconds=1)
        advance("MES",s,[],book(later),later,OPEN,CLOSE)
        self.assertIn(name,s["positions"])
        self.assertFalse(s["pending"])
        advance("MES",s,[],book(later+timedelta(seconds=1),6004,6004.25),later+timedelta(seconds=1),OPEN,CLOSE)
        self.assertFalse(s["positions"])
        self.assertEqual(s["trades"][name][0]["pnl"],17.5)
    def test_expiry_block(self):
        s=blank("2026-12-18");name=STRATEGIES[0];s["pending"][name]=signal(OPEN)
        advance("MES",s,[],book(OPEN+timedelta(seconds=66)),OPEN+timedelta(seconds=66),OPEN,CLOSE)
        self.assertFalse(s["positions"]);self.assertFalse(s["pending"])
    def test_no_live_mode(self):
        s=blank("2026-12-18");s["real_trading"]=True
        with self.assertRaises(ValueError): advance("MES",s,[],None,OPEN,OPEN,CLOSE)
    def test_quote_validation(self):
        at=OPEN+timedelta(minutes=25)
        for root,px in [("MES",6000),("MNQ",22000)]:
            data={"/"+root:dict(symbol="/"+root,assetMainType="FUTURE",realtime=True,reference=dict(futureIsActive=True,futureActiveSymbol="/"+root+"Z26",futureMultiplier=SPEC[root]),quote=dict(bidPrice=px,askPrice=px+.25,bidSize=2,askSize=3,quoteTime=int(at.timestamp()*1000)))}
            self.assertIsNotNone(quote(root,data,at,root+"Z6"))
            self.assertIsNone(quote(root,data,at,root+"H27"))
            self.assertIsNone(quote(root,data,at+timedelta(seconds=6),root+"Z6"))
            data["/"+root]["realtime"]=False
            self.assertIsNone(quote(root,data,at,root+"Z6"))
    def test_no_cvd_inference(self):
        bars=[dict(b,delta=None) for b in series(100)]
        for i in range(22,len(bars)):
            self.assertNotIn(STRATEGIES[-1],evaluate(bars[:i]))
if __name__=="__main__": unittest.main(verbosity=2)
