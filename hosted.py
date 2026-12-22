"""One manual, synthetic-only, self-HTTPS experiment. Never load live capture settings."""
from pathlib import Path
from datetime import datetime,timezone,timedelta
from urllib.parse import urlencode
from contextlib import closing
import hosted52 as H
from hosted52 import R,C,E,V
from final54 import BUNDLE
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat,PrivateFormat,NoEncryption
DAY="2037-03-02"
def at(sec):
    return datetime(2037,3,2,14,tzinfo=timezone.utc)+timedelta(seconds=sec)
def states(root,run):
    base=dict(mode="PAPER_ONLY",real_trading=False,session=DAY,version="SYNTHETIC",contract="/"+root+"H37",decisions=[],pending={},positions={},trades={})
    name=E.engine.STRATEGIES[0]
    d=dict(name=name,signal_id=E.digest([run,root]),state="pending",side=1,entry=1,stop=0,target=2,score=1,at=at(1).isoformat(),time=at(0).isoformat(),reason="SYNTHETIC")
    fill=dict(d,state="filled",at=at(2).isoformat(),filled_at=at(2).isoformat(),qty=1,fill=1)
    ex=dict(fill,exit_reason="target",exit_decided_at=at(3).isoformat(),exit_at=at(3).isoformat(),exit=2,pnl=1)
    return [None,base,dict(base,decisions=[d],pending={name:d}),dict(base,decisions=[d,fill],positions={name:fill}),dict(base,decisions=[d,fill],trades={name:[ex]})]

import os,sys,io,secrets,uuid,tempfile,shutil,json,time,threading,hmac,resource
import http.client,types
from futures_lab import evidence_producer_r5 as P
now=time.monotonic
marker=Path('/var/data/r555-one-shot-v1')
limit=0
expected=None
lock=threading.Lock()
inactive=H.launch({})
# Fixed labels only. Never print request values, authorization, body or errors.
# Bound repeated denial logs even for requests outside the active slot.
reported=set()
# No experiment thread is created by an import or run in the master.
owner = None
parent = None
deadline = 0.0
runner = None
stopped = threading.Event()
lifecycle = threading.Lock()
inherited = False


def after_fork():
    global owner, parent, runner, deadline, stopped, lifecycle, inherited
    global expected, limit, lock, reported
    # A child of an already bound worker must never receive its slot or rearm.
    inherited = inherited or owner is not None
    owner = parent = runner = expected = None
    deadline = limit = 0
    stopped = threading.Event()
    lifecycle = threading.Lock()
    lock = threading.Lock()
    reported = set()


os.register_at_fork(after_in_child=after_fork)


def owns():
    return (not inherited and owner == os.getpid() and parent == os.getppid()
            and not stopped.is_set())


def bind_worker(master, pid, expires):
    global owner, parent, runner, deadline
    with lifecycle:
        if (inherited or stopped.is_set() or owner is not None or pid != os.getpid()
                or master != os.getppid() or master == pid
                or not 0 < expires - now() <= 600 or not safe()):
            return False
        owner, parent, deadline = pid, master, expires
        runner = threading.Thread(target=wait_for_start, name="r553-worker", daemon=True)
        print("R553_OWNER", master, pid, flush=True)
        runner.start()
        return True


def shutdown():
    global expected, limit
    stopped.set()
    if runner and runner is not threading.current_thread():
        runner.join(timeout=3)
    with lock:
        expected = None
        limit = 0


def validation(env,slot):
    if not owns():return 'OWNER'
    if slot is None:return 'NO_SLOT'
    if now()>=limit:return 'EXPIRED'
    _,token,raw=slot
    host=env.get('HTTP_HOST')
    if host!=H.HOST:
        if not host:return 'HOST_MISSING'
        if host.lower()==H.HOST:return 'HOST_CASE'
        if host.lower()==H.HOST+':443':return 'HOST_PORT'
        if host.lower()==H.HOST+'.':return 'HOST_DOT'
        return 'HOST_OTHER'
    if env.get('REQUEST_METHOD')!='POST':return 'METHOD'
    # Only the server-provided scheme counts. A header cannot upgrade HTTP.
    scheme=env.get('wsgi.url_scheme')
    proto=env.get('HTTP_X_FORWARDED_PROTO')
    if scheme!='https':
        if proto=='https':return 'SCHEME_WITH_HTTPS_HEADER'
        return 'SCHEME'
    if 'HTTP_X_FORWARDED_PROTO' in env and proto!='https':return 'PROTO'
    if env.get('HTTP_TRANSFER_ENCODING'):return 'TRANSFER'
    if env.get('QUERY_STRING'):return 'QUERY'
    if env.get('CONTENT_TYPE')!='application/json':return 'TYPE'
    if env.get('CONTENT_LENGTH')!=str(len(raw)):return 'LENGTH'
    auth=env.get('HTTP_AUTHORIZATION')
    if not isinstance(auth,str) or not auth.isascii() or not hmac.compare_digest(auth,'Bearer '+token):
        return 'AUTH'
    try:
        data=env['wsgi.input'].read(len(raw))
    except Exception:
        return 'READ'
    if type(data) is not bytes or not hmac.compare_digest(raw,data):return 'BODY'
    if not owns() or now()>=limit:return 'EXPIRED_READ'
    return None

def app(env,start):
    global expected
    if env.get('PATH_INFO')!=P.PATH:return inactive(env,start)
    with lock:
        slot=expected
        try:
            reason=validation(env,slot)
        except Exception:
            reason='INVALID'
        if reason:
            if reason not in reported:
                reported.add(reason)
                print('R553_DENY',reason,flush=True)
            return R.reply(start,'403 Forbidden',b'denied')
        g,_,raw=slot
        expected=None
        return g(dict(env,**{'wsgi.input':io.BytesIO(raw)}),start)

def transport(mode,token,base,log):
    class Conn(base):
        def connect(self):
            log['connections']+=1
            super().connect()
        def request(self,m,path,*args,**kw):
            E.require(owns() and now()<limit,'TIME')
            if m=='GET':
                E.require(path=='/healthz' and not kw['headers'].get('Authorization') and log['gets']<6,'PROBE')
                if mode=='fault' and not log['injected']:
                    log['injected']=True
                    time.sleep(.15)
                    raise TimeoutError('SIMULATED_BEFORE_SEND')
                log['gets']+=1
            else:
                E.require(m=='POST' and path==P.PATH and log['posts']<13,'POST')
                log['posts']+=1
            return super().request(m,path,*args,**kw)
    # Private copy of the tested function's globals. Never patch the web server.
    f=P.https_exchange
    client=types.SimpleNamespace(HTTPSConnection=Conn)
    fn=types.FunctionType(f.__code__,dict(f.__globals__,http=types.SimpleNamespace(client=client)))
    send=fn('https://'+H.HOST,H.HOST,token)
    log['reuse_available']=[]
    cells=dict(zip(send.__code__.co_freevars,send.__closure__))
    send.available=lambda:cells['conn'].cell_contents is not None
    return send

def arm(directory,mode,base,pause):
    global expected
    log=dict(pid=os.getpid(),mode=mode,connections=0,posts=0,gets=0,injected=False,post_ms=[],probe_ms=[])
    directory.mkdir(mode=0o700)
    key=R.Ed25519PrivateKey.generate()
    seed=key.private_bytes(Encoding.Raw,PrivateFormat.Raw,NoEncryption())
    run=str(uuid.uuid4())
    public=key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
    sc=R.S.run_scope(run,DAY,at(0),at(10),R.COMMIT)
    cfg=dict(sc,mode="SYNTHETIC",worker_sha256=R.WORKER,volume=str(directory),automatic=True,
             write_token=secrets.token_hex(32),read_token=secrets.token_hex(32),signing_seed=seed,pinned_public_key=public)
    tick=[-2]
    clock=lambda:at(tick[0])
    R.prepare(cfg,approved=True,clock=clock)
    g=H.Gateway(cfg,clock)
    token=cfg['write_token']
    client=transport(mode,token,base,log)
    def exchange(body):
        global expected
        raw=E.canonical(body)
        E.require(owns() and len(raw)<=16384 and now()<limit,'BOUND')
        with lock:
            E.require(owns() and expected is None,'ORDER')
            expected=g,token,raw
        t=now()
        try:
            result=client(body)
            E.require(expected is None,'CONSUMPTION')
            log['post_ms'].append(round(1000*(now()-t),3))
            return result
        finally:
            with lock:expected=None
    try:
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
        writer=V.P.RemoteWriter(exchange,sc,R.WORKER,automatic=True)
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
            for i in (1,2,3):
                pause(mode,client,log)
                feed(r,st[i],st[i+1],i)
            pages[r]=call(C.PATH,root=r,run=run,session=DAY,after=0,limit=50)
            E.require(wr.receive(E.canonical(pages[r]),r,display)['cursor']==3,"CURSOR")
        E.require(len(shown)==6,"DISPLAYS")
        tick[0]=11
        for r in C.ROOTS:
            last=states(r,run)[-1]
            feed(r,last,last,11)
        g.final.job.join(10)
        E.require(g.final.complete,'FINAL')
        with closing(R.S._db(src.evidence_path,'ro')) as db:
            record=C.checked(R.S._meta(db,BUNDLE),src.pub)
        C.checked(record['bounds'],src.pub)
        C.checked(record['source'],src.pub)
        C.checked(record['confirmation'],src.pub)
        wr=receiver()
        shown.clear()
        for r in C.ROOTS:
            wr.receive(E.canonical(pages[r]),r,display)
            seal=call(C.SEAL_PATH,root=r,run=run,session=DAY)
            E.require(record['seals'][r]==seal,'SEAL')
            wr.finalize(r,seal)
        E.require(not shown,'DUPLICATE')
        data,diag=wr.export()
        ids=[]
        for stream in data["streams"]:
            root=stream["root"]
            events=[e for e in stream["events"] if e["accepted"]]
            E.require(stream["receipt_log_complete"] and stream["cursor"]==3 and diag[root]["deduplicated_replays"]==3,"COVERAGE")
            E.require([x["sequence"] for x in events]==[1,2,3] and all(x["display_count"]==1 for x in events),"DISPLAY")
            ids.extend(x["event_id"] for x in events)
        E.require(len(set(ids))==6,"IDS")
        E.require(log['posts']==13 and now()<limit,'COUNT_OR_TIMEOUT')
        # Successful responses that closed the connection and failed probes
        # both leave no reusable socket. Distinguish completion from performance.
        log.update(unique=6,suppressed=6,seals=2,run=run)
        return log
    finally:
        client.close()
        g.close()

def spacing(mode,client,log):
    t=now()
    time.sleep(.8)
    if mode!='control':
        before=now()
        client.idle()
        log['reuse_available'].append(client.available())
        log.setdefault('probe_codes', []).append(client.probe_code)
        log['probe_ms'].append(round((now()-before)*1000,3))
    time.sleep(max(0,1.2-(now()-t)))

def run(folder,base,pause):
    global limit
    E.require(owns() and not limit,'OWNER')
    t=now()
    cpu=time.process_time()
    limit=t+60
    try:
        for mode in ('control','warm','fault'):
            E.require(owns() and now()<limit,'TIME')
            log=arm(folder/mode,mode,base,pause)
            log.update(cpu_seconds=round(time.process_time()-cpu,4),elapsed=round(now()-t,3),rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                bytes=sum(p.stat().st_size for p in folder.rglob('*') if p.is_file()))
            print('R553_ARM',json.dumps(log),flush=True)
            E.require(log['rss_kib']<262144 and log['bytes']<8388608,'RESOURCE')
            if mode=='warm':E.require(log['gets']==6 and all(log['reuse_available']) and log['connections']==1,'NO_REUSE_TEST')
            if mode=='fault':E.require(log['injected'] and log['gets']==5 and log['connections']==2 and log['reuse_available']==[False]+[True]*5,'FAULT_NOT_EXERCISED')
    finally:
        limit=0

def safe():
    return (os.getenv('QD_R52_ENABLE','0')=='0' and os.getenv('RENDER_SERVICE_NAME')=='qd-r5-synthetic-agcy'
        and not any(os.getenv(k) for k in ('QD_R52_READ_TOKEN','QD_R52_WRITE_TOKEN','QD_R52_SIGNING_SEED','QD_FUTURES_R5_EVIDENCE_WRITE_TOKEN'))
        and os.getenv('QD_FUTURES_R5_EVIDENCE_CAPTURE','0')=='0' and not marker.exists()
        and shutil.disk_usage(marker.parent).free>=512*1024**2
        and any(l.split()[4]==str(marker.parent) for l in Path('/proc/self/mountinfo').read_text().splitlines()))

def wait_for_start():
    try:
        if not owns() or not safe():return
        signal=Path('/tmp')/('r555-start-'+secrets.token_hex(12))
        print('R553_WAITING',os.getpid(),signal.name,flush=True)
        while owns() and now()<deadline:
            if signal.is_file() and not signal.is_symlink():
                E.require(signal.stat().st_size==0 and safe() and owns() and now()<deadline,'GUARD')
                marker.mkdir(mode=0o700)
                signal.unlink()
                E.require(owns() and now()<deadline,'OWNER')
                print('R553_START',os.getpid(),flush=True)
                with tempfile.TemporaryDirectory(dir=marker) as d:
                    run(Path(d),http.client.HTTPSConnection,spacing)
                print('R553_COMPLETE',flush=True)
                return
            if stopped.wait(min(1,max(0,deadline-now()))):return
        print('R553_EXPIRED',flush=True)
    except Exception as e:
        print('R553_STOP',type(e).__name__,flush=True)

if __name__=='__main__':
    for path,code in [('/healthz','200'),(P.PATH,'403'),(C.PATH,'503'),('/orders','503')]:
        codes=[]
        app(dict(PATH_INFO=path,REQUEST_METHOD='GET'),lambda s,h:codes.append(s[:3]))
        E.require(codes==[code],'BUILD')
    print('R553_DISABLED_PASS')
