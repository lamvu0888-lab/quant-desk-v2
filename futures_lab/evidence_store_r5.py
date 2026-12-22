"""Prospective paper evidence only; dedicated SQLite, never the paper Journal.

The paper thread submits detached snapshots to a bounded nonblocking queue.
The evidence writer is the sole owner of a pre-provisioned run, refuses restart,
and seals only after both roots have continuous pre/in/post-window observations.
Loss of any observation fails closed. No historical reconstruction or order path.
"""
from __future__ import annotations
import copy
import json
import logging
import os
import queue
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from . import alert_r5 as E

FLAG = "QD_FUTURES_R5_EVIDENCE_CAPTURE"
ROOTS = ("MES", "MNQ")
MAX_GAP_S = 45
PRE_LEAD_S = 90
MAX_WINDOW_S = 2 * 3600
MAX_RECORDS = 1500  # per root, including pre/post-window
MAX_EVENTS = 10000
MAX_EVENT_BYTES = 32 * 1024 * 1024
MAX_QUEUE = 32
MAX_PROJECTION_ENTRIES = 10000
MARKER = "QD_R5_DEDICATED_EVIDENCE_V1"
log = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc)


def stamp():
    return (now(), time.monotonic_ns())


def run_scope(run, session, start, end, commit):
    start, end = E.timestamp(start), E.timestamp(end)
    E.require(E.uuid_ok(run) and date.fromisoformat(session).isoformat() == session and
              0 < (end-start).total_seconds() <= MAX_WINDOW_S and
              isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{40}", commit), "SCOPE")
    return dict(run_id=run, session=session, start_utc=E.iso(start), end_utc=E.iso(end), source_commit=commit)


def path_check(path, sc):
    p = Path(path)
    E.require(p.is_absolute() and p.name == "r5-evidence-"+sc["run_id"]+".sqlite" and
              p.parent.is_dir() and p.parent.resolve() == p.parent and not p.is_symlink(), "DEDICATED_PATH")
    return p


def _db(p, mode):
    d = sqlite3.connect(p.as_uri()+"?mode="+mode, uri=True, timeout=.025, check_same_thread=False)
    if mode == "ro":
        d.execute("PRAGMA query_only=ON")
    else:
        d.execute("PRAGMA synchronous=FULL")
    return d


def _meta(d, name):
    row = d.execute("SELECT value FROM evidence_meta WHERE name=?", (name,)).fetchone()
    E.require(row is not None, "STORE_IDENTITY")
    return json.loads(row[0])


def _put(d, name, value):
    d.execute("UPDATE evidence_meta SET value=? WHERE name=?", (E.canonical(value).decode(), name))


def _identity(d, sc):
    E.require(_meta(d, "identity") == [MARKER, sc], "STORE_IDENTITY")


def provision(path, sc):
    """Explicit offline/operator step. Creates only a new exact-named file."""
    sc = run_scope(sc["run_id"], sc["session"], sc["start_utc"], sc["end_utc"], sc["source_commit"])
    p = path_check(path, sc)
    with p.open("xb"):
        pass
    with closing(_db(p, "rw")) as d:
        d.execute("PRAGMA journal_mode=WAL")
        with d:
            d.execute("CREATE TABLE evidence_meta(name TEXT PRIMARY KEY, value TEXT NOT NULL)")
            d.executemany("INSERT INTO evidence_meta VALUES(?,?)", [(k,E.canonical(v).decode()) for k,v in
                        (("identity",[MARKER,sc]),("status","PREPARED"),("owner",None),("fault",None))])
            d.execute("""CREATE TABLE checkpoints(root TEXT PRIMARY KEY, n INTEGER NOT NULL,
              hash TEXT NOT NULL, last_hi TEXT NOT NULL, high INTEGER NOT NULL, chain TEXT NOT NULL,
              in_window_hi TEXT, closed INTEGER NOT NULL, total_bytes INTEGER NOT NULL)""")
            d.execute("""CREATE TABLE records(root TEXT, n INTEGER, lo TEXT, hi TEXT,
              phase TEXT, before_hash TEXT, after_hash TEXT, first_seq INTEGER, high INTEGER,
              events_hash TEXT, previous_hash TEXT, record_hash TEXT, PRIMARY KEY(root,n))""")
            d.execute("""CREATE TABLE events(root TEXT, seq INTEGER, event_id TEXT UNIQUE,
              payload TEXT NOT NULL, lo TEXT NOT NULL, hi TEXT NOT NULL, PRIMARY KEY(root,seq))""")
    return p


def phase_for(sc,root,day,low,high):
    a,b=map(E.timestamp,(sc["start_utc"],sc["end_utc"]))
    lo,lmono=low;hi,hmono=high
    lo,hi=E.timestamp(lo),E.timestamp(hi)
    E.require(root in ROOTS and day==sc["session"] and type(lmono) is int and type(hmono) is int and
              lo<=hi and hmono>=lmono and abs((hi-lo).total_seconds()-(hmono-lmono)/1e9)<=.050,"CLOCK_OR_SCOPE")
    if hi<a:return "PRE"
    if lo>=b:return "POST"
    if lo>=a and hi<b:return "IN"
    raise ValueError("WINDOW_BOUNDARY_AMBIGUOUS")


def events_for(sc,worker_sha,root,before,after,state,seq,at,phase):
    if phase!="IN":return []
    facts=E.facts(root,before,after)
    E.require(len(facts)<=E.MAX_EVENTS and seq+len(facts)<=MAX_EVENTS,"EVENT_LIMIT")
    return [E.event(root,state,f,sc["run_id"],seq+i,at,sc["source_commit"],worker_sha) for i,f in enumerate(facts,1)]

class Writer:
    def __init__(self, path, sc, worker_sha):
        self.sc = sc
        self.path = path_check(path, sc)
        self.worker_sha = worker_sha
        self.owner = str(uuid.uuid4())
        self.last_mono = {}
        # Verify identity read-only *before* opening any existing file for writes.
        with closing(_db(self.path, "ro")) as d:
            _identity(d, sc)
        self.db = _db(self.path, "rw")
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                _identity(self.db, sc)
                status = _meta(self.db, "status")
                if status != "PREPARED":
                    # A restarted producer cannot prove no primary transition was lost.
                    if status == "ACTIVE":
                        _put(self.db, "status", "FAULT")
                        _put(self.db, "fault", "PRODUCER_RESTART")
                    # A sealed immutable run is never reopened or modified.
                else:
                    _put(self.db, "status", "ACTIVE")
                    _put(self.db, "owner", self.owner)
            E.require(status == "PREPARED", "PRODUCER_NOT_FRESH")
        except Exception:
            self.db.close()
            raise

    def fault(self, code="COVERAGE_UNKNOWN"):
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if _meta(self.db, "status") == "ACTIVE" and _meta(self.db, "owner") == self.owner:
                    _put(self.db, "status", "FAULT")
                    _put(self.db, "fault", code)
        except Exception:
            # An unreachable store cannot be marked, but also cannot obtain a terminal seal.
            pass

    def record(self, root, day, before, after, state, low, high, *, poison=None):
        """Local writer: committed snapshots stay in memory, only sanitized new events persist."""
        phase=phase_for(self.sc,root,day,low,high)
        row=self.db.execute("SELECT high FROM checkpoints WHERE root=?",(root,)).fetchone()
        seq=row[0] if row else 0
        events=events_for(self.sc,self.worker_sha,root,before,after,state,seq,high[0],phase)
        return self.record_events(root,day,E.ledger_hash(before),E.ledger_hash(after),events,low,high,poison=poison)

    def record_events(self,root,day,before_hash,after_hash,events,low,high,*,poison=None,defer_seal=False):
        """Receive only committed new event payloads and ledger hashes, never the primary journal."""
        phase=phase_for(self.sc,root,day,low,high)
        a,b=map(E.timestamp,(self.sc["start_utc"],self.sc["end_utc"]))
        lo,lmono=low;hi,hmono=high
        lo,hi=E.timestamp(lo),E.timestamp(hi)
        E.require(all(type(v) is str and re.fullmatch(r"[0-9a-f]{64}",v) for v in (before_hash,after_hash)) and type(events) is list and len(events)<=E.MAX_EVENTS,"RECORD")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            E.require(_meta(self.db,"status")=="ACTIVE" and _meta(self.db,"owner")==self.owner,"STORE_OWNER")
            row = self.db.execute("SELECT n,hash,last_hi,high,chain,in_window_hi,closed,total_bytes FROM checkpoints WHERE root=?",(root,)).fetchone()
            if row is None:
                E.require(phase=="PRE" and 0 <= (a-hi).total_seconds()<=PRE_LEAD_S,"NO_PRE_WINDOW_BASELINE")
                n,prev_hash,last_hi,seq,chain,in_hi,closed,total = 0,before_hash,None,0,None,None,0,0
            else:
                n,prev_hash,last_hi,seq,chain,in_hi,closed,total = row
            if closed:
                E.require(phase=="POST","CLOSED_STREAM")
                return False
            E.require(before_hash==prev_hash and n<MAX_RECORDS,"COMMITTED_LEDGER_GAP")
            if last_hi is not None:
                gap=(hi-E.timestamp(last_hi)).total_seconds()
                E.require(0<=gap<=MAX_GAP_S and lo>=E.timestamp(last_hi),"HEARTBEAT_GAP")
                last_mono=self.last_mono.get(root)
                E.require(last_mono is not None and lmono>=last_mono and abs((lo-E.timestamp(last_hi)).total_seconds()-(lmono-last_mono)/1e9)<=.050,"CLOCK_STEP")
            if phase=="IN":
                E.require(seq+len(events)<=MAX_EVENTS,"EVENT_LIMIT")
                for i,e in enumerate(events,1):
                    E.validate(e)
                    E.require((e["root"],e["run_id"],e["session"],e["source_commit"],e["worker_sha256"],e["sequence"],e["committed_utc"])==
                              (root,self.sc["run_id"],day,self.sc["source_commit"],self.worker_sha,seq+i,E.iso(hi)),"EVENT_IDENTITY")
                in_hi=E.iso(hi)
            else:E.require(not events,"OUTSIDE_WINDOW_EVENT")
            if phase=="POST":
                E.require(in_hi is not None,"NO_IN_WINDOW_COVERAGE")
                closed=1
            first=seq+1
            seq+=len(events)
            for event in events:
                raw=E.canonical(event)
                total+=len(raw)
                E.require(total<=MAX_EVENT_BYTES,"STORAGE_LIMIT")
                self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)",(root,event["sequence"],event["event_id"],raw.decode(),E.iso(lo),E.iso(hi)))
            record=[root,n+1,E.iso(lo),E.iso(hi),phase,before_hash,after_hash,first,seq,E.digest([e["payload_sha256"] for e in events]),chain]
            chain=E.digest(record)
            self.db.execute("INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(*record,chain))
            self.db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(root) DO UPDATE SET n=excluded.n, hash=excluded.hash,last_hi=excluded.last_hi,high=excluded.high,chain=excluded.chain,in_window_hi=excluded.in_window_hi,closed=excluded.closed,total_bytes=excluded.total_bytes",
                            (root,n+1,after_hash,E.iso(hi),seq,chain,in_hi,closed,total))
            ready=self.db.execute("SELECT COUNT(*) FROM checkpoints WHERE closed=1").fetchone()[0]==2
            if ready:
                E.require(poison is None or not poison.is_set(),"POISONED")
                # Validate durable sequence and chain before recording the immutable terminal marker.
                _verify_terminal(self.db,self.sc)
                if not defer_seal:_put(self.db,"status","SEALED")
            self.last_mono[root]=hmono
            return ready

    def seal(self):
        """Explicit terminal producer acknowledgement for the remote evidence service."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            E.require(_meta(self.db,"status")=="ACTIVE" and _meta(self.db,"owner")==self.owner,"STORE_OWNER")
            _verify_terminal(self.db,self.sc)
            _put(self.db,"status","SEALED")

    def close(self):
        self.db.close()


def _verify_terminal(d,sc):
    """Validate stored facts and coverage, not the primary journal."""
    for root in ROOTS:
        cp=d.execute("SELECT n,hash,high,chain,in_window_hi,closed FROM checkpoints WHERE root=?",(root,)).fetchone()
        E.require(cp and cp[5]==1,"UNSEALED")
        rows=d.execute("SELECT root,n,lo,hi,phase,before_hash,after_hash,first_seq,high,events_hash,previous_hash,record_hash FROM records WHERE root=? ORDER BY n",(root,)).fetchall()
        E.require(len(rows)==cp[0]<=MAX_RECORDS and rows[0][4]=="PRE" and rows[-1][4]=="POST","COVERAGE")
        prev=None; seq=0; last=None; ledger=None
        a,b=map(E.timestamp,(sc["start_utc"],sc["end_utc"]))
        phases=[]
        for i,r in enumerate(rows,1):
            _,n,lo,hi,phase,before,after,first,high,eh,prior,chain=r
            l,h=map(E.timestamp,(lo,hi))
            E.require(n==i and prior==prev and E.digest(list(r[:-1]))==chain and first==seq+1 and high>=seq and l<=h and
                      (ledger is None or before==ledger and l>=last and 0<=(h-last).total_seconds()<=MAX_GAP_S),"COVERAGE_CHAIN")
            E.require((phase=="PRE" and h<a or phase=="IN" and a<=l<=h<=b or phase=="POST" and l>=b),"PHASE")
            phases.append(phase)
            es=d.execute("SELECT seq,event_id,payload,lo,hi FROM events WHERE root=? AND seq BETWEEN ? AND ? ORDER BY seq",(root,first,high)).fetchall()
            E.require([e[0] for e in es]==list(range(first,high+1)) and (phase=="IN" or not es),"SEQUENCE")
            digests=[]
            for idx,eid,raw,el,ehigh in es:
                e=E.validate(json.loads(raw))
                E.require((e["root"],e["run_id"],e["session"],e["source_commit"],e["sequence"],e["event_id"],e["committed_utc"],el,ehigh)==
                          (root,sc["run_id"],sc["session"],sc["source_commit"],idx,eid,hi,lo,hi),"EVENT_IDENTITY")
                digests.append(e["payload_sha256"])
            E.require(E.digest(digests)==eh,"EVENT_CHAIN")
            prev,seq,last,ledger=chain,high,h,after
        E.require("IN" in phases and phases==sorted(phases,key=["PRE","IN","POST"].index)
                  and 0<=(a-E.timestamp(rows[0][3])).total_seconds()<=PRE_LEAD_S
                  and (ledger,seq,prev)==(cp[1],cp[2],cp[3])
                  and d.execute("SELECT COUNT(*) FROM events WHERE root=?",(root,)).fetchone()[0]==seq,"TERMINAL_CHAIN")


class Capture:
    """Producer API. No database calls or blocking queue puts on the paper thread."""
    def __init__(self,path,sc,worker_file,*,queue_limit=MAX_QUEUE,writer_factory=Writer):
        self.path,self.sc,self.worker_file=path,sc,worker_file
        self.q=queue.Queue(maxsize=queue_limit)
        self.poison=threading.Event()
        self.done=threading.Event()
        self.sealed=threading.Event()
        self.factory=writer_factory
        self.thread=threading.Thread(target=self._run,name="r5-paper-evidence",daemon=True)
        self.thread.start()

    def fail(self):
        if not self.poison.is_set():
            self.poison.set()
            try:log.warning("T5_R5_DEDICATED_EVIDENCE_INCOMPLETE")
            except Exception:pass

    @staticmethod
    def _snapshot(s):
        p=E.projection(s)
        if p is not None:
            E.require(len(p["decisions"])+sum(map(len,p["trades"].values()))+len(p["pending"])+len(p["positions"])<=MAX_PROJECTION_ENTRIES,"PROJECTION_LIMIT")
        return copy.deepcopy(p)

    def snapshot(self,before):
        if self.poison.is_set() or self.done.is_set():return None
        try:
            return self,self._snapshot(before)
        except Exception:
            self.fail()
            return None

    def submit(self,root,day,before,after,low,high):
        if self.poison.is_set() or self.done.is_set():return
        try:
            if E.timestamp(high[0]) < E.timestamp(self.sc["start_utc"])-timedelta(seconds=PRE_LEAD_S):return
            # Copy only ledger projection / render fields. No primary DB handle crosses this boundary.
            p=self._snapshot(after)
            state={k:after.get(k) for k in ("session","version","contract","bar_source")}
            self.q.put_nowait((root,day,before,p,state,low,high))
        except Exception:
            self.fail()

    def _run(self):
        w=None
        try:
            w=self.factory(self.path,self.sc,E.sha(Path(self.worker_file).read_bytes()))
            while not self.poison.is_set():
                try:item=self.q.get(timeout=.10)
                except queue.Empty:
                    idle = getattr(w, "idle", None)
                    if idle is not None and not self.poison.is_set() and self.q.empty():
                        idle()
                    continue
                try:
                    if w.record(*item,poison=self.poison):
                        self.sealed.set()
                        return
                finally:self.q.task_done()
        except Exception:
            self.fail()
        finally:
            if w is not None:
                if not self.sealed.is_set():w.fault()
                w.close()
            self.done.set()


_manager=None
_manager_lock=threading.Lock()
_config_failed=False


def active(worker_file):
    global _manager,_config_failed
    if os.getenv(FLAG)!="1":
        if _manager is not None and not _manager.done.is_set():_manager.fail()
        return None
    if _config_failed:
        if _manager is not None:_manager.fail()
        return None
    # The normal steady state does not acquire the initializer lock.
    try:
        sc=run_scope(os.environ["QD_FUTURES_R5_RUN_ID"],os.environ["QD_FUTURES_R5_SESSION"],
                     os.environ["QD_FUTURES_R5_START_UTC"],os.environ["QD_FUTURES_R5_END_UTC"],
                     os.environ["RENDER_GIT_COMMIT"])
        path=os.getenv("QD_FUTURES_R5_EVIDENCE_DB","")
        origin=os.getenv("QD_FUTURES_R5_EVIDENCE_ORIGIN","")
        E.require(bool(path)!=bool(origin),"EXACTLY_ONE_EVIDENCE_DESTINATION")
        config_id=E.digest([path,origin,os.getenv("QD_FUTURES_R5_EVIDENCE_HOST",""),os.getenv("QD_FUTURES_R5_EVIDENCE_WRITE_TOKEN","")])
        if origin:
            from .evidence_producer_r5 import RemoteWriter
            # Token is not read or printed until this explicitly enabled producer is configured.
            factory=RemoteWriter.factory(origin,os.environ["QD_FUTURES_R5_EVIDENCE_HOST"],os.environ["QD_FUTURES_R5_EVIDENCE_WRITE_TOKEN"])
            path=origin
        else:factory=Writer
        if _manager is None:
            # No waiting for another paper root.
            if not _manager_lock.acquire(blocking=False):
                # A concurrent first snapshot is not covered. Poison initialization.
                _config_failed=True
                return None
            try:
                if _manager is None:
                    _manager=Capture(path,sc,worker_file,writer_factory=factory)
                    _manager.config_id=config_id
            finally:_manager_lock.release()
        if _config_failed or (_manager.path,_manager.sc,getattr(_manager,"config_id",None))!=(path,sc,config_id):
            _manager.fail()
            return None
        return _manager
    except Exception:
        _config_failed=True
        if _manager is not None:_manager.fail()
        try:log.warning("T5_R5_DEDICATED_EVIDENCE_CONFIGURATION_INVALID")
        except Exception:pass
        return None


def snapshot(before,worker_file):
    manager=active(worker_file)
    return manager.snapshot(before) if manager is not None else None


def record_save(save,j,root,day,t,s,*,verified_receipt,ticket,worker_file):
    """Preserve primary save result/exception. Capture only after commit return."""
    if ticket is None:
        manager=active(worker_file)
        if manager is not None and not manager.done.is_set():manager.fail()
        return save(j,root,day,t,s,verified_receipt=verified_receipt)
    manager,before=ticket
    samples=[]
    def probe(db):
        # Only the incumbent Journal's explicit transactions qualify. Never
        # let instrumentation failure roll back a paper write.
        try:
            if isinstance(db, sqlite3.Connection):
                if not db.in_transaction:return
            else:
                if db.autocommit or db.info.transaction_status.name!="INTRANS":return
            samples.append(stamp())
        except Exception:
            return
    try:
        result=save(j,root,day,t,s,verified_receipt=verified_receipt,commit_probe=probe)
    except BaseException:
        manager.fail()
        raise
    try:
        high=stamp()
        low,=samples  # fail closed on missing or ambiguous observation
        manager.submit(root,day,before,s,low,high)
    except Exception:manager.fail()
    return result


def read_page(path,sc,root,run,day,after,limit,key,*,sealed=False):
    """Bounded read-only signed R5 page from dedicated store only."""
    p=path_check(path,sc)
    E.require(root in ROOTS and (run,day)==(sc["run_id"],sc["session"]) and
              type(after) is int and 0<=after<=MAX_EVENTS and type(limit) is int and 1<=limit<=E.MAX_EVENTS,"PAGE_SCOPE")
    with closing(_db(p,"ro")) as d:
        d.execute("BEGIN")
        _identity(d,sc)
        status=_meta(d,"status")
        E.require(status in ("ACTIVE","SEALED") and (not sealed or status=="SEALED"),"EVIDENCE_INCOMPLETE")
        if sealed:_verify_terminal(d,sc)
        cp=d.execute("SELECT high,in_window_hi,last_hi FROM checkpoints WHERE root=?",(root,)).fetchone()
        E.require(cp is not None and (cp[1] is not None or not sealed and cp[0]==0),"NO_IN_WINDOW_COVERAGE")
        high,observed=cp[0],cp[1] or cp[2]
        E.require(after<=high,"CURSOR")
        rows=d.execute("SELECT seq,event_id,payload FROM events WHERE root=? AND seq>? ORDER BY seq LIMIT ?",(root,after,limit)).fetchall()
        E.require([x[0] for x in rows]==list(range(after+1,min(high,after+limit)+1)),"SEQUENCE")
        events=[]
        for seq,eid,payload in rows:
            e=E.validate(json.loads(payload))
            E.require((e["root"],e["run_id"],e["session"],e["sequence"],e["event_id"],e["source_commit"])==(root,run,day,seq,eid,sc["source_commit"]),"PAGE_IDENTITY")
            events.append(E.sign(e,key))
        body=dict(schema="QD_R5_PAGE_V1",root=root,run_id=run,session=day,after=after,watermark=high,checkpoint_utc=observed,events=events)
        E.require(len(E.canonical(body))<=E.MAX_BYTES,"PAGE_BYTES")
        return {"page":body,"signature":key.sign(E.canonical(body)).hex()}


def terminal_bounds(path,sc):
    """Only a sealed and revalidated store can export commit interval evidence."""
    p=path_check(path,sc)
    with closing(_db(p,"ro")) as d:
        d.execute("BEGIN")
        _identity(d,sc);E.require(_meta(d,"status")=="SEALED","EVIDENCE_INCOMPLETE")
        _verify_terminal(d,sc)
        return {"schema":"QD_R5_COMMIT_BOUNDS_V1","scope":sc,"roots":{root:[
            dict(sequence=seq,event_id=eid,lower_utc=lo,upper_utc=hi)
            for seq,eid,lo,hi in d.execute("SELECT seq,event_id,lo,hi FROM events WHERE root=? ORDER BY seq",(root,))] for root in ROOTS}}
