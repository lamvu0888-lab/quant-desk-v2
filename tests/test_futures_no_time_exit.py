"""Frozen offline paper-path regression: no elapsed-time liquidation for new fills."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import os
import uuid

from futures_lab import worker, parity
from futures_lab.engine import SPEC, STRATEGIES, pnl
from futures_lab.fast_execution import Coordinator, check_pending
from research_journal import Journal

DAY = "2026-12-30"
OPEN = datetime(2026, 12, 29, 23, tzinfo=timezone.utc)
CLOSE = OPEN + timedelta(hours=23)
SIGNAL = OPEN + timedelta(minutes=30)
NAME = STRATEGIES[0]
POLICY = "structural-session-only-v1"

def raw(root, at, bid=5999.75, ask=6000, contract=None):
    return {"/"+root: dict(assetMainType="FUTURE", symbol="/"+root, realtime=True,
        reference=dict(futureIsActive=True, futureActiveSymbol=contract or "/"+root+"H27",
                       futureMultiplier=SPEC[root]),
        quote=dict(bidPrice=bid, askPrice=ask, bidSize=1, askSize=1,
                   quoteTime=int(at.timestamp()*1000)))}

def book(root, at, bid=5999.75, ask=6000):
    return worker.quote(root, raw(root, at, bid, ask), at, "/"+root+"H27")

def filled(root, side=1, enhanced=False):
    code = "/"+root+"H27"
    b = parity.blank(DAY, code, SIGNAL) if enhanced else worker.blank(DAY)
    b.update(contract=code, status="Forward paper research" if enhanced else "Schwab · verified bars and quote")
    sig = dict(side=side, entry=6000, stop=6000-2*side, target=6000+4*side,
               score=70, reason="fixture", time=SIGNAL.isoformat(), seen_at=SIGNAL.isoformat())
    sig["signal_id"] = worker.record_decision(root,b,NAME,sig,SIGNAL,"pending","fixture")
    b["pending"][NAME] = sig
    at = SIGNAL+timedelta(seconds=1)
    worker.execute_pending(root,b,book(root,at),at,OPEN,CLOSE)
    assert NAME in b["positions"]
    return b, at

class NoElapsedTimeExit(unittest.TestCase):
    def test_new_long_short_baseline_parity_hold_then_original_target(self):
        for root in SPEC:
            for side in (1,-1):
                for enhanced in (False,True):
                    with self.subTest(root=root,side=side,enhanced=enhanced):
                        b,at=filled(root,side,enhanced)
                        p=deepcopy(b["positions"][NAME])
                        for minutes in (30,60,180):
                            now=at+timedelta(minutes=minutes)
                            worker.execute_exits(root,b,book(root,now),now,OPEN,CLOSE)
                            self.assertEqual(b["positions"][NAME],p)
                            self.assertEqual(b["trades"][NAME],[])
                        now=at+timedelta(minutes=181)
                        q=book(root,now,6004,6004.25) if side==1 else book(root,now,5995.75,5996)
                        worker.execute_exits(root,b,q,now,OPEN,CLOSE)
                        self.assertEqual(b["trades"][NAME][0]["exit_reason"],"target")
                        self.assertEqual(b["trades"][NAME][0]["pnl"],pnl(root,p,q["bid"] if side==1 else q["ask"]))
                        self.assertEqual(p["exit_policy"],POLICY)

    def test_stop_after_timeout_and_priority_at_cutoff(self):
        for root in SPEC:
            for side in (1,-1):
                for mins in (60, None):
                    with self.subTest(root=root,side=side,mins=mins):
                        b,at=filled(root,side)
                        now=at+timedelta(minutes=mins) if mins else CLOSE-timedelta(minutes=5)
                        q=book(root,now,5997.75,5998) if side==1 else book(root,now,6002,6002.25)
                        worker.execute_exits(root,b,q,now,OPEN,CLOSE)
                        self.assertEqual(b["trades"][NAME][0]["exit_reason"],"stop")

    def test_session_cutoff_stale_wrong_contract_and_no_after_hours_fill(self):
        for root in SPEC:
            b,at=filled(root)
            cutoff=CLOSE-timedelta(minutes=5)
            before=cutoff-timedelta(seconds=1)
            worker.execute_exits(root,b,book(root,before),before,OPEN,CLOSE)
            self.assertIn(NAME,b["positions"])
            stale=book(root,cutoff-timedelta(seconds=6))
            wrong=dict(book(root,cutoff),contract="/"+root+"M27")
            for q in (stale,wrong,None):
                worker.execute_exits(root,b,q,cutoff,OPEN,CLOSE)
                self.assertIn(NAME,b["positions"])
            worker.execute_exits(root,b,book(root,CLOSE),CLOSE,OPEN,CLOSE)
            self.assertIn(NAME,b["positions"])
            worker.execute_exits(root,b,book(root,cutoff),cutoff,OPEN,CLOSE)
            self.assertNotIn(NAME,b["positions"])
            self.assertEqual(b["trades"][NAME][0]["exit_reason"],"time")

    def test_legacy_and_unknown_policy_keep_original_timeout(self):
        for policy in (None,"unknown"):
            b,at=filled("MES")
            b["positions"][NAME].pop("exit_policy",None)
            if policy is not None: b["positions"][NAME]["exit_policy"]=policy
            now=at+timedelta(minutes=30)
            worker.execute_exits("MES",b,book("MES",now),now,OPEN,CLOSE)
            self.assertEqual(b["trades"][NAME][0]["exit_reason"],"time")

    def exercise_durable(self,j):
        for root in SPEC:
            with self.subTest(root=root):
                b,at=filled(root)
                b["parity"],_=filled(root,enhanced=True)
                coord=Coordinator(fast_exits=True)
                worker.save(j,root,DAY,at,b)
                coord.observe(root,DAY,b)
                now=at+timedelta(minutes=60)
                def check(q,clock):
                    return check_pending(j,coord,root,DAY,OPEN,CLOSE,q,clock,lambda:clock,lambda:None,lambda:False)
                self.assertFalse(check(raw(root,now),now))
                s=j.records(root,worker.KIND,scope=DAY,limit=1)[0]["payload"]
                self.assertIn(NAME,s["positions"])
                self.assertIn(NAME,s["parity"]["positions"])
                later=now+timedelta(seconds=1)
                self.assertTrue(check(raw(root,later,6004,6004.25),later))
                s=j.records(root,worker.KIND,scope=DAY,limit=1)[0]["payload"]
                for b in (s,s["parity"]):
                    t=b["trades"][NAME][0]
                    self.assertEqual(t["exit_execution_path"],"fast-250ms")
                    self.assertEqual(t["exit_reason"],"target")
                    self.assertFalse(b["positions"])

    def test_fast_path_durable_hold_and_exit_both_books(self):
        with TemporaryDirectory() as tmp:
            self.exercise_durable(Journal(path=Path(tmp)/"paper.sqlite",dsn=""))

    def test_disposable_postgres(self):
        dsn=os.getenv("QUANT_DESK_TEST_PG_DSN")
        if not dsn:
            self.skipTest("requires disposable PostgreSQL")
        import psycopg
        from psycopg.conninfo import conninfo_to_dict,make_conninfo
        from psycopg import sql
        config=conninfo_to_dict(dsn)
        if config.get("host") not in ("localhost","127.0.0.1","::1") or config.get("dbname")!="qd_test":
            self.skipTest("requires isolated local qd_test")
        database="qd_fut_exit_"+uuid.uuid4().hex
        with psycopg.connect(dsn,autocommit=True) as admin:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
            try:
                self.exercise_durable(Journal(dsn=make_conninfo(dsn,dbname=database)))
            finally:
                admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(database)))

    def test_mode_and_entry_controls_unchanged(self):
        b,at=filled("MES")
        b["real_trading"]=True
        with self.assertRaises(ValueError):
            worker.execute_exits("MES",b,book("MES",at),at,OPEN,CLOSE)
        b=worker.blank(DAY)
        original=dict(side=1,entry=6000,stop=5900,target=6004,score=70,
                      reason="fixture",time=SIGNAL.isoformat(),seen_at=SIGNAL.isoformat())
        b["pending"][NAME]=original
        worker.execute_pending("MES",b,book("MES",at),at,OPEN,CLOSE)
        self.assertFalse(b["positions"])
        self.assertEqual(b["rejections"]["risk/price gate"],1)
