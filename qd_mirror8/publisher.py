"""Opt-in nonblocking export. No journal access, incoming commands or brokerage."""
import datetime as dt, os, queue, secrets, threading, time
from websockets.sync.client import connect
from .core import check, derive, digest, events, now, project, raw, seal, validate

HOST='wss://quant-desk-paper-mirror-8.onrender.com'
def info(message):print('QD8 '+message,flush=True)

class State:
    def __init__(self):
        self.rows={}
        self.retired={}
        self.seeded=False
    def update(self,rows,hook):
        output=[]
        for r in rows:
            key=r['id']
            if self.rows.get(key)==r:continue
            if key in self.retired:
                check(self.retired[key]==digest(r))
                continue
            validate(r)
            if self.seeded:
                old=self.rows.get(key)
                output.append(dict(type='change',prev=digest(old),row=r,hash=digest(r),events=events(old,r),hook=hook))
            if r['state'] in ('CLOSED','SKIPPED'):
                self.retired[key]=digest(r)
                self.rows.pop(key,None)
            else:self.rows[key]=r
        self.seeded=True
        return output

class Export:
    def __init__(self,write,view):
        derive(write,b'sign');derive(view,b'content')
        check(write!=view)
        self.write=write
        self.view=view
        self.q=queue.Queue(256)
        self.bad=threading.Event()
        self.bounds=None
        self.day=None
        self.next_check=0
        self.until=0
        threading.Thread(target=self.loop,daemon=True,name='paper-observer',args=()).start()
    def tick(self,rows,initial=False):
        if self.bad.is_set():return
        try:
            at=now()
            if initial and at>=self.next_check:
                from market_session import rth_bounds,ET
                day=dt.datetime.now(ET).date()
                b=rth_bounds(day)
                self.bounds=tuple(int(x.timestamp()*1000) for x in b) if b else None
                self.next_check=at+30000
                self.day=str(day)
            if not self.bounds or not self.bounds[0]<=at<self.bounds[1]:return
            if self.until!=self.bounds[1]:
                if not initial:return
                self.until=self.bounds[1]
            data=[project(r) for r in rows if r['session']==self.day]
            self.q.put_nowait((self.until,at,data,initial))
        except Exception:
            self.bad.set()
            info('export stopped - projection or queue')
    def loop(self):
        from contextlib import suppress
        ws=None
        retry=0
        next_sync=0
        session=None
        def send(packet):
            nonlocal seq
            seq+=1
            published=now()
            check(published<session)
            msg=dict(packet,mode='PAPER_ONLY',stream=stream,seq=seq,published=published,close=session,lastPoll=poll)
            frame=seal(msg,self.write,self.view)
            check(len(frame)<=524288)
            ws.send(frame)
        try:
            while not self.bad.is_set():
                if session and now()>=session:
                    session=None
                    if ws:
                        with suppress(Exception):ws.close()
                    ws=None
                    info('market window ended')
                batch=[]
                try:
                    end,hook,rows,initial=self.q.get(timeout=.25)
                    if now()>=end:continue
                    if session!=end:
                        check(initial)
                        session=end
                        state=State()
                    poll=hook
                    batch=state.update(rows,hook)
                except queue.Empty:pass
                if not session:continue
                try:
                    if ws is None:
                        if time.monotonic()<retry:continue
                        ws=connect(HOST+'/publish',additional_headers={'Authorization':'Bearer '+self.write},
                            proxy=None,compression=None,max_size=256,open_timeout=12,close_timeout=1,ping_interval=15,ping_timeout=10)
                        check(ws.recv(timeout=4)=='QD8')
                        stream=secrets.token_hex(16)
                        seq=0
                        next_sync=0
                        batch=[]
                        info('publisher connected')
                    for packet in batch:send(packet)
                    if time.monotonic()>=next_sync:
                        send(dict(type='baseline',rows=state.rows))
                        next_sync=time.monotonic()+3
                except Exception:
                    if ws:
                        with suppress(Exception):ws.close()
                    ws=None
                    retry=time.monotonic()+10
                    info('link unavailable - next connection starts new baseline')
        except Exception:
            self.bad.set()
            info('export stopped - source inconsistency')
        finally:
            if ws:
                with suppress(Exception):ws.close()

def configured():
    return Export(os.environ['QD8_WRITE'],os.environ['QD8_VIEW'])
