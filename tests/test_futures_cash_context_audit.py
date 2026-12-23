"""Offline fixture tests: cash observations annotate research only."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from futures_lab import parity
from futures_lab.engine import STRATEGIES
from futures_lab.worker import execute_pending, execute_exits

AT = datetime(2026, 12, 22, 16, tzinfo=timezone.utc)
OPEN = AT.replace(hour=14, minute=30)
CLOSE = AT.replace(hour=21)
DAY = "2026-12-22"
NAME = STRATEGIES[0]

def row(side=1):
    return dict(side=side, bar=(AT-timedelta(seconds=15)).isoformat(),
                received=(AT-timedelta(seconds=10)).isoformat(), source="Schwab",
                gex=123, gamma_at=(AT-timedelta(seconds=20)).isoformat(),
                netflow=456, netflow_at=(AT-timedelta(seconds=20)).isoformat())

def context(cross=None):
    return dict(state="Observed", symbol="MES", regime="Trend", direction=1,
                velocity=1, high=6010, low=5990, bar=AT.isoformat(), profile=None,
                cross_market=cross or {}, cash_session=dict(open=OPEN.isoformat(), close=CLOSE.isoformat()))

def signal():
    return dict(side=1, entry=6000, stop=5998, target=6004, score=80,
                reason="fixture", time=AT.isoformat())

def book(at, bid, ask, contract="/MESH27"):
    return dict(at=at.isoformat(), observed=at.isoformat(), source="Schwab",
                contract=contract, bid=bid, ask=ask, bid_size=10, ask_size=10)

def scan(module, c, sig=None):
    p=module.blank(DAY,"/MESH27",AT)
    with patch.object(module,"context",return_value=deepcopy(c)), \
         patch.object(module,"research_signals",return_value=({NAME:sig or signal()},22,True)):
        module.advance("MES",p,[{"time":AT.isoformat()}],None,AT,OPEN,CLOSE,OPEN,{})
    return p

class CashAuditTests(unittest.TestCase):
    def audit(self,c, name=NAME, side=1):
        return parity.cash_context_audit("MES",name,side,c,AT)

    def test_fresh_alignment_and_metadata(self):
        a=self.audit(context({"SPX":row()}))
        self.assertEqual(a["cohort"],"aligned")
        self.assertEqual(a["symbols"]["SPX"]["gex"],123)
        self.assertEqual(a["symbols"]["SPX"]["netflow"],456)
        self.assertEqual(a["symbols"]["SPY"]["status"],"missing")

    def test_mixed_opposing_neutral_and_missing_distinct(self):
        for c, expected in [
            ({"SPX":row(1),"SPY":row(-1)},"mixed"),
            ({"SPY":row(-1)},"opposing"), ({"SPX":row(0)},"neutral"), ({},"unverified")]:
            self.assertEqual(self.audit(context(c))["cohort"],expected)

    def test_stale_or_future_cash_is_unverified(self):
        stale=dict(row(),bar=(AT-timedelta(seconds=91)).isoformat())
        future=dict(row(),received=(AT+timedelta(seconds=1)).isoformat())
        a=self.audit(context({"SPX":stale,"SPY":future}))
        self.assertEqual(a["cohort"],"unverified")
        self.assertEqual(a["symbols"]["SPX"]["status"],"stale")
        self.assertEqual(a["symbols"]["SPY"]["status"],"invalid chronology")

    def test_cash_closed_or_calendar_unknown(self):
        c=context({"SPX":row()})
        c["cash_session"]={"open":OPEN.isoformat(),"close":(AT-timedelta(seconds=1)).isoformat()}
        self.assertEqual(self.audit(c)["cohort"],"outside regular session")
        c.pop("cash_session")
        self.assertEqual(self.audit(c)["cohort"],"unverified")

    def test_future_or_stale_indicator_not_used(self):
        x=dict(row(),gamma_at=(AT-timedelta(seconds=91)).isoformat(),
               netflow_at=(AT-timedelta(seconds=2)).isoformat())
        v=self.audit(context({"SPX":x}))["symbols"]["SPX"]
        self.assertEqual(v["status"],"verified")
        self.assertNotIn("gex",v)
        self.assertNotIn("netflow",v)

    def test_early_netflow_unavailable(self):
        c=context({"SPX":row()})
        c["cash_session"]["open"]=(AT-timedelta(minutes=10)).isoformat()
        self.assertNotIn("netflow",self.audit(c)["symbols"]["SPX"])

    def test_duplicate_hypothesis_family(self):
        self.assertEqual(self.audit(context(),STRATEGIES[6])["hypothesis_family"],
                         self.audit(context(),STRATEGIES[9])["hypothesis_family"])
        self.assertNotEqual(self.audit(context(),STRATEGIES[6])["hypothesis_family"],
                            self.audit(context(),STRATEGIES[7])["hypothesis_family"])

    def test_research_fill_exit_carries_evidence_and_bad_quotes_stay_blocked(self):
        p=scan(parity,context({"SPX":row()}))
        audit=p["decisions"][-1]["cash_context_audit"]
        ident=p["pending"][NAME]["signal_id"]
        self.assertEqual(p["decisions"][-1]["signal_id"],ident)
        self.assertEqual(audit["cohort"],"aligned")
        self.assertNotIn("cash_context_audit",p["pending"][NAME])
        t=AT+timedelta(seconds=1)
        for b in (book(AT,5999.75,6000), book(t,5999.75,6000,"/MESM27")):
            execute_pending("MES",p,b,t,OPEN,CLOSE)
            self.assertNotIn(NAME,p["positions"])
            self.assertIn(NAME,p["pending"])
        execute_pending("MES",p,book(t,5999.75,6000),t,OPEN,CLOSE)
        self.assertEqual(p["positions"][NAME]["signal_id"],ident)
        t+=timedelta(seconds=1)
        execute_exits("MES",p,book(t,6005,6005.25),t,OPEN,CLOSE)
        self.assertEqual(p["trades"][NAME][0]["signal_id"],ident)
        saved=next(d["cash_context_audit"] for d in p["decisions"] if d["signal_id"]==ident and "cash_context_audit" in d)
        self.assertEqual(saved,audit)
        self.assertEqual(p["trades"][NAME][0]["pnl"],22.5)

    def test_provisional_research_decision_now_has_cash_evidence(self):
        p=parity.blank(DAY,"/MESH27",AT)
        c=dict(context({"SPX":row()}),high=6000,low=5998)
        t=AT+timedelta(seconds=1)
        with patch.object(parity,"context",return_value=c), \
             patch.object(parity,"research_signals",return_value=({},22,True)):
            parity.advance("MES",p,[{"time":AT.isoformat()}],book(t,6000.25,6000.5),t,OPEN,CLOSE,OPEN,{})
        self.assertIn(parity.EARLY,p["pending"])
        self.assertFalse(p["positions"])
        self.assertEqual(p["decisions"][-1]["cash_context_audit"]["cohort"],"aligned")

    def test_invalid_setup_still_rejected_with_evidence(self):
        p=scan(parity,context({"SPX":row()}),dict(signal(),stop=6001))
        self.assertFalse(p["pending"])
        self.assertEqual(p["decisions"][-1]["reason"],"invalid structural stop")
        self.assertEqual(p["decisions"][-1]["cash_context_audit"]["cohort"],"aligned")

if __name__ == "__main__":
    unittest.main()
