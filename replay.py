"""R5.1 two-stage synthetic recovery. No live inputs, settings or order routes."""
import hashlib,os,uuid,time,re,threading,secrets,sqlite3,json
from pathlib import Path
from contextlib import closing
from datetime import datetime,timezone,timedelta
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from lab import alert_r5 as E,capture_r5 as C,evidence_store_r5 as S,evidence_service_r5 as V

PREFIX="/r51/"
OLD="/r5/synthetic-replay/begin"
LEGACY="ddf6f9cd277931d2342ff7527d2b0c3f5c93eb8fb0765962966cd794189cd872"
PINS=['0db42f881857ee37f3e53576f248a85a141e49721d3f510f430776a1f0c6b7fe', 'cd43b08cfb65afb9b5ba31bcd3929d34b5f3a3ab15ad39cc948322155c84a07a']
UNTIL=datetime(2026,12,24,0,tzinfo=timezone.utc).timestamp()
PHASES=[["begin","MES1","MNQ1","checkpoint"],["resume","MES1","MNQ1","MES2","MNQ2","MES3","MNQ3","close"]]
def digest(s):return hashlib.sha256(s.encode("ascii")).hexdigest()

def generate(directory):
    uid=str(uuid.uuid4())
    day="2037-03-02"
    def at(sec):return datetime(2037,3,2,14,tzinfo=timezone.utc)+timedelta(seconds=sec)
    scope=S.run_scope(uid,day,at(0),at(10),"0"*40)
    store=S.provision(directory/("r5-evidence-"+uid+".sqlite"),scope)
    key=Ed25519PrivateKey.generate()
    writer=S.Writer(store,scope,E.sha(b"isolated R51"))
    try:
        for root in C.ROOTS:
            def add(sec,old,new):
                def stamp(x):return at(x),int((100+x)*1e9)
                writer.record(root,day,old,new,new,stamp(sec),stamp(sec+.001))
            s=dict(mode="PAPER_ONLY",real_trading=False,session=day,version="SYNTHETIC",contract="/"+root+"H37",decisions=[],pending={},positions={},trades={})
            add(-1,None,s)
            name="Synthetic test"
            d=dict(name=name,signal_id=E.digest([uid,root]),state="pending",side=1,entry=1,stop=0,target=2,score=1,at=at(1).isoformat(),time=at(0).isoformat(),reason="SYNTHETIC")
            a=dict(s,decisions=[d],pending={name:d})
            add(1,s,a)
            fill=dict(d,state="filled",at=at(2).isoformat(),filled_at=at(2).isoformat(),qty=1,fill=1)
            b=dict(s,decisions=[d,fill],positions={name:fill})
            add(2,a,b)
            exit_row=dict(fill,exit_reason="target",exit_decided_at=at(3).isoformat(),exit_at=at(3).isoformat(),exit=2,pnl=1)
            c=dict(s,decisions=[d,fill],trades={name:[exit_row]})
            add(3,b,c)
            add(11,c,c)
    finally:writer.close()
    clock=[at(4)]
    src=V.SeparateSource(store,directory/("r5-publication-"+uid+".sqlite"),scope,"SYNTHETIC",key,lambda:clock[0])
    pages={r+str(i):C.json_read(src.publish(src.reader(r,uid,day,i-1,1),r)) for r in C.ROOTS for i in (1,2,3)}
    clock[0]=at(12)
    src.finish()
    manifest=dict(public=key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex(),
                  source=src.signed_export(),seals={r:src.get_seal(r) for r in C.ROOTS},
                  hashes={k:E.digest(v) for k,v in pages.items()})
    return dict(manifest=manifest,pages=pages,bounds=src.terminal())

class Recovery:
    def __init__(self,volume,name,boot,pins=PINS,until=UNTIL):
        self.directory=volume/name
        self.db=self.directory/"state.sqlite"
        self.boot,self.pins,self.until=boot,pins,until
        self.lock=threading.Lock()
        if not self.directory.exists():
            self.directory.mkdir(mode=0o700)
            data=generate(self.directory)
            with closing(sqlite3.connect(self.db)) as d,d:
                d.execute("CREATE TABLE run(body BLOB,hash TEXT,phase INTEGER,boot TEXT,session TEXT,step INTEGER,deadline REAL,nonces TEXT)")
                d.execute("INSERT INTO run VALUES (?,?,0,'','',0,0,'[]')",(E.canonical(data),E.digest(data)))
        E.require(self.db.is_file(),"NO_SNAPSHOT")
        with closing(sqlite3.connect(self.db)) as d:
            raw,h=d.execute("SELECT body,hash FROM run").fetchone()
        self.data=C.json_read(raw)
        E.require(E.digest(self.data)==h,"DAMAGED")
        sc=self.data["bounds"]["scope"]
        E.require(S.terminal_bounds(self.directory/("r5-evidence-"+sc["run_id"]+".sqlite"),sc)==self.data["bounds"],"SOURCE_CHANGED")
        self.identity=E.digest(self.data["manifest"])

    def receive(self,op,token,session,nonce):
        if not re.fullmatch("[0-9a-f]{64}",token):return 403,{}
        pin=digest(token)
        idx=next((i for i,v in enumerate(self.pins) if secrets.compare_digest(pin,v)),None)
        if idx is None:return 403,{}
        if not all(re.fullmatch("[0-9a-f]{32}",x) for x in (session,nonce)):return 400,{}
        with self.lock,closing(sqlite3.connect(self.db.as_uri()+"?mode=rw",uri=True)) as d,d:
            d.execute("PRAGMA synchronous=FULL")
            d.execute("BEGIN IMMEDIATE")
            phase,boot,sid,step,deadline,used=d.execute("SELECT phase,boot,session,step,deadline,nonces FROM run").fetchone()
            now=time.time()
            if now>=self.until or idx<phase:return 410,{}
            if idx!=phase:return 409,{}
            if step==0:
                if idx==1 and (boot==self.boot or sid!=session):return 409,{}
                if now+120>self.until:return 410,{}
                deadline=now+120
            elif now>=deadline or boot!=self.boot:return 410,{}
            elif sid!=session:return 403,{}
            nonces=json.loads(used)
            if nonce in nonces or op!=PHASES[idx][step]:return 409,{}
            payload=self.data["manifest"] if op in ("begin","resume") else self.data["pages"].get(op,{})
            step+=1
            if step==len(PHASES[idx]):phase+=1;step=0
            d.execute("UPDATE run SET phase=?,boot=?,session=?,step=?,deadline=?,nonces=?",(phase,self.boot,session,step,deadline,json.dumps(nonces+[nonce])))
        return 200,dict(mode="SYNTHETIC",boot=self.boot,session=session,nonce=nonce,op=op,identity=self.identity,payload=payload)
