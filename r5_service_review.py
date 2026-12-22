"""Offline-reviewed WSGI factory. Import does no provisioning or network I/O.
Pass an explicit mapping. Empty/default configuration provides health only.
One process per volume. No broker, primary database, or trading hooks.
"""
import hashlib
import threading
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone,timedelta
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from futures_lab import evidence_service_r5 as V,evidence_store_r5 as S,capture_r5 as C,alert_r5 as E

COMMIT="3421144c12582095bb858c95a6af9a22cce80a3a"
WORKER="dcc777530a871c62570b49f04a7582dd85f93ca49827e70cd62ef11372627c93"
def observed():
    return datetime.now(timezone.utc)
def checked(settings,now):
    sc=S.run_scope(settings["run_id"],settings["session"],settings["start_utc"],settings["end_utc"],settings["source_commit"])
    E.require(sc["source_commit"]==COMMIT and settings["worker_sha256"]==WORKER,"WORKER_PIN")
    E.require(hashlib.sha256(Path(S.__file__).with_name("worker.py").read_bytes()).hexdigest()==WORKER,"WORKER_BYTES")
    start,end=E.timestamp(sc["start_utc"]),E.timestamp(sc["end_utc"])
    E.require(end-start<=timedelta(minutes=30),"WINDOW_LIMIT")
    directory=Path(settings["volume"])
    E.require(directory.is_absolute() and directory.is_dir() and directory.resolve()==directory and directory!=Path(directory.anchor),"VOLUME")
    ev=directory/("r5-evidence-"+sc["run_id"]+".sqlite")
    pub=directory/("r5-publication-"+sc["run_id"]+".sqlite")
    E.require(not ev.is_symlink() and not pub.is_symlink(),"SYMLINK")
    return sc,ev,pub

def prepare(settings,*,approved=False,clock=observed):
    E.require(approved is True,"PROVISION_LOCKED")
    sc,ev,pub=checked(settings,clock)
    E.require(clock()<E.timestamp(sc["start_utc"]) and not pub.exists(),"FRESH_ONLY")
    E.require(settings["mode"] in ("SYNTHETIC","AUTHORIZED_SANITIZED_PAPER"),"MODE")
    S.provision(ev,sc)
    with closing(S._db(ev,"rw")) as db,db:
        db.execute("INSERT INTO evidence_meta VALUES(?,?)",("review_binding",E.canonical([settings["mode"],settings["pinned_public_key"].hex()]).decode()))
    return ev

def identity(settings,clock):
    sc,ev,pub=checked(settings,clock)
    with closing(S._db(ev,"ro")) as db:
        S._identity(db,sc)
        E.require(S._meta(db,"review_binding")==[settings["mode"],settings["pinned_public_key"].hex()],"MODE_OR_KEY")
        status=S._meta(db,"status")
    return sc,ev,pub,status

def ready(settings,clock=observed):
    sc,ev,_,status=identity(settings,clock)
    with closing(S._db(ev,"ro")) as db:
        rows=db.execute("select root,last_hi from checkpoints where high=0 and closed=0").fetchall()
    now=clock()
    return (status=="ACTIVE" and now<E.timestamp(sc["start_utc"]) and
            {r for r,t in rows if 0<=(now-E.timestamp(t)).total_seconds()<=45}==set(S.ROOTS))

def reply(start,status,body):
    start(status,[("Content-Type","text/plain"),("Content-Length",str(len(body))),("Cache-Control","no-store")])
    return [body]

class App:
    def __init__(self,service=None,clock=observed):
        self.service=service
        self.clock=clock
        self.lock=threading.Lock()
    def __call__(self,env,start_response):
        if env.get("PATH_INFO")=="/healthz" and env.get("REQUEST_METHOD")=="GET":
            return reply(start_response,"200 OK",b"process up")
        if self.service is None:return reply(start_response,"503 Service Unavailable",b"inactive")
        now=self.clock()
        sc=self.service.source.sc
        begin,end=E.timestamp(sc["start_utc"]),E.timestamp(sc["end_utc"])
        path=env.get("PATH_INFO")
        if path==V.P.PATH:
            # Only the initial handshake is allowed during replacement warm-up.
            lead=600 if self.service.producer.writer is None else S.PRE_LEAD_S
            if not begin-timedelta(seconds=lead)<=now<=end+timedelta(seconds=S.MAX_GAP_S):
                return reply(start_response,"409 Conflict",b"outside window")
            if self.service.producer.writer is None and now>=begin:
                return reply(start_response,"409 Conflict",b"baseline unavailable")
        elif path==C.PATH:
            if not begin<=now<end:return reply(start_response,"409 Conflict",b"outside window")
        elif path==C.TIME_PATH:
            if not begin-timedelta(seconds=S.PRE_LEAD_S)<=now<=end+timedelta(seconds=S.MAX_GAP_S):
                return reply(start_response,"409 Conflict",b"outside window")
        elif path==C.SEAL_PATH:
            if not end<=now<=end+timedelta(minutes=15):
                return reply(start_response,"409 Conflict",b"outside window")
        else:return reply(start_response,"404 Not Found",b"unknown route")
        return self.service(env,start_response)
    def close(self):
        if self.service is not None:self.service.close()

def build(settings=None,*,approved=False,clock=observed):
    if settings is None or approved is not True:return App()
    mode=settings["mode"]
    E.require(mode in ("SYNTHETIC","AUTHORIZED_SANITIZED_PAPER"),"MODE")
    sc,ev,pub,status=identity(settings,clock)
    E.require(status in ("PREPARED","SEALED"),"INCOMPLETE_RUN")
    E.require((status=="SEALED" and pub.is_file()) or (status=="PREPARED" and clock()<E.timestamp(sc["start_utc"])),"START")
    signer=Ed25519PrivateKey.from_private_bytes(settings["signing_seed"])
    E.require(signer.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)==settings["pinned_public_key"],"KEY_PIN")
    write,read=settings["write_token"],settings["read_token"]
    E.require(all(type(t) is str and t.isascii() and t.isprintable() and not any(c.isspace() for c in t) and 32<=len(t)<=256 for t in [write,read]) and write!=read,"ROLE")
    service=V.EvidenceService(ev,pub,sc,mode,signer,WORKER,write,read,clock=clock,authorized_read_only=approved)
    return App(service,clock)

def finish(app,publisher_clock,*,producer_closure_verified=False):
    """Local operator only. Never exposed as a service endpoint."""
    E.require(app.service is not None and producer_closure_verified is True,"CLOSURE_REQUIRED")
    with app.lock:
        s=app.service.source
        E.require(app.clock()>=E.timestamp(s.sc["end_utc"]),"WINDOW_OPEN")
        s.finish()
        return s.signed_export(publisher_clock),s.signed_bounds()
