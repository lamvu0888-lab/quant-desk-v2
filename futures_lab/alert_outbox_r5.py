"""Disabled prospective capture; separate transactions, no network on save path."""
import os, logging, json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from . import alert_r5 as E

FLAG="QD_FUTURES_R5_EVENT_CAPTURE"
KIND="futures_r5_commit_v1"
FAULT="futures_r5_coverage_fault_v1"
PRIMARY="futures_lab_session_v1"
MAX_BATCHES=1000
# Process-local latch supplements durable fault and source-vs-checkpoint integrity.
blocked=set()
def clock():return datetime.now(timezone.utc)
def settings(now):
    if os.getenv(FLAG)!="1":return None
    run=os.getenv("QD_FUTURES_R5_RUN_ID","")
    start=E.timestamp(os.environ["QD_FUTURES_R5_START_UTC"])
    end=E.timestamp(os.environ["QD_FUTURES_R5_END_UTC"])
    commit=os.getenv("RENDER_GIT_COMMIT","")
    E.require(E.uuid_ok(run) and timedelta(0)<end-start<=timedelta(hours=24),"RUN_SCOPE")
    E.require(len(commit)==40 and all(c in "0123456789abcdef" for c in commit),"SOURCE_COMMIT")
    if not start<=E.timestamp(now)<end:return None
    return run,start,end,commit
def scope(run,day):return run+":"+day
def ident(root,sc,n):return KIND+":"+root+":"+sc+":"+str(n).zfill(6)
def report_fault(j,root,sc):
    blocked.add((root,sc))
    try:j.insert(FAULT+":"+root+":"+sc,root,FAULT,sc,clock(),{"reason":"CAPTURE_COVERAGE_UNKNOWN"})
    except Exception:pass
    logging.getLogger(__name__).warning("T5_R5_CAPTURE_COVERAGE_UNKNOWN")
def current(j,root,day):
    r=j.records(root,PRIMARY,scope=day,limit=1)
    return r[0]["payload"] if r else None
def latest(j,root,sc):
    rows=j.records(root,KIND,scope=sc,limit=1)
    return rows[0]["payload"] if rows else None
def batch(run,root,day,n,prev,after,high,events,at):
    b=dict(schema="QD_R5_COMMIT_V1",run_id=run,root=root,session=day,batch=n,
           previous_hash=prev,ledger_hash=after,high=high,events=events,observed_utc=E.iso(at))
    b["batch_hash"]=E.digest(b)
    return b
def insert(j,root,sc,b):
    if not j.insert(ident(root,sc,b["batch"]),root,KIND,sc,E.timestamp(b["observed_utc"]),b):
        raise ValueError("BATCH_CONFLICT")
def prepare(j,root,day,now,s,worker_file):
    """Before original commit: baseline current state and copy only new facts.
    Enabled path must be called under incumbent root guard; do not swallow primary errors.
    """
    cfg=settings(now)
    if not cfg:return None
    run,_,_,commit=cfg;sc=scope(run,day)
    if (root,sc) in blocked:return None
    try:
        E.require(root in E.A.ROOTS and s["session"]==day,"SCOPE")
        E.require(not j.records(root,FAULT,scope=sc,limit=1),"FAULT")
        before=current(j,root,day);h=E.ledger_hash(before);prev=latest(j,root,sc)
        if prev is None:
            # Baseline is informational only; no prior transition is ever emitted.
            prev=batch(run,root,day,0,None,h,0,[],clock())
            insert(j,root,sc,prev)
        E.require(prev["ledger_hash"]==h and prev["batch"]<MAX_BATCHES and prev["batch_hash"]==E.digest({k:v for k,v in prev.items() if k!="batch_hash"}),"LEDGER_GAP")
        facts=E.facts(root,before,s);after=E.ledger_hash(s)
        E.require(len(facts)<=E.MAX_EVENTS and prev["high"]+len(facts)<=100000,"BATCH_LIMIT")
        # Copy facts and source state before underlying save mutates quote count.
        return j,root,day,sc,run,commit,prev,after,json.loads(E.canonical(facts)),json.loads(E.canonical({k:s.get(k) for k in ("session","version","contract","bar_source")})),E.sha(Path(worker_file).read_bytes())
    except Exception:
        report_fault(j,root,sc);return None
def prepare_safe(j,root,day,now,s,worker_file):
    try:return prepare(j,root,day,now,s,worker_file)
    except Exception:
        logging.getLogger(__name__).warning("T5_R5_CAPTURE_CONFIGURATION_INVALID")
        return None
def committed(token):
    if token is None:return
    j,root,day,sc,run,commit,prev,after,facts,state,worker_sha=token
    try:
        at=clock()
        if after==prev["ledger_hash"] and not facts:return
        events=[E.event(root,state,f,run,prev["high"]+i,at,commit,worker_sha) for i,f in enumerate(facts,1)]
        b=batch(run,root,day,prev["batch"]+1,prev["batch_hash"],after,prev["high"]+len(events),events,at)
        E.require(len(E.canonical(b))<=E.MAX_BYTES,"BATCH_BYTES")
        insert(j,root,sc,b)
    except Exception:report_fault(j,root,sc)
