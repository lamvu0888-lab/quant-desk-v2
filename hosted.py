"""One synthetic round trip per service boot. No external data or broker code."""
import io, json, os, re, secrets, threading, time, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, ProxyHandler, build_opener
from urllib.error import HTTPError
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from lab import alert_r5 as E, capture_r5 as C, evidence_store_r5 as S
from lab import evidence_service_r5 as V, evidence_producer_r5 as P

def response(start,status,body):
    start(status,[("Content-Type","application/json"),("Cache-Control","no-store"),("Content-Length",str(len(body)))])
    return [body]

import replay
class Lab:
    def __init__(self):
        self.window=None
        self.service=None
        self.report={"mode":"SYNTHETIC","result":"STARTING"}
        self.nonce=secrets.token_hex(16)
        self.stage="startup"

    def __call__(self,env,start):
        path=env.get("PATH_INFO","")
        if path and not path.startswith("/"):path="/"+path
        if path.endswith("/") and len(path)>1:path=path.rstrip("/")
        env=dict(env,PATH_INFO=path)
        if env.get("REQUEST_METHOD")=="GET" and path in ("/healthz","/status"):
            body={"mode":"SYNTHETIC","boot":self.nonce} if path=="/healthz" else self.report
            return response(start,"200 OK",E.canonical(body))
        if path.startswith(replay.PREFIX):
            window=self.window
            if window is None:return response(start,"503 Service Unavailable",b"{}")
            code,body=window.handle(env)
            from http import HTTPStatus
            return response(start,str(code)+" "+HTTPStatus(code).phrase,E.canonical(body))
        service=self.service
        if self.stage not in ("startup","complete") and path!="/":
            print("R5_ROUTE",self.stage,"attached",service is not None,"known",path in (P.PATH,C.PATH,C.SEAL_PATH),"path_size",len(path),"pid",os.getpid(),flush=True)
        if service is None or path not in (P.PATH,C.PATH,C.SEAL_PATH):
            return response(start,"404 Not Found",b"{}")
        if env.get("wsgi.url_scheme")!="https" and env.get("HTTP_X_FORWARDED_PROTO")!="https":
            return response(start,"403 Forbidden",b"{}")
        # The HTTPS client verifies Render's certificate. Roles checked independently.
        return service(dict(env,**{"wsgi.url_scheme":"https"}),start)

    def exercise(self,volume,exchange):
        self.stage="storage"
        uid=str(uuid.uuid4())
        run=volume/uid
        run.mkdir(mode=0o700)
        day="2037-03-02"
        t=datetime(2037,3,2,14,0,tzinfo=timezone.utc)
        def at(s):return t+timedelta(seconds=s)
        sc=S.run_scope(uid,day,at(0),at(10),"0"*40)
        worker=E.sha(b"synthetic-fixture")
        store=S.provision(run/("r5-evidence-"+uid+".sqlite"),sc)
        pub=run/("r5-publication-"+uid+".sqlite")
        signer=Ed25519PrivateKey.generate()
        read,write=secrets.token_hex(32),secrets.token_hex(32)
        clock=[at(2)]
        service=V.EvidenceService(store,pub,sc,"SYNTHETIC",signer,worker,write,read,clock=lambda:clock[0])
        self.service=service
        print("R5_SESSION_ATTACHED",os.getpid(),flush=True)
        try:
            self.stage="role_checks"
            for path,token,obj in [(P.PATH,read,{}),(C.PATH,write,None),(C.PATH,None,None)]:
                code=exchange(path,token,obj)[0]
                print("R5_ROLE_RESULT",code,flush=True)
                E.require(code==403,"ACCESS")
            def send(path,token,obj=None):
                status,body=exchange(path,token,obj)
                if status!=200:print("R5_TRANSPORT_STATUS",status,flush=True)
                E.require(status==200,"TRANSPORT")
                return body
            self.stage="producer"
            producer=P.RemoteWriter(lambda obj:C.json_read(send(P.PATH,write,obj)),sc,worker)
            states={}
            def record(root,sec,old,new):
                def stamp(x):return (at(x),int((100+x)*1e9))
                return producer.record(root,day,old,new,new,stamp(sec),stamp(sec+.001))
            for root in C.ROOTS:
                s=dict(mode="PAPER_ONLY",real_trading=False,session=day,version="SYNTHETIC",contract="/"+root+"H37",decisions=[],pending={},positions={},trades={})
                record(root,-1,None,s)
                states[root]=s
            for root in C.ROOTS:
                old=states[root]
                name="Synthetic test"
                decision=dict(name=name,signal_id=E.digest([uid,root]),state="pending",side=1,entry=1,stop=0,target=2,score=1,at=at(1).isoformat(),time=t.isoformat(),reason="SYNTHETIC")
                new=dict(old,decisions=[decision],pending={name:decision})
                record(root,1,old,new)
                states[root]=new
            self.stage="signed_receipts"
            def receiver():
                return C.Receiver(run/"receiver.sqlite",sc,"SYNTHETIC",signer.public_key(),wall=lambda:clock[0])
            shown=[];frames={};seals={}
            def display(text,stale):
                raw=text.encode("utf-8")
                shown.append(raw)
                return raw
            for root in C.ROOTS:
                q=dict(root=root,run=uid,session=day,after=0,limit=10)
                for _ in range(2):
                    raw=send(C.PATH+"?"+urlencode(q),read)
                    frames.setdefault(root,C.json_read(raw))
                    result=receiver().receive(raw,root,display)
                    E.require(result["cursor"]==1,"SEQUENCE")
            self.stage="sealing"
            for root in C.ROOTS:
                closed=record(root,11,states[root],states[root])
            E.require(closed,"UNCLOSED")
            clock[0]=at(12)
            service.source.finish()
            for root in C.ROOTS:
                q=dict(root=root,run=uid,session=day)
                seals[root]=C.json_read(send(C.SEAL_PATH+"?"+urlencode(q),read))
                receiver().finalize(root,seals[root])
            signed_source=service.source.signed_export()
            src=C.checked(signed_source,signer.public_key())
            bounds=C.checked(service.source.signed_bounds(),signer.public_key())
            win,diag=receiver().export()
            E.require(len(shown)==2,"DISPLAY_COUNT")
            for i,root in enumerate(C.ROOTS):
                a,b=src["streams"][i],win["streams"][i]
                E.require(a["sealed"] and a["watermark"]==1 and b["receipt_log_complete"] and len(b["events"])==2,"INCOMPLETE")
                e=a["events"][0]
                E.require(e["event_id"]==bounds["roots"][root][0]["event_id"] and e["content_sha256"]==E.sha(shown[i]),"MISMATCH")
                E.require(all(all(r[k]==e[k] for k in ("sequence","event_id","payload_sha256","content_sha256")) for r in b["events"]),"REPLAY")
                E.require(diag[root]["deduplicated_replays"]==1 and sum(r["display_count"] for r in b["events"])==1,"DUPLICATE")
        finally:
            self.service=None
            service.close()
        self.stage="reopen"
        E.require(S.terminal_bounds(store,sc)==bounds,"REOPEN")
        report=dict(result="PASS",mode="SYNTHETIC",symbols=list(C.ROOTS),matched=2,replays=2,duplicate_displays=0,
                    rejected_role_checks=3,sealed_reopen=True,receiver="hosted simulation",real_latency_measured=False)
        self.stage="replay_test"
        args=(volume,signer,frames,signed_source,seals)
        probe=secrets.token_hex(32)
        self.window=replay.Window(*args,pin=replay.digest(probe),until=time.time()+300)
        sid=secrets.token_hex(16)
        def call(op,auth,expected):
            nonce=secrets.token_hex(16)
            headers={"X-Replay-Nonce":nonce,"X-Replay-Session":sid}
            code,raw=exchange(replay.PREFIX+op,auth,None,headers)
            E.require(code==expected,"REPLAY_HTTP")
            if expected==200:
                body=C.checked(C.json_read(raw),signer.public_key())
                E.require(body["nonce"]==nonce and body["session"]==sid and body["op"]==op,"REPLAY_RESPONSE")
                if op in frames:E.require(body["payload"]==frames[op],"FRAME_MISMATCH")
        try:
            call("begin",None,403)
            for op in ("begin","MES","MNQ","MES","MNQ","close"):call(op,probe,200)
            call("MES",probe,410)
        finally:self.window=None
        self.window=replay.Window(*args)
        report.update(replay_probe="PASS",windows_window_seconds=120,windows_result="UNVERIFIED")
        (run/"summary.json").write_bytes(E.canonical(report))
        return report

    def boot(self):
        try:
            self.stage="disk_mount"
            volume=Path("/var/data")
            E.require(volume.is_dir() and (volume.is_mount() or any(line.split()[4]==str(volume) for line in Path("/proc/self/mountinfo").read_text().splitlines())),"MOUNT")
            self.stage="https_ready"
            host=os.environ["RENDER_EXTERNAL_HOSTNAME"]
            E.require(re.fullmatch(r"qd-r5-synthetic[a-z0-9-]*[.]onrender[.]com",host),"HOST")
            def exchange(path,token,obj,headers=None):
                req=Request("https://"+host+path,data=E.canonical(obj) if obj is not None else None,headers={"Content-Type":"application/json",**(headers or {})})
                if token:req.add_unredirected_header("Authorization","Bearer "+token)
                try:
                    with build_opener(ProxyHandler({}),P.NoRedirect()).open(req,timeout=8) as r:
                        return r.status,r.read(C.MAX_CAPTURE_BYTES+1)
                except HTTPError as e:
                    e.close()
                    return e.code,b""
            consecutive=0
            for _ in range(36):
                try:
                    E.require(C.json_read(exchange("/healthz",None,None)[1])["boot"]==self.nonce,"BOOT")
                    consecutive+=1
                    if consecutive>=3:break
                except Exception:consecutive=0
                time.sleep(4)
            else:raise ValueError("UNREADY")
            self.report=dict(self.exercise(volume,exchange),transport="self HTTPS",mounted=True)
        except Exception as exc:
            self.report=dict(mode="SYNTHETIC",result="FAIL",stage=self.stage,error_type=type(exc).__name__)
        self.stage="complete"
        print("R5_REHEARSAL",json.dumps(self.report,sort_keys=True),flush=True)

def offline(check=None):
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        lab=Lab()
        def call(path,token,obj,headers=None):
            data=E.canonical(obj) if obj is not None else b""
            parts=urlsplit(path)
            env={"PATH_INFO":parts.path,"REQUEST_METHOD":"POST" if obj is not None else "GET",
                 "QUERY_STRING":parts.query,"wsgi.url_scheme":"https","wsgi.input":io.BytesIO(data),
                 "CONTENT_TYPE":"application/json","CONTENT_LENGTH":str(len(data))}
            for k,v in (headers or {}).items():env["HTTP_"+k.upper().replace("-","_")]=v
            if token:env["HTTP_AUTHORIZATION"]="Bearer "+token
            replies=[]
            body=b"".join(lab(env,lambda status,headers:replies.append(int(status.split()[0]))))
            return replies[0],body
        result=lab.exercise(Path(d),call)
        E.require(call(P.PATH,None,{})[0]==404,"CLOSED")
        if check:check(lab,call,Path(d))
        print("OFFLINE",result)
_lab=Lab()
_once=threading.Lock()
_started=False
def app(environ,start_response):
    global _started
    if not _started and os.environ.get("RENDER")=="true" and environ.get("PATH_INFO")=="/healthz":
        with _once:
            if not _started:
                _started=True
                _lab.nonce=secrets.token_hex(16)
                threading.Thread(target=_lab.boot,daemon=True).start()
    return _lab(environ,start_response)
if __name__=="__main__":offline()
