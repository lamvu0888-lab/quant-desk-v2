"""Opt-in side channel. New dedicated relay, never connects to QD8/Vanquish.
On reconnect, the reader fails closed rather than joining an unknown sequence.
"""
import os,threading,queue,secrets,logging,re
from hashlib import sha256
from hmac import compare_digest
from websockets.sync.server import serve
from websockets.sync.client import connect
from .research import PROTO,Sender,seal,projection,now_ms,secret

def relay(digests,host,port):
    if set(digests)!={"/publish","/observe"} or len(set(digests.values()))!=2 or not all(re.fullmatch("[a-f0-9]{64}",x) for x in digests.values()):
        raise ValueError("research relay configuration invalid")
    peers={}; lock=threading.Lock()
    def request(ws,req):
        if req.path=="/healthz":return ws.respond(200,"ok\n")
        if req.path in digests and "Origin" not in req.headers:
            a=req.headers.get_all("Authorization")
            if len(a)==1 and re.fullmatch("Bearer [a-f0-9]{64}",a[0]) and compare_digest(sha256(a[0][7:].encode()).hexdigest(),digests[req.path]):return None
        return ws.respond(403,"denied\n")
    def run(ws):
        role=ws.request.path
        with lock:
            if role in peers:ws.close(1008);return
            peers[role]=ws
            ws.send(PROTO)
        try:
            for packet in ws:
                if role!="/publish" or type(packet) is not bytes or not 92<len(packet)<=65536:
                    ws.close(1008);return
                with lock: other=peers.get("/observe")
                if other:
                    try:other.send(packet)
                    except Exception:other.close()
        finally:
            with lock:
                if peers.get(role) is ws: del peers[role]
                other=peers.get("/observe") if role=="/publish" else None
            if other:other.close(1011)
    return serve(run,host,port,process_request=request,server_header=None,origins=[None],
                 compression=None,max_size=65536,max_queue=8,open_timeout=5,close_timeout=1,ping_interval=12,ping_timeout=10)

class Publisher:
    def __init__(self,url,write,view):
        if not url.startswith("wss://") or "paper-mirror-8" in url or "vanquish" in url.lower(): raise ValueError("separate futures relay required")
        secret(write);secret(view)
        if write==view:raise ValueError("distinct keys required")
        self.url=url.rstrip("/")+"/publish";self.write=write;self.view=view
        self.q=queue.Queue(256);self.stopped=threading.Event();self.seen=set();self.seeded=set()
        threading.Thread(target=self.loop,daemon=True,name="futures-research-observer").start()
    def observe(self,root,decisions):
        if self.stopped.is_set():return
        try:
            # Existing records are baseline only; never replay historical paper entries.
            for d in decisions:
                ident=(root,d["signal_id"],d["state"],d["at"])
                if ident in self.seen:continue
                self.seen.add(ident)
                if root in self.seeded:self.q.put_nowait((projection(root,d),now_ms()))
            self.seeded.add(root)
        except Exception:self.stopped.set()
    def loop(self):
        try:
            with connect(self.url,additional_headers={"Authorization":"Bearer "+self.write},compression=None,
                         open_timeout=5,close_timeout=1,ping_interval=12,ping_timeout=10) as ws:
                if ws.recv(timeout=5)!=PROTO:raise ValueError("wrong relay")
                sender=Sender(secrets.token_hex(16))
                while not self.stopped.is_set():
                    try:e,hook=self.q.get(timeout=1)
                    except queue.Empty:continue
                    ws.send(seal(sender.envelope(e,hook),self.write,self.view))
        except Exception:self.stopped.set()

_publisher=None
_disabled=False
def observe(root,decisions):
    global _publisher,_disabled
    if _disabled or os.environ.get("QD_FUTURES_RESEARCH_EXPORT")!="1":return
    try:
        if _publisher is None:_publisher=Publisher(os.environ["QD_FUTURES_RESEARCH_URL"],os.environ["QD_FUTURES_RESEARCH_WRITE"],os.environ["QD_FUTURES_RESEARCH_VIEW"])
        _publisher.observe(root,decisions)
    except Exception:
        _disabled=True
        print("Futures research export stopped (isolated)",flush=True)

def main():
    logging.getLogger("websockets").setLevel(logging.CRITICAL)
    with relay({"/publish":os.environ["QD_FUTURES_RESEARCH_WRITE_HASH"],"/observe":os.environ["QD_FUTURES_RESEARCH_VIEW_HASH"]},
               "0.0.0.0",int(os.environ["PORT"])) as s:
        print("Futures research-only relay listening",flush=True);s.serve_forever()
if __name__=="__main__":main()
