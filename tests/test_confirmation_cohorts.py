from copy import deepcopy
from datetime import timedelta
import unittest
from test_entry_context_archive import fixture, get, NOW, BAR
from entry_context_archive import attach
from research.confirmation_cohorts import evaluate, report

def pair():
    p,s,m=fixture()
    s["refs"]["original"]="entry:SPX:one"
    p.update(setup="Compression expansion",entry=7395.,stop=7398.,tp1=7388.,entry_bar=BAR.isoformat())
    e=attach(s,get(p,s,m))
    t=dict(id="entry:SPX:one",symbol="SPX",session="2026-12-29",
           origin=(NOW+timedelta(seconds=5)).isoformat(),opened=(NOW+timedelta(seconds=6)).isoformat(),
           closed=(NOW+timedelta(minutes=10)).isoformat(),state="CLOSED",plan=p,fills=[dict(pnl=20.)])
    return dict(trade=t,event=e)

class Tests(unittest.TestCase):
    def test_labels_not_orders(self):
        x=pair();before=deepcopy(x);r=evaluate(**x)
        self.assertEqual(r["state"],"evaluated")
        self.assertEqual(r["variants"]["regime"],"retain")
        self.assertEqual(r["variants"]["location"],"retain")
        self.assertEqual(r["closed_net"],20.)
        self.assertEqual(r["sample"],"discovery")
        self.assertEqual(x,before)
    def test_wrong_candidate_or_late_snapshot(self):
        for change in ("wrong","late","wrong_bar","wrong_session"):
            x=pair()
            if change=="wrong":x["trade"]["id"]="entry:SPX:other"
            if change=="late":x["trade"]["origin"]=(NOW-timedelta(seconds=1)).isoformat()
            if change=="wrong_bar":x["trade"]["plan"]["entry_bar"]=(BAR-timedelta(minutes=1)).isoformat()
            if change=="wrong_session":x["trade"]["session"]="2026-12-30"
            self.assertEqual(evaluate(**x)["state"],"unverified")
    def test_no_fabricated_skips(self):
        x=pair();x["trade"]["state"]="SKIPPED"
        self.assertIsNone(evaluate(**x)["closed_net"])
    def test_missing_flow_and_no_duplicate(self):
        x=pair();x["event"]["entry_context_v1"]["flow"]={}
        self.assertEqual(evaluate(**x)["variants"]["flow"],"unverified")
        r=report([x,x])
        self.assertEqual(r["states"]["evaluated"],1)
        self.assertTrue(all(c["candidates"]==1 for c in r["cohorts"]))
