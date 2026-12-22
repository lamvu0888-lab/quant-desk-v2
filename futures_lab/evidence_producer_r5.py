"""Separate evidence sink producer. Never imports broker/market clients.
Only called from the bounded evidence thread, not the paper save thread.
No listener, retry, or network action on import.
"""
import hmac
import json
import re
import ssl
import threading
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPSHandler,HTTPRedirectHandler,ProxyHandler
from . import alert_r5 as E
from . import evidence_store_r5 as S

PATH="/r5/evidence-producer/v1"
MAX_WIRE=2*1024*1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kw):raise ValueError("REDIRECT_BLOCKED")


def https_exchange(origin,allowed_host,token):
    u=urlsplit(origin)
    E.require(u.scheme=="https" and u.hostname==allowed_host and u.port in (None,443) and
              not u.username and not u.password and u.path in ("","/") and not u.query and not u.fragment and
              type(token) is str and 32<=len(token)<=256 and not any(x.isspace() for x in token),"PRODUCER_DESTINATION")
    def exchange(body):
        raw=E.canonical(body);E.require(len(raw)<=MAX_WIRE,"PRODUCER_BYTES")
        req=Request(origin.rstrip("/")+PATH,data=raw,method="POST",headers={"Authorization":"Bearer "+token,"Content-Type":"application/json","Accept":"application/json"})
        try:
            with build_opener(ProxyHandler({}),NoRedirect(),HTTPSHandler(context=ssl.create_default_context())).open(req,timeout=2) as r:
                raw=r.read(4097);E.require(r.status==200 and len(raw)<=4096,"PRODUCER_RESPONSE")
                return strict_json(raw)
        except Exception:raise ValueError("EVIDENCE_TRANSPORT_UNAVAILABLE") from None
    return exchange


class RemoteWriter:
    """The remote service sees only hashes + already-rendered *new* committed events."""
    @staticmethod
    def factory(origin,host,token):
        exchange=https_exchange(origin,host,token)
        return lambda path,sc,sha:RemoteWriter(exchange,sc,sha,automatic=True)

    def __init__(self,exchange,sc,sha,*,automatic=False):
        self.automatic=automatic
        self.exchange,self.sc,self.sha=exchange,sc,sha
        self.seq={r:0 for r in S.ROOTS}
        request={"op":"start","scope":sc,"worker_sha256":sha}
        if automatic:request["protocol"]="R54"
        answer=exchange(request)
        E.require(type(answer) is dict and set(answer)=={"owner"} and E.uuid_ok(answer["owner"]),"PRODUCER_ACK")
        self.owner=answer["owner"]

    def send(self,op,**fields):
        return self.exchange(dict(op=op,scope=self.sc,owner=self.owner,**fields))

    def record(self,root,day,before,after,state,low,high,*,poison=None):
        phase=S.phase_for(self.sc,root,day,low,high)
        events=S.events_for(self.sc,self.sha,root,before,after,state,self.seq[root],high[0],phase)
        answer=self.send("record",root=root,session=day,before_hash=E.ledger_hash(before),after_hash=E.ledger_hash(after),
                         events=events,lower=[E.iso(low[0]),low[1]],upper=[E.iso(high[0]),high[1]])
        E.require(type(answer) is dict and set(answer)=={"ready","high"} and type(answer["ready"]) is bool and
                  type(answer["high"]) is int and answer["high"]==self.seq[root]+len(events),"PRODUCER_ACK")
        self.seq[root]=answer["high"]
        if answer["ready"]:
            E.require(poison is None or not poison.is_set(),"POISONED")
            # Acknowledged every record first. Never retry an ambiguous append or finalization.
            ack=self.send("seal")
            E.require(type(ack) is dict and set(ack)=={"sealed"} and ack["sealed"] is True,"PRODUCER_SEAL_ACK")
            E.require(poison is None or not poison.is_set(),"POISONED")
            # Independent worker log only after successful response. No bearer, owner or alert text.
            receipt=E.digest(["R52_ACK_V1",self.sc,self.owner,self.seq])
            print("R52_WORKER_ACK",self.sc["run_id"],receipt,flush=True)
            if self.automatic:
                E.require(poison is None or not poison.is_set(),"POISONED")
                reply=self.send("confirm",digest=receipt)
                E.require(type(reply) is dict and set(reply)=={"confirmed"} and reply["confirmed"] is True,"CONFIRM_ACK")
            return True
        return False

    def fault(self,code="COVERAGE_UNKNOWN"):
        try:self.send("fault")
        except Exception:pass

    def close(self):pass


def strict_json(raw):
    def unique(pairs):
        d={}
        for k,v in pairs:
            E.require(k not in d,"DUPLICATE_KEY");d[k]=v
        return d
    return json.loads(raw,object_pairs_hook=unique,parse_constant=lambda x:(_ for _ in ()).throw(ValueError("NONFINITE")))


class Producer:
    """Explicitly composed producer-only WSGI endpoint; no auto-started server.

    Mount on a dedicated service, separate from the existing paper journal.
    Separate writer/read tokens; never forward producer token to Windows.
    One service process; the lock serializes the sole SQLite writer across requests.
    """
    def __init__(self,path,sc,expected_worker_sha,write_token):
        E.require(type(expected_worker_sha) is str and re.fullmatch(r"[0-9a-f]{64}",expected_worker_sha) and
                  type(write_token) is str and 32<=len(write_token)<=256 and not any(x.isspace() for x in write_token),"PRODUCER_AUTH")
        self.path,self.sc,self.sha,self.token=path,sc,expected_worker_sha,write_token
        self.lock=threading.Lock()
        self.writer=None
        self.confirm=None

    def handle(self,b):
        E.require(type(b) is dict and b.get("scope")==self.sc,"PRODUCER_SCOPE")
        op=b.get("op")
        if op=="start":
            if self.confirm is not None:
                E.require(b.get("protocol")=="R54","PROTOCOL")
                b={k:v for k,v in b.items() if k!="protocol"}
            E.require(set(b)=={"op","scope","worker_sha256"} and b["worker_sha256"]==self.sha and self.writer is None,"PRODUCER_START")
            self.writer=S.Writer(self.path,self.sc,self.sha)
            return {"owner":self.writer.owner}
        w=self.writer
        E.require(w is not None and b.get("owner")==w.owner,"PRODUCER_OWNER")
        if op=="confirm":
            E.require(self.confirm is not None and set(b)=={"op","scope","owner","digest"},"CONFIRM")
            return self.confirm(b["digest"])
        if op=="record":
            E.require(set(b)=={"op","scope","owner","root","session","before_hash","after_hash","events","lower","upper"} and
                      all(type(b[k]) is list and len(b[k])==2 for k in ("lower","upper")),"PRODUCER_RECORD")
            try:
                ready=w.record_events(b["root"],b["session"],b["before_hash"],b["after_hash"],b["events"],tuple(b["lower"]),tuple(b["upper"]),defer_seal=True)
                row=w.db.execute("SELECT high FROM checkpoints WHERE root=?",(b["root"],)).fetchone()
                E.require(row is not None,"PRODUCER_CHECKPOINT")
                return {"ready":ready,"high":row[0]}
            except Exception:
                w.fault();raise
        E.require(set(b)=={"op","scope","owner"},"PRODUCER_SCOPE")
        if op=="seal":
            try:w.seal();return {"sealed":True}
            except Exception:w.fault();raise
        if op=="fault":
            w.fault();return {"incomplete":True}
        raise ValueError("PRODUCER_OP")

    def __call__(self,env,start_response):
        status="403 Forbidden";body={"error":"AUTH"}
        try:
            if env.get("PATH_INFO")!=PATH or env.get("REQUEST_METHOD")!="POST":
                status="405 Method Not Allowed";body={"error":"PRODUCER_ONLY"}
            elif env.get("wsgi.url_scheme")=="https" and hmac.compare_digest(env.get("HTTP_AUTHORIZATION",""),"Bearer "+self.token):
                E.require(env.get("CONTENT_TYPE")=="application/json" and not env.get("QUERY_STRING"),"PRODUCER_CONTENT")
                n=int(env.get("CONTENT_LENGTH","0"));E.require(0<n<=MAX_WIRE,"PRODUCER_BYTES")
                raw=env["wsgi.input"].read(n);E.require(len(raw)==n,"PRODUCER_BYTES")
                with self.lock:
                    body=self.handle(strict_json(raw))
                status="200 OK"
        except Exception:
            status="409 Conflict";body={"error":"EVIDENCE_INCOMPLETE"}
        raw=E.canonical(body)
        start_response(status,[("Content-Type","application/json"),("Cache-Control","no-store"),("Content-Length",str(len(raw)))])
        return [raw]

    def close(self):
        with self.lock:
            if self.writer is not None:self.writer.close();self.writer=None
