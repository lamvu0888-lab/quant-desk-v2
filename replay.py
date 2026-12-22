"""Bounded, replay-only, synthetic snapshot. No external writes or live feed."""
import secrets,hashlib,threading,time,re,os
from pathlib import Path
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from lab import alert_r5 as E,capture_r5 as C
PREFIX="/r5/synthetic-replay/"
PIN="ddf6f9cd277931d2342ff7527d2b0c3f5c93eb8fb0765962966cd794189cd872"
UNTIL=1797984000  # 2026-12-23 00:00 UTC
def digest(s):return hashlib.sha256(s.encode("ascii")).hexdigest()

class Window:
    def __init__(self,volume,signer,frames,source,seals,pin=PIN,until=UNTIL,seconds=120):
        self.pin,self.until,self.seconds=pin,until,seconds
        self.marker=Path(volume)/("used-"+pin)
        self.key=signer
        self.public=signer.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex()
        self.items={"begin":{"source":source,"seals":seals},**frames,"close":{}}
        self.lock=threading.Lock()
        self.session=None
        self.deadline=0
        self.count=0
        self.nonces=set()
        self.closed=False
    def handle(self,env):
        received=time.time_ns()
        if env.get("REQUEST_METHOD")!="GET":return 405,{}
        if env.get("wsgi.url_scheme")!="https" and env.get("HTTP_X_FORWARDED_PROTO")!="https":return 403,{}
        if env.get("QUERY_STRING") or env.get("CONTENT_LENGTH","") not in ("","0"):return 400,{}
        auth=env.get("HTTP_AUTHORIZATION","")
        if not re.fullmatch("Bearer [0-9a-f]{64}",auth) or not secrets.compare_digest(digest(auth[7:]),self.pin):return 403,{}
        op=env["PATH_INFO"][len(PREFIX):]
        nonce=env.get("HTTP_X_REPLAY_NONCE","")
        client=env.get("HTTP_X_REPLAY_SESSION","")
        if op not in self.items or not re.fullmatch("[a-f0-9]{32}",nonce) or not re.fullmatch("[a-f0-9]{32}",client):return 400,{}
        with self.lock:
            now=time.monotonic()
            if self.closed or time.time()>=self.until or self.count>=8:return 410,{}
            if self.session is None:
                if op!="begin":return 409,{}
                if time.time()+self.seconds>self.until:return 410,{}
                try:
                    with self.marker.open("xb") as f:
                        f.write(b"consumed"); f.flush();os.fsync(f.fileno())
                except FileExistsError:return 410,{}
                except OSError:return 503,{}
                self.session=client
                self.deadline=now+self.seconds
            elif now>=self.deadline:return 410,{}
            elif not secrets.compare_digest(client,self.session):return 403,{}
            elif op=="begin":return 409,{}
            if nonce in self.nonces:return 409,{}
            self.nonces.add(nonce)
            self.count+=1
            if op=="close":self.closed=True
            data=dict(mode="SYNTHETIC",op=op,nonce=nonce,session=client,public=self.public,
                      payload=self.items[op],server_received_ns=received,server_ready_ns=time.time_ns())
            return 200,C.sig(data,self.key)
