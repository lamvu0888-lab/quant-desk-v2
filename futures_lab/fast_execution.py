"""Paper-only fast pending checks. Same elected writer and exact REST book gates.

The 250ms timer does not make 4 API requests/sec. A separate single-flight
quote fetch is capped at one batched request/sec while there are pending
signals; the slow strategy path remains a fallback. Open exit cadence stays
unchanged. All journal mutations are serialized per symbol.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event, Lock, Thread
import time

from .engine import SPEC, time_of
from .sessions import window
from .worker import KIND, cycle, execute_pending, quote, save

CHECK_SECONDS = .250
QUOTE_SECONDS = 1.0
SCAN_SECONDS = 15.0


class Coordinator:
    def __init__(self):
        self.locks = {root: Lock() for root in SPEC}
        self.lock = Lock()
        self.pending = {}

    def guard(self,root):
        return self.locks[root]

    def observe(self,root,day,s):
        # Called only after a successful durable snapshot write under guard.
        # A registry is a scheduling hint, never the source of truth for a fill.
        with self.lock:
            if s.get("pending") and s.get("mode")=="PAPER_ONLY" and s.get("real_trading") is False:
                deadline=min(time_of(sig["seen_at"])+timedelta(seconds=65) for sig in s["pending"].values())
                self.pending[root]=(day,deadline)
            else:
                self.pending.pop(root,None)

    def targets(self,day):
        with self.lock:
            return {root:deadline for root,(scope,deadline) in self.pending.items() if scope==day}


def check_pending(j,coord,root,day,opened,closed,raw,received,clock,assert_lock,stopping):
    """Handle only durable pending signals. No strategy scans, exits or brokers."""
    if stopping() or not coord.guard(root).acquire(blocking=False):
        return None
    try:
        at=clock()
        if not opened<=at<closed:
            return False
        assert_lock()
        rows=j.records(root,KIND,scope=day,limit=1)
        if not rows:
            return False
        s=rows[0]["payload"]
        if s.get("mode")!="PAPER_ONLY" or s.get("real_trading") is not False or s.get("session")!=day:
            raise ValueError("paper-only/session invariant")
        if not s.get("pending"):
            coord.observe(root,day,s)
            return False
        at=clock()
        if stopping() or not opened<=at<closed:
            return False
        # No fast fill before the last completed-bar scan has verified the
        # contract/feed. A stale bar is not an authorization to enter.
        ready=(s.get("status","").startswith(("Webull · verified bars","Schwab · verified bars")) and
               s.get("contract") and s.get("bars") and
               timedelta(0)<=at-time_of(s["bars"][-1]["time"])<=timedelta(seconds=85))
        book=quote(root,raw,received,s["contract"]) if ready and raw and received and received<=at else None
        before=set(s["pending"])
        execute_pending(root,s,book,at,opened,closed,path="fast-250ms")
        if set(s["pending"])==before:
            return False
        if book and opened<=time_of(book["at"])<=received<=at and at-time_of(book["at"])<=timedelta(seconds=5):
            s["quote"]=book
        if stopping():return False
        assert_lock()
        save(j,root,day,at,s,verified_receipt=bool(book))
        coord.observe(root,day,s)
        return True
    finally:
        coord.guard(root).release()


class FastPaperExecution:
    """Own independent timers inside the existing elected paper process."""
    def __init__(self,j,webull,schwab,clock,assert_lock,stopping):
        self.j,self.webull,self.schwab=j,webull,schwab
        self.clock,self.assert_lock,self.stopping=clock,assert_lock,stopping
        self.stop=Event()
        self.coord=Coordinator()
        self.threads=[]

    def stopped(self):
        return self.stop.is_set() or self.stopping.is_set()

    def is_set(self):
        return self.stopped()

    def start(self):
        for name,target in (("futures-paper-scan",self.scan_loop),("futures-paper-execution",self.execution_loop)):
            thread=Thread(name=name,target=target)
            self.threads.append(thread)
            thread.start()

    def close(self):
        self.stop.set()
        for t in self.threads:t.join()

    def scan_loop(self):
        while not self.stopped():
            start=time.monotonic()
            try:
                cycle(self.j,self.webull,self.schwab,self.clock(),self.assert_lock,
                      self,coordinator=self.coord)
            except Exception as exc:
                print("Futures paper scan failed ("+type(exc).__name__+").",flush=True)
            self.stop.wait(max(0.,SCAN_SECONDS-(time.monotonic()-start)))

    def fetch(self):
        if self.stopped() or not self.schwab:
            return None,None
        try:
            raw=self.schwab.client._get("/quotes",{"symbols":"/MES,/MNQ","fields":"quote,reference"})
            return raw,self.clock()
        except Exception:
            # Existing Schwab client enforces rate-limit cooldown/auth checks.
            return None,None

    def execution_loop(self):
        task=None
        next_quote=0.
        book,received=None,None
        generation=0
        attempted={}
        # Network wait is outside the execution timer and journal locks.
        # A slow request never causes overlapping requests or catch-up bursts.
        with ThreadPoolExecutor(max_workers=1,thread_name_prefix="futures-paper-quotes") as pool:
            while not self.stopped():
                start=time.monotonic()
                try:
                    now=self.clock()
                    current=window(now)
                    if task and task.done():
                        book,received=task.result()
                        generation+=1
                        task=None
                    if current and now<current[2]:
                        day,opened,closed=current
                        day=str(day)
                        targets=self.coord.targets(day)
                        if targets and task is None and start>=next_quote and self.schwab and now<closed-timedelta(minutes=5):
                            next_quote=start+QUOTE_SECONDS
                            task=pool.submit(self.fetch)
                        for root,deadline in targets.items():
                            # Evaluate on each tick; only reread the durable row
                            # for a different quote or a due expiry. No DB spam
                            # while idle or reusing the same quote.
                            due=now>deadline or now>=closed-timedelta(minutes=5)
                            marker=(day,generation)
                            if not due and (not book or not received or attempted.get(root)==marker):
                                continue
                            # If a scan owns the short commit lock, retry on the
                            # next tick rather than block the other symbol.
                            if self.coord.guard(root).locked():
                                continue
                            changed=check_pending(self.j,self.coord,root,day,opened,closed,book,received,
                                                  self.clock,self.assert_lock,self.stopped)
                            if changed is not None:
                                attempted[root]=marker
                    else:
                        book,received=None,None
                        attempted.clear()
                except Exception as exc:
                    print("Futures paper execution check failed ("+type(exc).__name__+").",flush=True)
                self.stop.wait(max(0.,CHECK_SECONDS-(time.monotonic()-start)))
