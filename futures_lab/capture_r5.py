"""R5 capture extension: paper evidence only. No broker client or order route.

Source journals are dedicated sidecars, never the production ledger. Receiver
journals preserve every observed response/receipt before deduplication.
"""
import hashlib, hmac, json, sqlite3, time, uuid
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs
from . import alert_r5 as E, alert_delivery_r5 as D

SCHEMA="QD_R5_SANITIZED_ALERT_COMPARISON_V1"
ROOTS=("MES","MNQ")
SAFETY=dict(practice_gate="LOCKED",combine_gate="LOCKED",account_requests=0,order_requests=0,production_writes=0)
MAX_ATTEMPTS=100000
MAX_CAPTURE_BYTES=2*1024*1024
def utc():return datetime.now(timezone.utc).isoformat()
def req(ok,code):E.require(ok,code)
def exact(obj,keys,code):req(type(obj) is dict and set(obj)==set(keys),code)
def stamp(v):return E.iso(v)
def scope(run,day,start,end):
    req(E.uuid_ok(run) and datetime.fromisoformat(day).date().isoformat()==day,"SCOPE")
    start,end=stamp(start),stamp(end)
    req(0<(E.timestamp(end)-E.timestamp(start)).total_seconds()<=86400,"WINDOW")
    return dict(run_id=run,session=day,start_utc=start,end_utc=end)
def summary(e):
    return {k:e[k] for k in ("sequence","event_id","original_signal_id","payload_sha256","content_sha256","event_type")}
def sig(body,key):return {"body":body,"signature":key.sign(E.canonical(body)).hex()}
def checked(envelope,key):
    exact(envelope,{"body","signature"},"SIGNED_WRAPPER")
    try:key.verify(bytes.fromhex(envelope["signature"]),E.canonical(envelope["body"]))
    except Exception:raise ValueError("WRAPPER_SIGNATURE") from None
    return envelope["body"]
def json_read(raw):
    req(type(raw) is bytes and len(raw)<=MAX_CAPTURE_BYTES,"CAPTURE_BYTES")
    def nodup(pairs):
        out={}
        for k,v in pairs:
            req(k not in out,"JSON_DUPLICATE");out[k]=v
        return out
    return json.loads(raw,object_pairs_hook=nodup,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("JSON_NONFINITE")))
def clock_record(c):
    if c is None:return None
    exact(c,{"offset_ms","uncertainty_ms","valid_from_utc","valid_through_utc"},"CLOCK")
    from math import isfinite
    req(all(type(c[k]) in (int,float) and isfinite(c[k]) for k in ("offset_ms","uncertainty_ms")) and abs(c["offset_ms"])<=86400000 and 0<=c["uncertainty_ms"]<=86400000,"CLOCK")
    req(E.timestamp(c["valid_from_utc"])<=E.timestamp(c["valid_through_utc"]),"CLOCK")
    return dict(c)
def clock_series(c):
    if type(c) is not list:return clock_record(c)
    req(0<len(c)<=1440,"CLOCK_SERIES")
    result=[clock_record(x) for x in c];req(all(x is not None for x in result),"CLOCK_SERIES")
    for a,b in zip(result,result[1:]):
        req(E.timestamp(a["valid_through_utc"])<E.timestamp(b["valid_from_utc"]),"CLOCK_SERIES_OVERLAP")
    return result
def out_header(kind,sc,mode,clock):
    return dict(schema=SCHEMA,kind=kind,mode=mode,scope=sc,safety=dict(SAFETY),clock=clock_series(clock),streams=[])
class Journal:
    def __init__(self,path,sc,mode,kind):
        req(mode in ("SYNTHETIC","AUTHORIZED_SANITIZED_PAPER"),"MODE")
        self.path=Path(path);self.sc=scope(sc["run_id"],sc["session"],sc["start_utc"],sc["end_utc"]);self.mode=mode
        self.kind=kind
        # Require a dedicated new file or an exact previously created capture journal.
        req(not self.path.is_symlink(), "SYMLINK")
        if self.path.exists():
            with closing(sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True)) as d:
                try:r=d.execute("SELECT value FROM capture_meta WHERE name='identity'").fetchone()
                except sqlite3.Error:raise ValueError("NOT_CAPTURE_JOURNAL") from None
            req(r is not None and json.loads(r[0])==[kind,self.sc,mode],"JOURNAL_SCOPE")
        with self.db() as d:
            d.execute("CREATE TABLE IF NOT EXISTS capture_meta(name TEXT PRIMARY KEY,value TEXT NOT NULL)")
            d.execute("INSERT OR IGNORE INTO capture_meta VALUES('identity',?)",(json.dumps([kind,self.sc,mode],sort_keys=True),))
            req(self.meta(d,"identity")==[kind,self.sc,mode],"JOURNAL_SCOPE")
    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path,timeout=5)) as d:
            d.execute("PRAGMA synchronous=FULL")
            with d:yield d
    def meta(self,d,name):
        r=d.execute("SELECT value FROM capture_meta WHERE name=?",(name,)).fetchone()
        return json.loads(r[0]) if r else None
    def put(self,d,name,v):
        d.execute("INSERT INTO capture_meta VALUES(?,?)",(name,json.dumps(v,sort_keys=True)))
    def read_page(self,signed,key,root):
        req(root in ROOTS,"ROOT")
        return D.verify_page(signed,key,root,self.sc["run_id"],self.sc["session"])

class Source(Journal):
    """Reads already verified original source pages; persists independent sidecar."""
    def __init__(self,path,sc,mode,signer,clock=utc):
        super().__init__(path,sc,mode,"SOURCE");self.signer=signer;self.pub=signer.public_key();self.clock=clock
        with self.db() as d:
            d.execute("CREATE TABLE IF NOT EXISTS source_events(root TEXT,seq INTEGER,event_id TEXT UNIQUE,record TEXT,first_publish TEXT,PRIMARY KEY(root,seq))")
            d.execute("CREATE TABLE IF NOT EXISTS source_pages(id INTEGER PRIMARY KEY,root TEXT,after_seq INTEGER,watermark INTEGER,observed TEXT,published TEXT)")
    def _archive(self,signed,root,publish):
        page,events=self.read_page(signed,self.pub,root)
        at=stamp(self.clock())
        req(E.timestamp(at)>=E.timestamp(self.sc["start_utc"]),"BEFORE_WINDOW")
        if publish:req(E.timestamp(at)<=E.timestamp(self.sc["end_utc"]),"PUBLISH_WINDOW_CLOSED")
        records=[]
        with self.db() as d:
            d.execute("BEGIN IMMEDIATE")
            req(self.meta(d,"seal:"+root) is None,"ALREADY_SEALED")
            high=d.execute("SELECT MAX(watermark) FROM source_pages WHERE root=?",(root,)).fetchone()[0]
            req(high is None or page["watermark"]>=high,"SOURCE_WATERMARK_REGRESSION")
            req(d.execute("SELECT COUNT(*) FROM source_pages").fetchone()[0]<MAX_ATTEMPTS,"SOURCE_LIMIT")
            for e in events:
                begin,end=map(E.timestamp,(self.sc["start_utc"],self.sc["end_utc"]))
                req(begin<=E.timestamp(e["committed_utc"])<=end and E.timestamp(at)>=E.timestamp(e["committed_utc"]),"SOURCE_TIME")
                rec=dict(summary(e),committed_utc=e["committed_utc"])
                old=d.execute("SELECT record,first_publish FROM source_events WHERE root=? AND seq=?",(root,e["sequence"])).fetchone()
                if old:
                    req(json.loads(old[0])==rec,"SOURCE_CONFLICT")
                    first=old[1]
                    if publish and first is None:
                        first=at;d.execute("UPDATE source_events SET first_publish=? WHERE root=? AND seq=?",(first,root,e["sequence"]))
                else:
                    first=at if publish else None
                    d.execute("INSERT INTO source_events VALUES(?,?,?,?,?)",(root,e["sequence"],e["event_id"],json.dumps(rec,sort_keys=True),first))
                records.append({"sequence":e["sequence"],"first_publish_ready_utc":first})
            d.execute("INSERT INTO source_pages(root,after_seq,watermark,observed,published) VALUES(?,?,?,?,?)",(root,page["after"],page["watermark"],at,at if publish else None))
        return page,records,at
    def archive(self,signed,root):
        """Inventory source-signed rows without pretending they were delivered."""
        self._archive(signed,root,False)
    def publish(self,signed,root):
        # Called at response-ready boundary; first publish-ready time survives replay.
        p,times,at=self._archive(signed,root,True)
        body=dict(schema="QD_R5_CAPTURE_PAGE_V1",scope=self.sc,root=root,publish_ready_utc=at,first_publications=times,signed_page=signed)
        wire=E.canonical(sig(body,self.signer));req(len(wire)<=MAX_CAPTURE_BYTES,"CAPTURE_BYTES")
        return wire
    def seal(self,root,reader):
        """Take two fresh authoritative read-only snapshots after capture closes.
        Caller must freeze the approved capture window, not reconstruct a prior ledger.
        """
        req(E.timestamp(self.clock())>=E.timestamp(self.sc["end_utc"]),"WINDOW_OPEN")
        run,day=self.sc["run_id"],self.sc["session"]
        first,_=self.read_page(reader(root,run,day,0,1),self.pub,root)
        p,events=self.read_page(reader(root,run,day,first["watermark"],1),self.pub,root)
        req(p["after"]==p["watermark"]==first["watermark"] and p["checkpoint_utc"]==first["checkpoint_utc"] and not events,"TERMINAL_PAGE")
        req(E.timestamp(p["checkpoint_utc"])<=E.timestamp(self.sc["end_utc"]),"CHECKPOINT_OUTSIDE_WINDOW")
        with self.db() as d:
            d.execute("BEGIN IMMEDIATE")
            req(self.meta(d,"seal:"+root) is None,"ALREADY_SEALED")
            rows=d.execute("SELECT seq,record,first_publish FROM source_events WHERE root=? ORDER BY seq",(root,)).fetchall()
            req([r[0] for r in rows]==list(range(1,p["watermark"]+1)),"SOURCE_COVERAGE_GAP")
            records=[dict(json.loads(r[1]),published_utc=r[2]) for r in rows]
            old=d.execute("SELECT MAX(watermark) FROM source_pages WHERE root=?",(root,)).fetchone()[0]
            req(old is None or old<=p["watermark"],"SOURCE_WATERMARK_REGRESSION")
            body=dict(schema="QD_R5_CAPTURE_SEAL_V1",scope=self.sc,root=root,watermark=p["watermark"],source_records_sha256=E.digest(records),checkpoint_utc=p["checkpoint_utc"])
            signed=sig(body,self.signer);self.put(d,"seal:"+root,signed)
        return signed
    def archive_full_and_seal(self,root,reader):
        """Collect entire authoritative inventory after the window; source-only rows
        not previously exposed retain null publication time. Never reconstruct history."""
        req(E.timestamp(self.clock())>=E.timestamp(self.sc["end_utc"]),"WINDOW_OPEN")
        after=0;run,day=self.sc["run_id"],self.sc["session"]
        while True:
            raw=reader(root,run,day,after,E.MAX_EVENTS)
            p,events=self.read_page(raw,self.pub,root)
            self.archive(raw,root)
            after+=len(events)
            if after==p["watermark"]:break
            req(len(events)>0 and after<=MAX_ATTEMPTS,"SOURCE_COVERAGE_GAP")
        return self.seal(root,reader)
    def get_seal(self,root):
        req(root in ROOTS,"ROOT")
        with self.db() as d:
            v=self.meta(d,"seal:"+root)
            req(v is not None,"SEAL_NOT_READY")
            checked(v,self.pub)
            return v
    def export(self,clock=None):
        out=out_header("SOURCE",self.sc,self.mode,clock)
        with self.db() as d:
            d.execute("BEGIN")
            for root in ROOTS:
                rows=d.execute("SELECT record,first_publish FROM source_events WHERE root=? ORDER BY seq",(root,)).fetchall()
                events=[dict(json.loads(r[0]),published_utc=r[1]) for r in rows]
                seal=self.meta(d,"seal:"+root)
                if seal:
                    b=checked(seal,self.pub);req(b["source_records_sha256"]==E.digest(events),"SEALED_HASH")
                high=seal["body"]["watermark"] if seal else (d.execute("SELECT MAX(watermark) FROM source_pages WHERE root=?",(root,)).fetchone()[0] or 0)
                out["streams"].append(dict(root=root,watermark=high,sealed=seal is not None,events=events))
        return out

class Receiver(Journal):
    """Every observed response/verified receipt stored before dedup/confirmation."""
    def __init__(self,path,sc,mode,public_key,wall=utc,mono=time.perf_counter_ns):
        super().__init__(path,sc,mode,"WINDOWS");self.pub=public_key;self.wall=wall;self.mono=mono
        with self.db() as d:
            d.execute("CREATE TABLE IF NOT EXISTS arrivals(id INTEGER PRIMARY KEY,root TEXT,utc TEXT,mono_ns INTEGER,status TEXT,watermark INTEGER,error TEXT,body_sha TEXT,publish_ready TEXT,verified_mono INTEGER)")
            d.execute("CREATE TABLE IF NOT EXISTS attempts(id INTEGER PRIMARY KEY,arrival INTEGER,root TEXT,seq INTEGER,event_id TEXT,record TEXT,received TEXT,accepted INTEGER DEFAULT 0,display_count INTEGER DEFAULT 0,state TEXT,first_publish TEXT,display_mono INTEGER)")
            d.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_accept ON attempts(root,seq) WHERE accepted=1")
            d.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_event ON attempts(event_id) WHERE accepted=1")
    def cursor(self,root):
        with self.db() as d:return d.execute("SELECT COALESCE(MAX(seq),0) FROM attempts WHERE root=? AND accepted=1",(root,)).fetchone()[0]
    def receive(self,raw,root,display,arrival=None):
        """arrival = (UTC wall, monotonic_ns) sampled immediately after full body receive.
        display(text, stale) MUST return independently confirmed written/rendered UTF-8 bytes.
        """
        req(root in ROOTS,"ROOT")
        received,mono=arrival if arrival is not None else (self.wall(),self.mono())
        received=stamp(received);req(type(mono) is int and mono>=0,"MONOTONIC")
        with self.db() as d:
            d.execute("BEGIN IMMEDIATE")
            req(self.meta(d,"final:"+root) is None,"RECEIVER_FINAL")
            req(d.execute("SELECT COUNT(*) FROM arrivals").fetchone()[0]<MAX_ATTEMPTS,"RECEIVER_LIMIT")
            aid=d.execute("INSERT INTO arrivals(root,utc,mono_ns,status) VALUES(?,?,?,'STARTED')",(root,received,mono)).lastrowid
        try:
            b=checked(json_read(raw),self.pub)
            exact(b,{"schema","scope","root","publish_ready_utc","first_publications","signed_page"},"CAPTURE_SCHEMA")
            req((b["schema"],b["scope"],b["root"])==("QD_R5_CAPTURE_PAGE_V1",self.sc,root),"CAPTURE_SCOPE")
            p,es=self.read_page(b["signed_page"],self.pub,root)
            pub=E.timestamp(b["publish_ready_utc"]);req(E.timestamp(self.sc["start_utc"])<=pub<=E.timestamp(self.sc["end_utc"]),"PUBLISH_SCOPE")
            req(type(b["first_publications"]) is list and len(b["first_publications"])==len(es),"PUBLICATIONS")
            rows=[]
            for e,timing in zip(es,b["first_publications"]):
                exact(timing,{"sequence","first_publish_ready_utc"},"PUBLICATION")
                req(timing["sequence"]==e["sequence"] and E.timestamp(e["committed_utc"])<=E.timestamp(timing["first_publish_ready_utc"])<=pub,"PUBLICATION")
                rec=summary(e)
                # Hash observed body and payload independently after signature verification.
                rec["content_sha256"]=hashlib.sha256(e["canonical_alert_text"].encode("utf-8")).hexdigest()
                rec["payload_sha256"]=E.digest({k:v for k,v in e.items() if k!="payload_sha256"})
                rows.append((e,rec,timing["first_publish_ready_utc"]))
            with self.db() as d:
                d.execute("BEGIN IMMEDIATE")
                req(d.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]+len(rows)<=MAX_ATTEMPTS,"RECEIPT_LIMIT")
                ids=[]
                for e,rec,first in rows:
                    ids.append(d.execute("INSERT INTO attempts(arrival,root,seq,event_id,record,received,state,first_publish) VALUES(?,?,?,?,?,?,'OBSERVED',?)",(aid,root,e["sequence"],e["event_id"],json.dumps(rec,sort_keys=True),received,first)).lastrowid)
                d.execute("UPDATE arrivals SET status='VERIFIED',watermark=?,body_sha=?,publish_ready=?,verified_mono=? WHERE id=?",(p["watermark"],hashlib.sha256(raw).hexdigest(),b["publish_ready_utc"],self.mono(),aid))
            # The receipt log is now durable even if any subsequent verification/display fails.
            with self.db() as d:
                d.execute("BEGIN IMMEDIATE")
                cursor=d.execute("SELECT COALESCE(MAX(seq),0) FROM attempts WHERE root=? AND accepted=1",(root,)).fetchone()[0]
                req(p["after"]<=cursor and p["watermark"]>=cursor,"GAP_OR_STALE_WATERMARK")
                show=[]
                for rid,(e,rec,first) in zip(ids,rows):
                    old=d.execute("SELECT record FROM attempts WHERE root=? AND seq=? AND accepted=1",(root,e["sequence"])).fetchone()
                    if old:
                        req(json.loads(old[0])==rec,"EVENT_CONFLICT")
                        d.execute("UPDATE attempts SET state='REPLAY' WHERE id=?",(rid,));continue
                    req(e["sequence"]==cursor+1,"GAP")
                    d.execute("UPDATE attempts SET accepted=1,state=? WHERE id=?",("DISPLAY_PENDING" if e["alert_eligible"] else "DIAGNOSTIC",rid))
                    cursor=e["sequence"]
                    if e["alert_eligible"]:show.append((rid,e))
            for rid,e in show:
                stale=e["event_type"]=="PENDING" and E.timestamp(received)>=E.timestamp(e["valid_until_utc"])
                rendered=display(e["canonical_alert_text"],stale)
                req(type(rendered) is bytes and rendered==e["canonical_alert_text"].encode("utf-8"),"DISPLAY_NOT_CONFIRMED")
                with self.db() as d:
                    d.execute("UPDATE attempts SET display_count=1,state='DISPLAYED',display_mono=? WHERE id=? AND state='DISPLAY_PENDING'",(self.mono(),rid))
            with self.db() as d:d.execute("UPDATE arrivals SET status='COMPLETE' WHERE id=?",(aid,))
            return dict(cursor=cursor,watermark=p["watermark"],recorded=len(rows))
        except Exception as exc:
            # Bounded reason only. Never log raw payload, terminal secret or exception string.
            code=str(exc) if isinstance(exc,ValueError) and len(str(exc))<=48 and str(exc).replace("_","").isalnum() else "CAPTURE_ERROR"
            with self.db() as d:d.execute("UPDATE arrivals SET status='FAULT',error=? WHERE id=?",(code,aid))
            raise ValueError("CAPTURE_FAULT") from None
    def transport_failure(self,root,arrival=None):
        """Record a failed GET/response; unknown delivery stays incomplete."""
        req(root in ROOTS,"ROOT");t,m=arrival if arrival is not None else (self.wall(),self.mono())
        with self.db() as d:
            d.execute("BEGIN IMMEDIATE");req(self.meta(d,"final:"+root) is None,"RECEIVER_FINAL")
            req(d.execute("SELECT COUNT(*) FROM arrivals").fetchone()[0]<MAX_ATTEMPTS,"RECEIVER_LIMIT")
            d.execute("INSERT INTO arrivals(root,utc,mono_ns,status,error) VALUES(?,?,?,'FAULT','TRANSPORT_FAILURE')",(root,stamp(t),m))
    def finalize(self,root,signed_seal):
        b=checked(signed_seal,self.pub)
        exact(b,{"schema","scope","root","watermark","source_records_sha256","checkpoint_utc"},"SEAL")
        req((b["schema"],b["scope"],b["root"])==("QD_R5_CAPTURE_SEAL_V1",self.sc,root) and type(b["watermark"]) is int and 0<=b["watermark"]<=MAX_ATTEMPTS,"SEAL_SCOPE")
        req(E.timestamp(self.wall())>=E.timestamp(self.sc["end_utc"]),"WINDOW_OPEN")
        with self.db() as d:
            d.execute("BEGIN IMMEDIATE");req(self.meta(d,"final:"+root) is None,"RECEIVER_FINAL")
            self.put(d,"final:"+root,signed_seal)
    def export(self,clock=None):
        out=out_header("WINDOWS",self.sc,self.mode,clock);diagnostics={}
        with self.db() as d:
            d.execute("BEGIN")
            for root in ROOTS:
                rows=d.execute("SELECT record,received,accepted,display_count,state FROM attempts WHERE root=? ORDER BY id",(root,)).fetchall()
                events=[dict(json.loads(rec),received_utc=t,accepted=bool(a),display_count=c) for rec,t,a,c,_ in rows]
                faults=d.execute("SELECT COUNT(*) FROM arrivals WHERE root=? AND status!='COMPLETE'",(root,)).fetchone()[0]
                unconfirmed=sum(state not in ("REPLAY","DISPLAYED","DIAGNOSTIC") for _,_,_,_,state in rows)
                cursor=d.execute("SELECT COALESCE(MAX(seq),0) FROM attempts WHERE root=? AND accepted=1",(root,)).fetchone()[0]
                final=self.meta(d,"final:"+root);high=checked(final,self.pub)["watermark"] if final else None
                complete=final is not None and faults==0 and unconfirmed==0 and cursor==high
                out["streams"].append(dict(root=root,cursor=cursor,receipt_log_complete=complete,events=events))
                local_times=d.execute("SELECT a.seq, a.display_mono-r.mono_ns FROM attempts a JOIN arrivals r ON a.arrival=r.id WHERE a.root=? AND a.state='DISPLAYED' ORDER BY a.id",(root,)).fetchall()
                diagnostics[root]=dict(final_watermark=high,arrival_faults_or_incomplete=faults,unconfirmed_receipts=unconfirmed,
                    receipt_attempts=len(rows),deduplicated_replays=sum(state=="REPLAY" for _,_,_,_,state in rows),
                    receipt_to_display_ms=[{"sequence":seq,"ms":round(ns/1e6,3)} for seq,ns in local_times if ns is not None and ns>=0])
        return out,diagnostics

PATH="/r5/capture"
SEAL_PATH=PATH+"/seal"
TIME_PATH=PATH+"/time"
def application(source,token,reader):
    """GET-only WSGI surface; no listener auto-started, no Topstep connection.
    reader(root,run,session,after,limit) provides existing signed read-only source page.
    """
    req(type(token) is str and len(token)>=32,"READ_ROLE")
    def app(env,start_response):
        status="403 Forbidden";body=b'{"error":"AUTH"}'
        try:
            path=env.get("PATH_INFO")
            if env.get("REQUEST_METHOD")!="GET" or path not in (PATH,SEAL_PATH,TIME_PATH):
                status="405 Method Not Allowed";body=b'{"error":"READ_ONLY"}'
            elif env.get("wsgi.url_scheme")=="https" and hmac.compare_digest(env.get("HTTP_AUTHORIZATION",""),"Bearer "+token):
                arrived=stamp(source.clock())
                q=parse_qs(env.get("QUERY_STRING",""),strict_parsing=True,max_num_fields=5)
                expected={PATH:{"root","run","session","after","limit"},SEAL_PATH:{"root","run","session"},TIME_PATH:{"run","session","nonce"}}[path]
                req(set(q)==expected and all(len(v)==1 for v in q.values()),"SCOPE")
                run,day=q["run"][0],q["session"][0]
                req(run==source.sc["run_id"] and day==source.sc["session"],"SCOPE")
                if path==TIME_PATH:
                    from .capture_clock_r5 import signed_time
                    body=E.canonical(signed_time(source.sc,q["nonce"][0],arrived,stamp(source.clock()),source.signer))
                else:
                    root=q["root"][0];req(root in ROOTS,"SCOPE")
                    if path==SEAL_PATH:body=E.canonical(source.get_seal(root))
                    else:
                        after,limit=q["after"][0],q["limit"][0]
                        req(after.isdigit() and limit.isdigit() and 0<=int(after)<=MAX_ATTEMPTS and 1<=int(limit)<=E.MAX_EVENTS,"SCOPE")
                        body=source.publish(reader(root,run,day,int(after),int(limit)),root)
                status="200 OK"
        except Exception:status="409 Conflict";body=b'{"error":"EVIDENCE_UNAVAILABLE"}'
        start_response(status,[("Content-Type","application/json"),("Cache-Control","no-store"),("Content-Length",str(len(body)))])
        return [body]
    return app

def collect_once(receiver,fetch_bytes,root,display,limit=200,after=None):
    """One bounded poll of an explicitly composed read-only GET; no automatic trading.
    Fetch callback returns bytes; the timestamp is taken immediately after body delivery.
    """
    req(root in ROOTS and type(limit) is int and 1<=limit<=E.MAX_EVENTS,"SCOPE")
    if after is None:after=receiver.cursor(root)
    req(type(after) is int and 0<=after<=MAX_ATTEMPTS,"CURSOR")
    try:raw=fetch_bytes(root,receiver.sc["run_id"],receiver.sc["session"],after,limit)
    except Exception:
        receiver.transport_failure(root);raise ValueError("READ_ONLY_FEED_UNAVAILABLE") from None
    arrival=(receiver.wall(),receiver.mono())
    return receiver.receive(raw,root,display,arrival)
