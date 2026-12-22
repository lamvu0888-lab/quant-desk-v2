"""Paper-only fast pending checks. Same elected writer and exact REST book gates.

The 250ms timer does not make 4 API requests/sec. A separate single-flight
quote fetch is capped at one batched request/sec while there are pending
signals or open positions; the slow strategy path remains a fallback.
All journal mutations are serialized per symbol.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event, Lock, Thread
import time

from .engine import SPEC, time_of
from .sessions import window
from .worker import KIND, cycle, execute_pending, execute_exits, quote, save
from . import evidence_store_r5 as evidence, worker as paper_worker

CHECK_SECONDS = .250
QUOTE_SECONDS = 1.0
SCAN_SECONDS = 15.0


class Coordinator:
    def __init__(self, fast_exits=False, parity=False):
        self.fast_exits,self.parity=fast_exits,parity
        if parity:
            from .parity_flow import Sampler
            self.sampler=Sampler()
        else:self.sampler=None
        self.locks = {root: Lock() for root in SPEC}
        self.lock = Lock()
        self.pending = {}

    def guard(self,root):
        return self.locks[root]

    def observe(self,root,day,s):
        # Called only after a successful durable snapshot write under guard.
        # A registry is a scheduling hint, never the source of truth for a fill.
        with self.lock:
            if s.get("mode")!="PAPER_ONLY" or s.get("real_trading") is not False:
                self.pending.pop(root,None)
                return
            books=[s]
            if s.get("parity") and s["parity"].get("research_only") is True:
                books.append(s["parity"])
            deadlines=[time_of(sig["seen_at"])+timedelta(seconds=65) for b in books for sig in b.get("pending",{}).values()]
            has_open=self.fast_exits and any(b.get("positions") for b in books)
            if deadlines or has_open:
                self.pending[root]=(day,min(deadlines,default=None),has_open)
            else:
                self.pending.pop(root,None)

    def targets(self,day):
        with self.lock:
            return {root:(deadline,has_open) for root,(scope,deadline,has_open) in self.pending.items() if scope==day}


def check_pending(j,coord,root,day,opened,closed,raw,received,clock,assert_lock,stopping):
    """Handle durable paper entries and optional fast exits; never brokers."""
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
        books=[s]
        p=s.get("parity")
        if p and p.get("research_only") is True and p.get("session")==day and p.get("mode")=="PAPER_ONLY" and p.get("real_trading") is False:
            books.append(p)
        if not any(b.get("pending") or (coord.fast_exits and b.get("positions")) for b in books):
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
        book=quote(root,raw,received,s["contract"]) if s.get("contract") and raw and received and received<=at else None
        def shape(b):return (set(b["pending"]),set(b["positions"]),b.get("status"),b.get("coverage_partial"))
        before=[shape(b) for b in books]
        evidence_ticket=evidence.snapshot(s,paper_worker.__file__)
        for b in books:
            # Exits must not depend on a working candle feed; same verified book
            # and same price rules as the original scan path.
            if b is s:
                if coord.fast_exits:
                    execute_exits(root,b,book,at,opened,closed,path="fast-250ms")
                execute_pending(root,b,book if ready else None,at,opened,closed,path="fast-250ms")
            else:
                try:
                    if coord.fast_exits:
                        execute_exits(root,b,book,at,opened,closed,path="fast-250ms")
                    execute_pending(root,b,book if ready and coord.parity and b.get("status")=="Forward paper research" else None,
                                    at,opened,closed,path="fast-250ms")
                except Exception as exc:
                    from .worker import cancel_pending
                    cancel_pending(root,b,at,"research error")
                    b["status"]="Partial · "+type(exc).__name__
                    b["coverage_partial"]=True
        if [shape(b) for b in books]==before:
            return False
        if book and opened<=time_of(book["at"])<=received<=at and at-time_of(book["at"])<=timedelta(seconds=5):
            s["quote"]=book
        if stopping():return False
        assert_lock()
        save(j,root,day,at,s,verified_receipt=bool(book),evidence_ticket=evidence_ticket)
        coord.observe(root,day,s)
        return True
    finally:
        coord.guard(root).release()


class FastPaperExecution:
    """Own independent timers inside the existing elected paper process."""
    def __init__(self,j,webull,schwab,clock,assert_lock,stopping,*,fast_exits=False,parity=False,advisor=None):
        self.j,self.webull,self.schwab=j,webull,schwab
        self.clock,self.assert_lock,self.stopping=clock,assert_lock,stopping
        self.stop=Event()
        self.coord=Coordinator(fast_exits=fast_exits,parity=parity)
        self.advisor=advisor if parity else None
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
        if self.advisor is not None:
            from .parity_ai import loop
            thread=Thread(name="futures-research-advisor",target=loop,
                          args=(self.j,self.advisor,self.clock,self.assert_lock,self.stop))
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
            received=self.clock()
            if self.coord.sampler is not None:
                try:self.coord.sampler.ingest(raw,received)
                except Exception:pass
            return raw,received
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
                        if targets and task is None and start>=next_quote and self.schwab and (any(v[1] for v in targets.values()) or now<closed-timedelta(minutes=5)):
                            next_quote=start+QUOTE_SECONDS
                            task=pool.submit(self.fetch)
                        for root,(deadline,has_open) in targets.items():
                            # Evaluate on each tick; only reread the durable row
                            # for a different quote or a due expiry. No DB spam
                            # while idle or reusing the same quote.
                            due=deadline is not None and (now>deadline or now>=closed-timedelta(minutes=5))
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
