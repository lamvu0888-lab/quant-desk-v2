"""One bounded synthetic drill. No public data, activation or producer endpoint."""
from pathlib import Path
from datetime import datetime,timezone,timedelta
from urllib.parse import urlencode
from contextlib import closing
import os,sys,io,secrets,subprocess,uuid,tempfile,shutil,json,zlib,base64
import hosted52 as H
from hosted52 import R,C,E,V
from final54 import BUNDLE,ACK
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat,PrivateFormat,NoEncryption

# Public interface always uses the disabled gateway.
app=H.launch({})
DAY="2037-03-02"
def at(sec):
    return datetime(2037,3,2,14,tzinfo=timezone.utc)+timedelta(seconds=sec)
def save(p,item):
    with p.open('xb') as f:
        f.write(E.canonical(item))
        f.flush()
        os.fsync(f.fileno())
def load(p):
    return C.json_read(p.read_bytes())
def states(root,run):
    base=dict(mode="PAPER_ONLY",real_trading=False,session=DAY,version="SYNTHETIC",contract="/"+root+"H37",decisions=[],pending={},positions={},trades={})
    name=E.engine.STRATEGIES[0]
    d=dict(name=name,signal_id=E.digest([run,root]),state="pending",side=1,entry=1,stop=0,target=2,score=1,at=at(1).isoformat(),time=at(0).isoformat(),reason="SYNTHETIC")
    fill=dict(d,state="filled",at=at(2).isoformat(),filled_at=at(2).isoformat(),qty=1,fill=1)
    ex=dict(fill,exit_reason="target",exit_decided_at=at(3).isoformat(),exit_at=at(3).isoformat(),exit=2,pnl=1)
    return [None,base,dict(base,decisions=[d],pending={name:d}),dict(base,decisions=[d,fill],positions={name:fill}),dict(base,decisions=[d,fill],trades={name:[ex]})]

def drill(directory):
    boot=uuid.uuid4().hex
    fresh=not directory.exists()
    if fresh:
        directory.mkdir(mode=0o700)
        key=R.Ed25519PrivateKey.generate()
        seed=key.private_bytes(Encoding.Raw,PrivateFormat.Raw,NoEncryption())
        run=str(uuid.uuid4())
        save(directory/"seed",dict(seed=seed.hex(),run=run,boot=boot))
    else:
        E.require(directory.is_dir() and not directory.is_symlink(),"DIR")
        if (directory/"done").exists():
            print("R54_ALREADY_CLOSED",flush=True)
            return
        saved=load(directory/"seed")
        run=saved['run']
        key=R.Ed25519PrivateKey.from_private_bytes(bytes.fromhex(saved["seed"]))
        seed=bytes.fromhex(saved["seed"])
    public=key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
    sc=R.S.run_scope(run,DAY,at(0),at(10),R.COMMIT)
    cfg=dict(sc,mode="SYNTHETIC",worker_sha256=R.WORKER,volume=str(directory),automatic=True,
             write_token=secrets.token_hex(32),read_token=secrets.token_hex(32),signing_seed=seed,pinned_public_key=public)
    tick=[-2 if fresh else 12]
    clock=lambda:at(tick[0])
    if fresh:R.prepare(cfg,approved=True,clock=clock)
    else:
        E.require((directory/"interrupted").is_file() and saved["boot"]!=boot,"RECOVERY_ONLY")
        _,ev,pub,status=R.identity(cfg,clock)
        E.require(status=="SEALED","TERMINAL")
        with closing(R.S._db(ev,"ro")) as db:
            C.checked(R.S._meta(db,ACK),key.public_key())
            E.require(not db.execute("select 1 from evidence_meta where name=?",(BUNDLE,)).fetchone(),"EARLY")
        with closing(R.S._db(pub,"ro")) as db:
            E.require(db.execute("select name from capture_meta where name like 'seal:%'").fetchall()==[("seal:MES",)],"PARTIAL")
        print("R54_RESTART",run,boot,"MES_ONLY_CONFIRMED",flush=True)
    g=H.Gateway(cfg,clock)
    src=g.inner.service.source
    def call(path,body=None,**params):
        raw=E.canonical(body) if body else b""
        env=dict(PATH_INFO=path,HTTP_HOST=H.HOST,REQUEST_METHOD="POST" if body else "GET",
                 HTTP_AUTHORIZATION="Bearer "+cfg["write_token" if body else "read_token"],
                 CONTENT_TYPE="application/json",CONTENT_LENGTH=str(len(raw)),QUERY_STRING=urlencode(params),
                 **{"wsgi.url_scheme":"https","wsgi.input":io.BytesIO(raw)})
        codes=[]
        data=b"".join(g(env,lambda code,headers:codes.append(code)))
        E.require(codes==["200 OK"],"GATEWAY")
        return C.json_read(data)
    def receiver():
        return C.Receiver(directory/"receiver.sqlite",sc,"SYNTHETIC",key.public_key(),wall=clock)
    shown=[]
    def display(text,stale):
        shown.append(E.sha(text.encode()))
        return text.encode()
    if fresh:
        writer=V.P.RemoteWriter(lambda b:call(V.P.PATH,b),sc,R.WORKER,automatic=True)
        def feed(root,before,after,sec):
            def stamp(x):return at(x),int((100+x)*1e9)
            return writer.record(root,DAY,before,after,after,stamp(sec),stamp(sec+.001))
        pages={}
        tick[0]=-.5
        for r in C.ROOTS:feed(r,None,states(r,run)[1],-1)
        E.require(C.checked(call('/r52/ready'),src.pub)['ready'],"READY")
        tick[0]=4
        wr=receiver()
        for r in C.ROOTS:
            st=states(r,run)
            for i in (1,2,3):feed(r,st[i],st[i+1],i)
            pages[r]=call(C.PATH,root=r,run=run,session=DAY,after=0,limit=50)
            E.require(wr.receive(E.canonical(pages[r]),r,display)['cursor']==3,"CURSOR")
        E.require(len(shown)==6,"DISPLAYS")
        save(directory/"pages",dict(pages=pages,shown=shown))
        # End an independent read-only monitor before post-window confirmation.
        code="""import sqlite3,sys,time
d=sqlite3.connect(sys.argv[1]+'?mode=ro',uri=True)
print(d.execute('select count(*) from source_events').fetchone()[0],flush=True)
time.sleep(30)"""
        with subprocess.Popen([sys.executable,"-I","-B","-c",code,src.path.as_uri()],stdout=subprocess.PIPE,env={}) as p:
            try:E.require(p.stdout.readline().strip()==b'6','OBSERVER')
            finally:p.terminate()
            E.require(p.wait(4)==-15,"OBSERVER_EXIT")
        print("R54_MONITOR_STOPPED",run,boot,"MES=3 MNQ=3",flush=True)
        archive=src.archive_full_and_seal
        def interrupt(root):
            E.require(root=="MES","FIRST_ROOT")
            archive(root)
            save(directory/"interrupted",src.get_seal(root))
            print("R54_INTERRUPT_AFTER_MES",run,boot,flush=True)
            os._exit(73)
        src.archive_full_and_seal=interrupt
        tick[0]=11
        for r in C.ROOTS:
            last=states(r,run)[-1]
            feed(r,last,last,11)
        g.final.job.join(10)
        raise ValueError("NO_EXIT")
    g.final.job.join(12)
    E.require(g.final.complete,"INCOMPLETE")
    with closing(R.S._db(ev,"ro")) as db:bundle=R.S._meta(db,BUNDLE)
    record=C.checked(bundle,src.pub)
    proof=C.checked(record["confirmation"],src.pub)
    pages=load(directory/"pages")
    wr=receiver()
    for r in C.ROOTS:
        E.require(wr.cursor(r)==3,"RESUME")
        wr.receive(E.canonical(pages["pages"][r]),r,display)
        seal=call(C.SEAL_PATH,root=r,run=run,session=DAY)
        E.require(record["seals"][r]==seal,"SEAL")
        wr.finalize(r,seal)
    E.require(not shown and record["seals"]["MES"]==load(directory/"interrupted"),"REPLAY")
    data,diag=wr.export()
    ids=[]
    for stream in data["streams"]:
        root=stream["root"]
        events=[e for e in stream["events"] if e["accepted"]]
        E.require(stream["receipt_log_complete"] and stream["cursor"]==3 and diag[root]["deduplicated_replays"]==3,"COVERAGE")
        E.require([x["sequence"] for x in events]==[1,2,3] and all(x["display_count"]==1 for x in events),"DISPLAY")
        ids.extend(x["event_id"] for x in events)
    E.require(len(set(ids))==6,"IDS")
    output=dict(public=public.hex(),bundle=bundle,**pages)
    raw=E.canonical(output)
    save(directory/"done",dict(run=run,digest=E.sha(raw)))
    g.close()
    (directory/"seed").unlink()
    print("R54_PASS",run,"boots",saved["boot"],boot,"ack",proof["digest"],"ids",E.digest(ids),"displays=6 suppressed=6 missing=0 duplicate_displays=0",flush=True)
    encoded=base64.b64encode(zlib.compress(raw)).decode()
    pieces=[encoded[i:i+700] for i in range(0,len(encoded),700)]
    for i,part in enumerate(pieces):print("R54_FIXTURE",run,i,len(pieces),part,flush=True)
    print("R54_DIGEST",run,E.sha(raw),flush=True)

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        for expected in (73,0):
            proc=subprocess.run([sys.executable,"-B","-c","import hosted,sys;hosted.drill(hosted.Path(sys.argv[1]))",tmp+"/mock"],
                env={"QD54_LOCAL_ONLY":"1"},capture_output=True,timeout=20)
            E.require(proc.returncode==expected and (expected==73 or b"R54_PASS" in proc.stdout),"BUILD_TEST")
    print("R54_BUILD_PASS")
elif os.getenv("QD54_LOCAL_ONLY")!="1":
    try:
        root=Path("/var/data")
        E.require(os.getenv("QD_R52_ENABLE","0")=="0" and os.getenv("RENDER_SERVICE_NAME")=="qd-r5-synthetic-agcy","DISABLED")
        E.require(datetime.now(timezone.utc)<datetime(2026,12,22,12,0,tzinfo=timezone.utc),"EXPIRED")
        E.require(root.is_mount() or any(l.split()[4]==str(root) for l in Path('/proc/self/mountinfo').read_text().splitlines()),"MOUNT")
        drill(root/"r54-interruption-20261222-a")
    except Exception as exc:
        print("R54_INCOMPLETE",type(exc).__name__,flush=True)
