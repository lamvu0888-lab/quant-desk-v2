"""R5.1 sealed synthetic recovery only. No broker, live data or restart endpoint."""
import os,sys,secrets,time,threading,json,tempfile
from pathlib import Path
from http import HTTPStatus
import replay,receiver51
from lab import alert_r5 as E,capture_r5 as C
def reply(start,status,obj):
    raw=E.canonical(obj)
    start(str(status)+" "+HTTPStatus(status).phrase,[("Content-Type","application/json"),("Cache-Control","no-store"),("Content-Length",str(len(raw)))])
    return [raw]

class Lab:
    def __init__(self,volume):
        self.boot=secrets.token_hex(16)
        self.volume=volume
        self.win=replay.Recovery(volume,"r51-windows",self.boot)
        self.report=dict(mode="SYNTHETIC",boot=self.boot,windows="UNVERIFIED",test="R5.1",windows_manifest=self.win.identity)
    def handle(self,env):
        path=env.get("PATH_INFO","")
        if env.get("REQUEST_METHOD")!="GET":return 405,{}
        if path in ("/healthz","/status"):return 200,self.report
        if env.get("wsgi.url_scheme")!="https" and env.get("HTTP_X_FORWARDED_PROTO")!="https":return 403,{}
        if env.get("QUERY_STRING") or env.get("CONTENT_LENGTH","") not in ("","0"):return 400,{}
        auth=env.get("HTTP_AUTHORIZATION","")
        if not auth.startswith("Bearer ") or not auth.isascii():return 403,{}
        token=auth[7:]
        if path==replay.OLD:
            if not secrets.compare_digest(replay.digest(token),replay.LEGACY):return 403,{}
            return (410,{}) if (self.volume/("used-"+replay.LEGACY)).is_file() else (409,{})
        if not path.startswith(replay.PREFIX):return 404,{}
        return self.win.receive(path[len(replay.PREFIX):],token,env.get("HTTP_X_REPLAY_SESSION",""),env.get("HTTP_X_REPLAY_NONCE",""))
    def probe(self):
        directory=self.volume/"r51-control"
        directory.mkdir(exist_ok=True,mode=0o700)
        f=directory/"local-only"
        if not f.exists():
            with f.open("xb") as fp:fp.write(E.canonical([secrets.token_hex(32) for _ in range(2)]))
            f.chmod(0o600)
        tickets=C.json_read(f.read_bytes())
        server=replay.Recovery(self.volume,"r51-control-source",self.boot,[replay.digest(t) for t in tickets],until=time.time()+600)
        def get(*args):
            status,obj=server.receive(*args)
            return status,E.canonical(obj)
        report=dict(mode="SYNTHETIC",result="INCOMPLETE",receiver="hosted control")
        if (directory/"After.json").exists():
            return dict(result="PREVIOUSLY_COMPLETED",boot=self.boot)
        phase="after" if (directory/"Before.json").exists() else "before"
        receiver51.test(directory,phase,tickets,get,lambda text:text.encode(),report)
        return {k:v for k,v in report.items() if k in ("result","boot","previous_boot","manifest","event_ids","initial_cursor","cursor","spent_ticket_http","old_ticket_http","spent_recovery_http","unique_displays","missing","duplicate_displays","replays_suppressed")}

def offline():
    with tempfile.TemporaryDirectory() as d:
        a=Lab(Path(d));x=a.probe()
        b=Lab(Path(d));y=b.probe()
        E.require(x["result"]=="CHECKPOINT" and y["result"]=="PASS" and a.win.identity==b.win.identity,"BOOT_TEST")
        print("R51_OFFLINE_PASS")

lock=threading.Lock()
current=None
def app(env,start):
    global current
    with lock:
        if current is None:
            p=Path("/var/data")
            E.require(p.is_mount() or any(l.split()[4]==str(p) for l in Path("/proc/self/mountinfo").read_text().splitlines()),"MOUNT")
            lab=Lab(p)
            try:control=lab.probe()
            except Exception as e:control=dict(result="INCOMPLETE",error=type(e).__name__)
            lab.report["control"]=control["result"]
            print("R51_CONTROL",json.dumps(control),flush=True)
            print("R51_WINDOWS_READY",lab.boot,lab.win.identity,"legacy_marker", (p/("used-"+replay.LEGACY)).is_file(),flush=True)
            current=lab
    return reply(start,*current.handle(env))
if __name__=="__main__":offline()
