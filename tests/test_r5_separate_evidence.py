"""Synthetic committed worker states only; no market/broker/hosted connections."""
import copy
import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime,timedelta,timezone,date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from futures_lab import worker, fast_execution as fast, evidence_store_r5 as S, alert_r5 as E
from research_journal import Journal

DAY="2037-03-02"
OPEN=datetime(2037,3,2,0,0,tzinfo=timezone.utc)
CLOSE=OPEN+timedelta(hours=23)
T=OPEN+timedelta(minutes=30,seconds=8)
START=T-timedelta(seconds=5)
END=T+timedelta(seconds=10)
SHA="763fbc8a4dc641e1bd1605eaa5429c44a05a60f1" # synthetic fixture source identity, overridden in release validation
WORK=Path(worker.__file__)

def scope():return S.run_scope(str(uuid.uuid4()),DAY,START,END,SHA)
def stamp(t):return (t,int((t-OPEN).total_seconds()*1e9))
def interval(t):return stamp(t),stamp(t+timedelta(milliseconds=2))
def blank(root):
    s=worker.blank(DAY);s["version"]+="-globex.1";s.update(contract="/"+root+"H37",bar_source="Webull")
    return s
def trend(root,n=30):
    p=6000 if root=="MES" else 20000
    return [dict(time=(OPEN+timedelta(minutes=i)).isoformat(),open=p+i*.25,low=p+i*.25-.25,high=p+i*.25+.5,close=p+i*.25+.25,volume=100,delta=None) for i in range(1,n+1)]
def feed(root):
    return SimpleNamespace(error=None,snapshot=SimpleNamespace(meta={"delay_minutes":0,"symbol":"/"+root+"H37"}),obj={"contract":"/"+root+"H37","points":trend(root)})
def projected(s):return copy.deepcopy(E.projection(s))
def actual(j,root):return j.records(root,worker.KIND,scope=DAY,limit=1)[0]["payload"]
def status(p):
    with sqlite3.connect(p) as d:return json.loads(d.execute("SELECT value FROM evidence_meta WHERE name='status'").fetchone()[0])
def wait_for(pred):
    end=time.monotonic()+4
    while not pred() and time.monotonic()<end:time.sleep(.01)
    assert pred()

@pytest.fixture
def capture(tmp_path,monkeypatch,request):
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    testkey=Ed25519PrivateKey.generate()
    service=None
    clock=[T+timedelta(milliseconds=20)]
    if getattr(request,"param","local")=="remote":
        from futures_lab import evidence_service_r5 as V, evidence_producer_r5 as P
        service=V.EvidenceService(p,tmp_path/("r5-publication-"+sc["run_id"]+".sqlite"),sc,"SYNTHETIC",
                                  testkey,E.sha(WORK.read_bytes()),"w"*32,"r"*32,clock=lambda:clock[0])
        _,exchange=local_exchange(service,"w"*32)
        mgr=S.Capture("synthetic-in-process",sc,WORK,writer_factory=lambda _,sc,sha:P.RemoteWriter(exchange,sc,sha))
    else:mgr=S.Capture(str(p),sc,WORK)
    j=Journal(tmp_path/"paper.sqlite",dsn="")
    t=[START-timedelta(seconds=1)];tick=[0]
    def wall():return t[0]
    def producer_stamp():
        tick[0]+=1
        return stamp(t[0]+timedelta(microseconds=tick[0]%100))
    monkeypatch.setattr(S,"stamp",producer_stamp)
    monkeypatch.setattr(S,"active",lambda _:mgr)
    monkeypatch.setattr(worker,"datetime",SimpleNamespace(now=lambda _:wall()))
    monkeypatch.setattr("market_session.rth_bounds",lambda _:None)
    monkeypatch.setattr("futures_lab.sessions.window",lambda _:(date.fromisoformat(DAY),OPEN,CLOSE))
    with monkeypatch.context() as m:
        # Both legacy journal capture flags present deliberately; neither may write.
        m.setenv("QD_FUTURES_R5_EVENT_CAPTURE","1");m.setenv("QD_FUTURES_ASOF_R4_VERIFY","1")
        try:yield SimpleNamespace(sc=sc,p=p,mgr=mgr,j=j,t=t,key=testkey,service=service,clock=clock)
        finally:
            if not mgr.done.is_set():mgr.fail();mgr.done.wait(4)
            if service is not None:service.close()

def pre(c):
    for root in S.ROOTS:
        worker.save(c.j,root,DAY,c.t[0],blank(root),evidence_ticket=c.mgr.snapshot(None))
    c.t[0]=T

def scan(c):
    worker.cycle(c.j,SimpleNamespace(globex_activity=lambda root,day:feed(root)),None,c.t[0])

def page(c,root,after=0,*,sealed=False):
    return S.read_page(c.p,c.sc,root,c.sc["run_id"],DAY,after,100,c.key,sealed=sealed)
def events(c,root):return [x["event"] for x in page(c,root)["page"]["events"]]
def post(c):
    c.t[0]=END+timedelta(seconds=1)
    for root in S.ROOTS:
        s=actual(c.j,root)
        ticket=c.mgr.snapshot(s)
        worker.save(c.j,root,DAY,c.t[0],s,evidence_ticket=ticket)
    assert c.mgr.done.wait(4)

def test_actual_scan_fast_fill_exit_and_sealed_chain(capture,monkeypatch):
    c=capture;pre(c);scan(c)
    wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    assert all(events(c,r) and events(c,r)[0]["event_type"]=="PENDING" for r in S.ROOTS)
    # Actual fast-worker path, real pending/fill/exit functions, injected synthetic quote.
    for offset,price in ((1,20007.75),(2,20009.75)):
        c.t[0]=T+timedelta(seconds=offset)
        q=dict(contract="/MNQH37",bid=price,ask=price,bid_size=1,ask_size=1,at=c.t[0].isoformat(),observed=c.t[0].isoformat(),source="Schwab")
        monkeypatch.setattr(fast,"quote",lambda *a,**k:q)
        assert fast.check_pending(c.j,fast.Coordinator(fast_exits=True),"MNQ",DAY,OPEN,CLOSE,{"synthetic":True},c.t[0],lambda:c.t[0],lambda:None,lambda:False)
    wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    assert [e["event_type"] for e in events(c,"MNQ")]==["PENDING","PAPER_FILLED","PAPER_EXIT"]
    post(c);assert c.mgr.sealed.is_set() and status(c.p)=="SEALED"
    for root in S.ROOTS:
        es=page(c,root,sealed=True)["page"]["events"]
        assert [x["event"]["sequence"] for x in es]==list(range(1,len(es)+1))
        assert len({x["event"]["event_id"] for x in es})==len(es)
        assert all(E.sha(x["event"]["canonical_alert_text"].encode())==x["event"]["content_sha256"] for x in es)
    bounds=S.terminal_bounds(c.p,c.sc)
    assert len(bounds["roots"]["MNQ"])==3
    assert all(E.timestamp(x["lower_utc"])<=E.timestamp(x["upper_utc"]) for x in bounds["roots"]["MNQ"])
    with c.j.connection() as d:
        kinds={r[0] for r in d.execute("SELECT DISTINCT kind FROM qd25_observation")}
    assert kinds <= {"futures_lab_session_v1","futures_book_v1"}

def test_candidate_disabled_same_committed_projection(capture,monkeypatch,tmp_path):
    c=capture;pre(c);scan(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    baseline=Journal(tmp_path/"control.sqlite",dsn="")
    monkeypatch.setattr(S,"active",lambda _:None)
    for r in S.ROOTS:worker.save(baseline,r,DAY,START,blank(r))
    worker.cycle(baseline,SimpleNamespace(globex_activity=lambda root,day:feed(root)),None,c.t[0])
    for r in S.ROOTS:assert E.projection(actual(baseline,r))==E.projection(actual(c.j,r))
    with baseline.connection() as d:assert set(x[0] for x in d.execute("SELECT DISTINCT kind FROM qd25_observation"))=={worker.KIND}

def test_before_commit_failure_no_event(capture,monkeypatch):
    c=capture;pre(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    before=actual(c.j,"MES");after=copy.deepcopy(before)
    def fail(*a,**k):raise RuntimeError("primary failure")
    monkeypatch.setattr(worker,"_save_incumbent",fail)
    with pytest.raises(RuntimeError):worker.save(c.j,"MES",DAY,T,after,evidence_ticket=c.mgr.snapshot(before))
    assert actual(c.j,"MES")==before
    assert c.mgr.done.wait(4) and status(c.p)=="FAULT"
    with pytest.raises(ValueError):page(c,"MES",sealed=True)

def test_after_commit_capture_failure_does_not_change_primary(capture,monkeypatch):
    c=capture;pre(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    def failed(*a,**k):raise OSError("evidence storage failure")
    monkeypatch.setattr(c.mgr,"submit",failed)
    scan(c)
    assert all(actual(c.j,r)["pending"] for r in S.ROOTS)
    assert c.mgr.done.wait(4) and status(c.p)=="FAULT"
    with pytest.raises(ValueError):S.terminal_bounds(c.p,c.sc)

def test_store_missing_primary_continues(tmp_path,monkeypatch):
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite")
    mgr=S.Capture(str(p),sc,WORK);assert mgr.done.wait(4) and mgr.poison.is_set()
    monkeypatch.setattr(S,"active",lambda _:mgr)
    j=Journal(tmp_path/"paper.db",dsn="")
    worker.save(j,"MES",DAY,T,blank("MES"),evidence_ticket=mgr.snapshot(None))
    assert actual(j,"MES")["contract"]=="/MESH37" and not p.exists()

def test_wrong_db_never_mutated(tmp_path):
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite")
    j=Journal(p,dsn="");before=p.read_bytes()
    mgr=S.Capture(str(p),sc,WORK);assert mgr.done.wait(4) and mgr.poison.is_set()
    assert p.read_bytes()==before

def test_saturated_queue_returns_without_waiting(tmp_path,monkeypatch):
    monkeypatch.setattr(S,"stamp",lambda:stamp(T))
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    entered=threading.Event();release=threading.Event()
    def held(*args):
        entered.set();release.wait(4);return S.Writer(*args)
    mgr=S.Capture(str(p),sc,WORK,queue_limit=1,writer_factory=held)
    try:
        assert entered.wait(2)
        j=Journal(tmp_path/"paper.db",dsn="")
        for r in S.ROOTS:
            s=blank(r);worker.save(j,r,DAY,T,s,evidence_ticket=mgr.snapshot(None))
        assert mgr.poison.is_set() and not release.is_set()
        assert all(actual(j,r) for r in S.ROOTS)
    finally:release.set();assert mgr.done.wait(4)
    assert status(p)=="FAULT"

def test_restart_refuses_reconstruction(tmp_path):
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    w=S.Writer(p,sc,"a"*64)
    s=blank("MES")
    w.record("MES",DAY,None,s,s,*interval(START-timedelta(seconds=2)))
    w.close() # simulated process loss, no terminal seal
    with pytest.raises(ValueError,match="PRODUCER_NOT_FRESH"):S.Writer(p,sc,"a"*64)
    assert status(p)=="FAULT"
    with pytest.raises(ValueError):S.terminal_bounds(p,sc)

@pytest.mark.parametrize("kind",["ledger_gap","heartbeat_gap","clock_step","boundary","no_pre","outside_root"])
def test_coverage_fail_closed(tmp_path,kind):
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    w=S.Writer(p,sc,"a"*64);s=blank("MES")
    try:
        if kind!="no_pre":w.record("MES",DAY,None,s,s,*interval(START-timedelta(seconds=1)))
        before=s;after=s;root="MES";low,high=interval(T)
        if kind=="ledger_gap":before=None
        if kind=="heartbeat_gap":low,high=interval(T+timedelta(seconds=90))
        if kind=="clock_step":high=(high[0],low[1]+500000000)
        if kind=="boundary":low,high=stamp(START-timedelta(milliseconds=1)),stamp(START+timedelta(milliseconds=1))
        if kind=="outside_root":root="ES"
        with pytest.raises(ValueError):w.record(root,DAY,before,after,after,low,high)
        w.fault()
    finally:w.close()
    assert status(p)=="FAULT"
    with pytest.raises(ValueError):S.terminal_bounds(p,sc)

def test_disabled_no_store_access_and_legacy_flags_off(tmp_path,monkeypatch):
    monkeypatch.delenv(S.FLAG,raising=False);monkeypatch.setenv("QD_FUTURES_R5_EVENT_CAPTURE","1");monkeypatch.setenv("QD_FUTURES_ASOF_R4_VERIFY","1")
    monkeypatch.setattr(S,"_manager",None)
    monkeypatch.setattr(S,"Capture",Mock(side_effect=AssertionError("disabled must not open evidence")))
    j=Journal(tmp_path/"paper.db",dsn="")
    worker.save(j,"MES",DAY,T,blank("MES"))
    assert actual(j,"MES") and not S.Capture.called
    with j.connection() as d:assert [x[0] for x in d.execute("SELECT DISTINCT kind FROM qd25_observation")]==[worker.KIND]

def test_tampered_sealed_store_detected(capture):
    c=capture;pre(c);scan(c);post(c)
    assert status(c.p)=="SEALED"
    with sqlite3.connect(c.p) as d:d.execute("DELETE FROM events WHERE root='MES' AND seq=1")
    with pytest.raises(ValueError):S.terminal_bounds(c.p,c.sc)
    with pytest.raises(ValueError):page(c,"MES",sealed=True)

def test_provision_only_fresh_file(tmp_path):
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    before=p.read_bytes()
    with pytest.raises(FileExistsError):S.provision(p,sc)
    assert p.read_bytes()==before

def test_actual_locked_store_does_not_interrupt_primary(capture):
    c=capture;pre(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    with sqlite3.connect(c.p,timeout=.1) as lock:
        lock.execute("BEGIN IMMEDIATE")
        scan(c)
        assert all(actual(c.j,r)["pending"] for r in S.ROOTS)
        assert c.mgr.done.wait(4) and c.mgr.poison.is_set()
    # Fault marker cannot be persisted while locked; no seal and no reconstruction.
    assert status(c.p) in ("ACTIVE","FAULT")
    with pytest.raises(ValueError):S.terminal_bounds(c.p,c.sc)

def test_scope_mismatch_and_same_event_id_after_replay(capture):
    c=capture;pre(c);scan(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    a=page(c,"MES");b=page(c,"MES")
    assert a==b
    with pytest.raises(ValueError):S.read_page(c.p,c.sc,"MES",str(uuid.uuid4()),DAY,0,100,c.key)
    with pytest.raises(ValueError):page(c,"MES",sealed=True)
    post(c);assert c.mgr.sealed.is_set()

def test_source_commit_interval_order_and_clock_failure_does_not_block(capture,monkeypatch):
    c=capture;pre(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    monkeypatch.setattr(S,"stamp",Mock(side_effect=RuntimeError("clock fault")))
    scan(c)
    assert all(actual(c.j,r)["pending"] for r in S.ROOTS)
    assert c.mgr.done.wait(4) and not c.mgr.sealed.is_set()

def test_no_sample_sealed_zero_events(tmp_path):
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    w=S.Writer(p,sc,"a"*64)
    try:
        for root in S.ROOTS:
            s=blank(root);w.record(root,DAY,None,s,s,*interval(START-timedelta(seconds=1)))
            w.record(root,DAY,s,s,s,*interval(T))
            w.record(root,DAY,s,s,s,*interval(END+timedelta(seconds=1)))
        assert status(p)=="SEALED" and S.terminal_bounds(p,sc)["roots"]=={"MES":[],"MNQ":[]}
    finally:w.close()

def test_pre_window_page_empty_no_fabricated_checkpoint(capture):
    c=capture;pre(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    p=page(c,"MES")["page"]
    assert p["events"]==[] and p["watermark"]==0 and E.timestamp(p["checkpoint_utc"])<START

def test_commit_rollback_after_primary_write_no_event(capture,monkeypatch):
    c=capture;pre(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    from contextlib import contextmanager
    conn=c.j.connection
    @contextmanager
    def rollback():
        with conn() as db:
            yield db
            raise RuntimeError("rollback after statement")
    before=actual(c.j,"MES")
    ticket=c.mgr.snapshot(before)
    new=copy.deepcopy(before);new["status"]="synthetic attempted change"
    with monkeypatch.context() as mp:
        mp.setattr(c.j,"connection",rollback)
        with pytest.raises(RuntimeError):worker.save(c.j,"MES",DAY,T,new,evidence_ticket=ticket)
    assert actual(c.j,"MES")==before
    assert c.mgr.done.wait(4) and status(c.p)=="FAULT"
    with sqlite3.connect(c.p) as db:assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0]==0

def test_between_commits_wall_clock_step(tmp_path):
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    w=S.Writer(p,sc,"a"*64)
    try:
        s=blank("MES");lo,hi=interval(START-timedelta(seconds=1))
        w.record("MES",DAY,None,s,s,lo,hi)
        lo2,hi2=interval(T)
        with pytest.raises(ValueError,match="CLOCK_STEP"):w.record("MES",DAY,s,s,s,(lo2[0],lo2[1]-1000000000),(hi2[0],hi2[1]-1000000000))
        w.fault()
    finally:w.close()
    assert status(p)=="FAULT"

def local_exchange(app,token,frames=None):
    import io
    from futures_lab import evidence_producer_r5 as P
    def req(body,*,auth=token,method="POST",path=P.PATH,scheme="https"):
        raw=E.canonical(body)
        if frames is not None:frames.append(copy.deepcopy(body))
        reply=[]
        env={"PATH_INFO":path,"REQUEST_METHOD":method,"wsgi.url_scheme":scheme,"HTTP_AUTHORIZATION":"Bearer "+auth,
             "CONTENT_LENGTH":str(len(raw)),"CONTENT_TYPE":"application/json","QUERY_STRING":"","wsgi.input":io.BytesIO(raw)}
        data=app(env,lambda status,headers:reply.append(status))
        return reply[0],json.loads(b"".join(data))
    def exchange(body):
        status,data=req(body)
        if status!="200 OK":raise ValueError("EVIDENCE_TRANSPORT_UNAVAILABLE")
        return data
    return req,exchange

def test_remote_dedicated_service_actual_worker_no_primary_projection_sent(tmp_path,monkeypatch):
    from futures_lab import evidence_producer_r5 as P
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    token="x"*40;producer=P.Producer(p,sc,E.sha(WORK.read_bytes()),token)
    frames=[];req,exchange=local_exchange(producer,token,frames)
    mgr=S.Capture("synthetic-in-process",sc,WORK,writer_factory=lambda _,sc,sha:P.RemoteWriter(exchange,sc,sha))
    j=Journal(tmp_path/"paper.sqlite",dsn="")
    t=[START-timedelta(seconds=1)]
    monkeypatch.setattr(S,"stamp",lambda:stamp(t[0]))
    monkeypatch.setattr(S,"active",lambda _:mgr)
    monkeypatch.setattr(worker,"datetime",SimpleNamespace(now=lambda _:t[0]))
    monkeypatch.setattr("market_session.rth_bounds",lambda _:None)
    monkeypatch.setattr("futures_lab.sessions.window",lambda _:(date.fromisoformat(DAY),OPEN,CLOSE))
    c=SimpleNamespace(sc=sc,p=p,mgr=mgr,j=j,t=t,key=Ed25519PrivateKey.generate())
    try:
        pre(c);scan(c);wait_for(lambda:mgr.q.unfinished_tasks==0);post(c)
        assert mgr.sealed.is_set() and status(p)=="SEALED"
        assert all(events(c,r) for r in S.ROOTS)
        # No before/after primary ledger snapshots, journal path, or provider request/credentials in wire frames.
        for frame in frames:
            if frame["op"]=="record":
                assert set(frame)=={"op","scope","owner","root","session","before_hash","after_hash","events","lower","upper"}
                assert all(E.validate(e) for e in frame["events"])
        assert frames[-1]["op"]=="seal"
        with j.connection() as d:assert {x[0] for x in d.execute("SELECT DISTINCT kind FROM qd25_observation")}=={worker.KIND}
    finally:
        if not mgr.done.is_set():mgr.fail();mgr.done.wait(4)
        producer.close()

def test_remote_producer_auth_wrong_method_and_scope(tmp_path):
    from futures_lab import evidence_producer_r5 as P
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    token="x"*40;producer=P.Producer(p,sc,"a"*64,token);req,exchange=local_exchange(producer,token)
    body={"op":"start","scope":sc,"worker_sha256":"a"*64}
    for opts,expected in [({"auth":"z"*40},"403 Forbidden"),({"method":"GET"},"405 Method Not Allowed"),({"scheme":"http"},"403 Forbidden"),({"path":"/orders"},"405 Method Not Allowed")]:
        assert req(body,**opts)[0]==expected
    assert req({**body,"worker_sha256":"b"*64})[0]=="409 Conflict" and status(p)=="PREPARED"
    answer=exchange(body)
    assert E.uuid_ok(answer["owner"])
    assert req({"op":"seal","scope":sc,"owner":"wrong"})[0]=="409 Conflict"
    producer.close()

def test_remote_ambiguous_append_ack_does_not_retry_or_seal(tmp_path):
    from futures_lab import evidence_producer_r5 as P
    sc=scope();p=tmp_path/("r5-evidence-"+sc["run_id"]+".sqlite");S.provision(p,sc)
    producer=P.Producer(p,sc,"a"*64,"x"*40);req,exchange=local_exchange(producer,"x"*40)
    calls=[]
    def lost_ack(frame):
        calls.append(frame["op"])
        r=exchange(frame)
        if frame["op"]=="record":raise TimeoutError()
        return r
    w=P.RemoteWriter(lost_ack,sc,"a"*64)
    s=blank("MES")
    try:
        with pytest.raises(TimeoutError):w.record("MES",DAY,None,s,s,*interval(START-timedelta(seconds=1)))
        w.fault()
        assert calls==["start","record","fault"] and status(p)=="FAULT"
        with pytest.raises(ValueError):S.terminal_bounds(p,sc)
    finally:producer.close()

def test_https_exchange_validation_no_network():
    from futures_lab import evidence_producer_r5 as P
    for url,host in (("http://evidence.example","evidence.example"),("https://other.example","evidence.example"),("https://user@evidence.example","evidence.example"),("https://evidence.example/orders","evidence.example")):
        with pytest.raises(ValueError):P.https_exchange(url,host,"x"*40)
    assert callable(P.https_exchange("https://evidence.example","evidence.example","x"*40))


@pytest.mark.parametrize("capture",["local","remote"],indirect=True)
def test_full_source_receiver_latency_replay(capture,tmp_path):
    from futures_lab import evidence_service_r5 as V, capture_r5 as C, evidence_latency_r5 as L
    from urllib.parse import urlencode
    c=capture;pre(c);scan(c);wait_for(lambda:c.mgr.q.unfinished_tasks==0)
    clock=c.clock
    sv=c.service or V.EvidenceService(c.p,tmp_path/("r5-publication-"+c.sc["run_id"]+".sqlite"),c.sc,"SYNTHETIC",
                         c.key,"a"*64,"w"*32,"r"*32,clock=lambda:clock[0])
    def fetch(root,run,day,after,limit):
        status=[]
        body=b"".join(sv(dict(PATH_INFO=C.PATH,REQUEST_METHOD="GET",QUERY_STRING=urlencode(dict(root=root,run=run,session=day,after=after,limit=limit)),
                              HTTP_AUTHORIZATION="Bearer "+"r"*32,**{"wsgi.url_scheme":"https"}),lambda s,h:status.append(s)))
        assert status==["200 OK"]
        return body
    wclock=[T+timedelta(milliseconds=80)];mono=[0]
    def m():mono[0]+=1000000;return mono[0]
    wr=C.Receiver(tmp_path/"receiver.sqlite",c.sc,"SYNTHETIC",c.key.public_key(),wall=lambda:wclock[0],mono=m)
    displays=[]
    def show(text,stale):displays.append(text);return text.encode()
    with pytest.raises(ValueError):sv.source.finish()
    for r in S.ROOTS:
        assert C.collect_once(wr,fetch,r,show)["cursor"]>=1
    n=len(displays)
    # Reopen durable receiver, redeliver both streams. Each original alert displays once.
    wr=C.Receiver(tmp_path/"receiver.sqlite",c.sc,"SYNTHETIC",c.key.public_key(),wall=lambda:wclock[0],mono=m)
    for r in S.ROOTS:C.collect_once(wr,fetch,r,show,after=0)
    assert len(displays)==n
    post(c);clock[0]=wclock[0]=END+timedelta(seconds=2)
    sv.source.finish()
    for r in S.ROOTS:wr.finalize(r,sv.source.get_seal(r))
    def cal(offset,unc):return dict(offset_ms=offset,uncertainty_ms=unc,valid_from_utc=START.isoformat(),valid_through_utc=clock[0].isoformat())
    producer=cal(0,2);publisher=cal(1,3);windows=cal(2,4)
    src=sv.source.signed_export(publisher);win,diag=wr.export(windows);bounds=sv.source.signed_bounds()
    result=L.compare(src,win,diag,bounds,producer,c.key.public_key(),producer_closure_verified=True)
    assert result["status"]=="SYNTHETIC_COMPARISON_PASS"
    for r in S.ROOTS:
        x=result["roots"][r];assert x["eligible"]>=1 and x["duplicate_receipt_sequences"]
        assert x["samples"][0]["commit_to_publication_ready_ms"][1]>0
        assert x["samples"][0]["publication_ready_to_full_receipt_ms"]==[52.0,66.0]
        assert x["samples"][0]["receipt_to_display_monotonic_ms"]>=0
    assert L.compare(src,win,diag,bounds,None,c.key.public_key(),producer_closure_verified=True)["status"]=="NOT_ACCEPTED"
    assert L.compare(src,win,diag,bounds,producer,c.key.public_key())["status"]=="NOT_ACCEPTED"
    bad=copy.deepcopy(win);bad["streams"][0]["events"][0]["display_count"]=2
    assert L.compare(src,bad,diag,bounds,producer,c.key.public_key(),producer_closure_verified=True)["status"]=="NOT_ACCEPTED"
    bad=copy.deepcopy(bounds);bad["body"]["roots"]["MES"][0]["event_id"]="0"*64
    with pytest.raises(ValueError):L.compare(src,win,diag,bad,producer,c.key.public_key(),producer_closure_verified=True)
    sv.close()

@pytest.mark.parametrize("failure",["timeout","numeric","poison","ok"])
def test_remote_final_receipt(failure,capsys):
    from futures_lab import evidence_producer_r5 as P
    sc=scope()
    owner=str(uuid.uuid4())
    poison=threading.Event()
    def send(frame):
        if frame["op"]=="start":return {"owner":owner}
        if frame["op"]=="record":return {"ready":True,"high":0}
        assert frame["op"]=="seal"
        if failure=="timeout":raise TimeoutError()
        if failure=="poison":poison.set()
        return {"sealed":1 if failure=="numeric" else True}
    w=P.RemoteWriter(send,sc,"a"*64)
    state=blank("MES")
    def record():return w.record("MES",DAY,state,state,state,*interval(END+timedelta(seconds=1)),poison=poison)
    if failure=="ok":assert record()
    else:
        with pytest.raises((ValueError,TimeoutError)):record()
    output=capsys.readouterr().out
    assert owner not in output
    assert output==("R52_WORKER_ACK "+sc["run_id"]+" "+E.digest(["R52_ACK_V1",sc,owner,{"MES":0,"MNQ":0}])+"\n" if failure=="ok" else "")
