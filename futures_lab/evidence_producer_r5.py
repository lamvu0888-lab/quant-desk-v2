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
import http.client
import time
from . import alert_r5 as E
from . import evidence_store_r5 as S

PATH="/r5/evidence-producer/v1"
MAX_WIRE=2*1024*1024


def _health_framing(r):
    headers = r.headers
    if headers.defects or any(headers.get_all(k) for k in ("Trailer", "Content-Encoding", "Upgrade")):
        return False
    if any("close" in v.lower() for v in headers.get_all("Connection", [])):
        return False
    lengths = headers.get_all("Content-Length", [])
    encodings = headers.get_all("Transfer-Encoding", [])
    if r.chunked:
        return (r.version == 11 and r.length is None and not lengths
                and len(encodings) == 1 and encodings[0].lower() == "chunked")
    return not encodings and len(lengths) == 1 and (r.length != 10 or lengths == ["10"])


def _read_health_chunks(r):
    # HTTPResponse.read accepts trailers and some incomplete terminators.
    # Parse only this ten-byte probe. At most 10 data chunks and 142 wire bytes.
    fp = r.fp
    expected = b"process up"
    offset = 0
    for _ in range(11):
        line = fp.readline(10)
        if not re.fullmatch(rb"[0-9a-fA-F]{1,8}\r\n", line):
            return "CHUNK_SIZE"
        size = int(line[:-2], 16)
        if not size:
            if offset != len(expected) or fp.read(2) != b"\r\n":
                return "CHUNK_END"
            # Release the response file only after consuming the final empty line.
            r.close()
            return None if r.isclosed() else "INCOMPLETE"
        if size > len(expected) - offset:
            return "CHUNK_LIMIT"
        if fp.read(size) != expected[offset:offset + size]:
            return "CHUNK_DATA"
        if fp.read(2) != b"\r\n":
            return "CHUNK_CRLF"
        offset += size
    return "CHUNK_LIMIT"


def https_exchange(origin,allowed_host,token):
    u=urlsplit(origin)
    E.require(u.scheme=="https" and u.hostname==allowed_host and u.port in (None,443) and
              not u.username and not u.password and u.path in ("","/") and not u.query and not u.fragment and
              type(token) is str and 32<=len(token)<=256 and not any(x.isspace() for x in token),"PRODUCER_DESTINATION")
    # A single evidence writer owns the transport. Build TLS only on its first
    # exchange, never on the paper thread (which checks the factory on every save).
    E.require(u.netloc in (allowed_host, allowed_host + ":443") and
              all(c.isascii() and (c.isalnum() or c in ".-") for c in allowed_host)
              and bool(allowed_host), "PRODUCER_HOST")
    conn = context = None
    last = 0.0

    def close():
        nonlocal conn
        old, conn = conn, None
        if old is not None:
            old.close()

    def exchange(body):
        nonlocal conn, context, last
        raw = E.canonical(body)
        E.require(len(raw) <= MAX_WIRE, "PRODUCER_BYTES")
        try:
            # Only reuse a recent, completely consumed response. Never resend
            # a POST if the connection closed during an ambiguous operation.
            if conn is not None and time.monotonic() - last >= 1.0:
                close()
            if context is None:
                context = ssl.create_default_context()
            if conn is None:
                conn = http.client.HTTPSConnection(allowed_host, timeout=2, context=context)
            conn.request("POST", PATH, body=raw, headers={
                "Authorization": "Bearer " + token, "Content-Type": "application/json",
                "Accept": "application/json"})
            with conn.getresponse() as response:
                E.require(response.status == 200, "PRODUCER_STATUS")
                size = response.length
                data = response.read(4097)
                E.require(len(data) <= 4096 and (size is None or size == len(data))
                          and response.isclosed(), "PRODUCER_RESPONSE")
                answer = strict_json(data)
                if response.will_close:
                    close()
                last = time.monotonic()
                return answer
        except Exception:
            close()
            raise ValueError("EVIDENCE_TRANSPORT_UNAVAILABLE") from None

    probes = 0

    # Fixed internal labels only. Do not retain headers, payloads or exception text.
    def probe():
        nonlocal probes, last
        if conn is None:
            return "NO_CONNECTION"
        if probes >= 2400:
            return "PROBE_CAP"
        age = time.monotonic() - last
        if age < .75:
            return "EARLY"
        if age >= 1 or getattr(conn, "sock", None) is None:
            close()
            return "AGED" if age >= 1 else "NO_SOCKET"
        probes += 1
        stage = "SET_TIMEOUT"
        try:
            sock = conn.sock
            timeout = sock.gettimeout()
            sock.settimeout(.15)
            stage = "SEND"
            conn.request("GET", "/healthz", headers={"Cache-Control": "no-store"})
            stage = "HEADERS"
            with conn.getresponse() as r:
                stage = "VALIDATE"
                reason = None
                if r.status != 200:
                    reason = "STATUS"
                elif r.will_close:
                    reason = "CLOSE" if r.length is not None else "CLOSE_UNSIZED"
                elif not _health_framing(r):
                    reason = "FRAMING"
                elif r.chunked:
                    stage = "READ"
                    reason = _read_health_chunks(r)
                elif r.length != 10:
                    reason = "LENGTH"
                else:
                    stage = "READ"
                    body = r.read(11)
                    if body != b"process up":
                        reason = "SHORT" if len(body) < 10 else "BODY"
                    elif not r.isclosed():
                        reason = "INCOMPLETE"
                if reason is not None:
                    close()
                    return reason
                stage = "RELEASE"
            stage = "RESTORE_TIMEOUT"
            sock.settimeout(timeout)
            last = time.monotonic()
            return "REUSABLE"
        except Exception as exc:
            close()
            suffix = "_TIMEOUT" if isinstance(exc, TimeoutError) else "_ERROR"
            return stage + suffix

    def idle():
        exchange.probe_code = probe()

    exchange.probe_code = "NOT_RUN"
    exchange.idle = idle
    exchange.close = close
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
        try:
            answer=exchange(request)
            E.require(type(answer) is dict and set(answer)=={"owner"} and E.uuid_ok(answer["owner"]),"PRODUCER_ACK")
        except Exception:
            self.close()
            raise
        self.owner=answer["owner"]

    def idle(self):
        probe = getattr(self.exchange, "idle", None)
        if probe is not None and S.now() < E.timestamp(self.sc["end_utc"]):
            probe()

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

    def close(self):
        cleanup = getattr(self.exchange, "close", None)
        if cleanup is not None:
            cleanup()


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
