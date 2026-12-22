"""Read-only signed page and shared canonical Discord / observer transport adapters.
No server is started, no external host is contacted by importing this module.
"""
import json, sqlite3, hmac, hashlib
from contextlib import closing, contextmanager
from pathlib import Path
from datetime import datetime, timezone
from . import alert_r5 as E, alert_outbox_r5 as O

def fetch_rows(db,sql,root,run,day):
    sc=O.scope(run,day)
    query="SELECT id, payload FROM qd25_observation WHERE symbol=? AND scope=? AND kind=? ORDER BY id LIMIT ?"
    f=db.execute(sql(query),(root,sc,O.FAULT,1)).fetchone()
    E.require(f is None,"COVERAGE_FAULT")
    # Read a bounded page of batch payload sizes before fetching bytes. No unbounded replay.
    sizes=db.execute(sql("SELECT id, LENGTH(payload) FROM qd25_observation WHERE symbol=? AND scope=? AND kind=? ORDER BY id LIMIT ?"),(root,sc,O.KIND,O.MAX_BATCHES+2)).fetchall()
    E.require(1<=len(sizes)<=O.MAX_BATCHES+1 and sum(x[1] for x in sizes)<=E.MAX_BYTES//4,"ARCHIVE_LIMIT")
    rows=db.execute(sql(query),(root,sc,O.KIND,O.MAX_BATCHES+2)).fetchall()
    E.require([x[0] for x in rows]==[x[0] for x in sizes],"SNAPSHOT_CHANGED")
    raw=db.execute(sql("SELECT LENGTH(payload) FROM qd25_observation WHERE id=?"),(f"{O.PRIMARY}:{root}:{day}",)).fetchone()
    E.require(raw is None or raw[0]<=E.MAX_BYTES//4,"PRIMARY_LIMIT")
    p=db.execute(sql("SELECT payload FROM qd25_observation WHERE id=?"),(f"{O.PRIMARY}:{root}:{day}",)).fetchone()
    latest=json.loads(p[0]) if p else None
    batches=[];high=0;prev=None;events=[]
    for i,(row_id,raw) in enumerate(rows):
        b=json.loads(raw)
        E.require(row_id==O.ident(root,sc,i) and (b["run_id"],b["root"],b["session"],b["batch"],b["previous_hash"])==(run,root,day,i,prev),"BATCH_CHAIN")
        E.require(b["batch_hash"]==E.digest({k:v for k,v in b.items() if k!="batch_hash"}),"BATCH_HASH")
        for e in b["events"]:
            high+=1;E.validate(e)
            E.require((e["root"],e["run_id"],e["session"],e["sequence"])==(root,run,day,high),"SEQUENCE")
            events.append(e)
        E.require(b["high"]==high and (i!=0 or high==0),"HIGH_WATERMARK")
        prev=b["batch_hash"];batches.append(b)
    E.require(batches[-1]["ledger_hash"]==E.ledger_hash(latest),"COMMITTED_LEDGER_GAP")
    E.require(len({e["event_id"] for e in events})==len(events),"DUPLICATE_EVENT")
    return events,high,batches[-1]["observed_utc"]

def page(db,sql,root,run,day,after,limit,key):
    E.require(root in E.A.ROOTS and E.uuid_ok(run) and type(after) is int and after>=0 and type(limit) is int and 1<=limit<=E.MAX_EVENTS,"PAGE_SCOPE")
    events,high,observed=fetch_rows(db,sql,root,run,day)
    E.require(after<=high,"CURSOR")
    body=dict(schema="QD_R5_PAGE_V1",root=root,run_id=run,session=day,after=after,watermark=high,
              checkpoint_utc=observed,events=[E.sign(e,key) for e in events[after:after+limit]])
    E.require(len(E.canonical(body))<=E.MAX_BYTES,"PAGE_BYTES")
    return {"page":body,"signature":key.sign(E.canonical(body)).hex()}

def sqlite_page(path,*args):
    # Windows-safe close on every path; no creation or mutation.
    p=Path(path).resolve(strict=True)
    with closing(sqlite3.connect(p.as_uri()+"?mode=ro",uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        return page(db,lambda s:s,*args)

def postgres_page(reader,*args):
    # reader is supplied by approved scoped deployment adapter; no DSN accepted here.
    with reader() as db:
        with db.transaction():
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            db.execute("SET LOCAL statement_timeout = '4500ms'")
            E.require(db.execute("SHOW transaction_read_only").fetchone()==("on",),"READ_ONLY")
            return page(db,lambda s:s.replace("?","%s"),*args)

def verify_page(signed,key,root,run,day):
    E.require(type(signed) is dict and set(signed)=={"page","signature"},"PAGE_SCHEMA")
    p=signed["page"]
    E.require(len(E.canonical(p))<=E.MAX_BYTES,"PAGE_BYTES")
    try:key.verify(bytes.fromhex(signed["signature"]),E.canonical(p))
    except Exception:raise ValueError("PAGE_SIGNATURE") from None
    E.require(set(p)=={"schema","root","run_id","session","after","watermark","checkpoint_utc","events"} and
              (p["schema"],p["root"],p["run_id"],p["session"])==("QD_R5_PAGE_V1",root,run,day),"PAGE_SCOPE")
    E.require(type(p["after"]) is int and type(p["watermark"]) is int and 0<=p["after"]<=p["watermark"] and len(p["events"])<=E.MAX_EVENTS,"WATERMARK")
    es=[E.verify(x,key) for x in p["events"]]
    E.require(all((x["root"],x["run_id"],x["session"],x["sequence"])==(root,run,day,p["after"]+i) for i,x in enumerate(es,1)) and p["after"]+len(es)<=p["watermark"],"PAGE_SEQUENCE")
    return p,es

class Observer:
    """Durable per-stream cursor; displays exact online text only once.
    A crash after durable record but before display is reported as unconfirmed display.
    """
    def __init__(self,path):
        self.path=Path(path)
        with self.db() as d:
            d.execute("CREATE TABLE IF NOT EXISTS events(stream TEXT, seq INTEGER, event_id TEXT UNIQUE, digest TEXT, content TEXT, eligible INTEGER, stale INTEGER, displayed INTEGER DEFAULT 0, PRIMARY KEY(stream,seq))")
    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path,timeout=5)) as d:
            with d:yield d
    def accept(self,signed,key,root,run,day,now,display):
        p,es=verify_page(signed,key,root,run,day);stream=root+":"+day+":"+run
        show=[]
        with self.db() as d:
            d.execute("BEGIN IMMEDIATE")
            cursor=d.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE stream=?",(stream,)).fetchone()[0]
            E.require(p["after"]<=cursor and p["watermark"]>=cursor,"GAP_OR_STALE_WATERMARK")
            for e in es:
                seq=e["sequence"];old=d.execute("SELECT event_id,digest FROM events WHERE stream=? AND seq=?",(stream,seq)).fetchone()
                if old:
                    E.require(old==(e["event_id"],e["payload_sha256"]),"EVENT_CONFLICT")
                    continue
                E.require(seq==cursor+1,"GAP")
                stale=e["event_type"]=="PENDING" and E.timestamp(now)>=E.timestamp(e["valid_until_utc"])
                d.execute("INSERT INTO events(stream,seq,event_id,digest,content,eligible,stale) VALUES(?,?,?,?,?,?,?)",
                  (stream,seq,e["event_id"],e["payload_sha256"],e["canonical_alert_text"],int(e["alert_eligible"]),int(stale)))
                cursor=seq
                if e["alert_eligible"]:show.append((e,stale))
        for e,stale in show:
            display(e["canonical_alert_text"],stale) # stale status is separate, bytes unchanged
            with self.db() as d:d.execute("UPDATE events SET displayed=1 WHERE event_id=?",(e["event_id"],))
        with self.db() as d:
            unknown=d.execute("SELECT COUNT(*) FROM events WHERE stream=? AND eligible=1 AND displayed=0",(stream,)).fetchone()[0]
        return {"cursor":cursor,"watermark":p["watermark"],"complete":cursor==p["watermark"] and unknown==0,"display_unknown":unknown}

class DiscordDispatcher:
    """Transport callback sends exactly the source text; claims prevent blind retries.
    Caller supplies approved existing Discord sender after deployment approval, mock now.
    """
    def __init__(self,path):
        self.path=Path(path)
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("CREATE TABLE IF NOT EXISTS receipts(event_id TEXT PRIMARY KEY,digest TEXT,state TEXT,content_sha TEXT,message_id TEXT)")
    def dispatch(self,envelope,key,send):
        e=E.verify(envelope,key)
        if not e["alert_eligible"]:return "DIAGNOSTIC"
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("BEGIN IMMEDIATE")
            r=db.execute("SELECT digest,state FROM receipts WHERE event_id=?",(e["event_id"],)).fetchone()
            if r:
                E.require(r[0]==e["payload_sha256"],"EVENT_CONFLICT");return r[1]
            db.execute("INSERT INTO receipts(event_id,digest,state) VALUES(?,?,'AMBIGUOUS')",(e["event_id"],e["payload_sha256"]))
        state="AMBIGUOUS";echo=None;mid=None
        try:
            response=send(e["canonical_alert_text"])
            mid=response.get("id")
            if isinstance(mid,str) and mid.isdigit() and len(mid)<=32:
                echo=response.get("content")
                state="CONTENT_VERIFIED" if echo==e["canonical_alert_text"] else ("ACK_ONLY" if echo is None else "CONTENT_MISMATCH")
        except Exception:pass
        with closing(sqlite3.connect(self.path)) as db,db:
            db.execute("UPDATE receipts SET state=?,content_sha=?,message_id=? WHERE event_id=?",
                       (state,E.sha(echo.encode("utf-8")) if isinstance(echo,str) else None,mid if isinstance(mid,str) and mid.isdigit() else None,e["event_id"]))
        return state

def dispatch_page(signed,key,root,run,day,dispatcher,send):
    """Source-side bounded pump, invoked only by an approved online scheduler.
    It consumes the identical signed page exposed to Windows; no second formatter.
    """
    p,events=verify_page(signed,key,root,run,day)
    states={}
    for envelope,e in zip(p["events"],events):
        states[e["event_id"]]=dispatcher.dispatch(envelope,key,send)
    return {"cursor":p["after"]+len(events),"watermark":p["watermark"],
            "states":states,"complete":p["after"]+len(events)==p["watermark"] and
            all(v in ("CONTENT_VERIFIED","DIAGNOSTIC") for v in states.values())}
