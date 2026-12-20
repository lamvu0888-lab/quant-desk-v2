"""No network across these tests; fixture responses are not claims of live conformance."""
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
import json,random,pytest
from topstep_lab.market import resolve,verified_quote,normalize_history,GateError
from topstep_lab.local_engine import LocalEngine,Decision,prepare
from topstep_lab.execution import Ledger,MockPractice
from topstep_lab.transport import ReadOnlyAPI,confirmed_practice
from topstep_lab.hub import Hub,SEP
from topstep_lab.research import Sender,Receiver,seal,unseal,pubkey,projection
from topstep_lab.benchmark import fixture,run
from futures_lab import engine
T=datetime(2026,12,21,15,tzinfo=timezone.utc)
def row(root="MES",**kw):
    result=dict(id=f"CON.F.US.{root}.H27",name=root+"H7",symbolId="F.US."+root,activeContract=True,tickSize=.25,tickValue=engine.SPEC[root]*.25)
    result.update(kw);return result

@pytest.mark.parametrize("root",["MES","MNQ"])
def test_exact(root):
    c=resolve(root,[row(root),row(root,name=root+"Z6",activeContract=False)])
    assert c.root==root and c.tick==.25
@pytest.mark.parametrize("replacement",[dict(activeContract=False),dict(tickSize=1),dict(tickValue=5),dict(symbolId="F.US.ES"),dict(id="CON.F.US.MES.Z26")])
def test_invalid_contract(replacement):
    with pytest.raises(GateError):resolve("MES",[row(**replacement)])
def test_ambiguous():
    with pytest.raises(GateError):resolve("MES",[row(),row(id="CON.F.US.MES.M27",name="MESM7")])
def quote(at,c,**kw):
    r=dict(symbol=c.symbol,timestamp=at.isoformat(),bestBid=5999.75,bestAsk=6000)
    r.update(kw);return r
@pytest.mark.parametrize("changes",[dict(bestBid=6001),dict(bestAsk=6002),dict(bestAsk=6000.1),dict(symbol="BAD"),
     dict(timestamp=(T-timedelta(seconds=6)).isoformat()),dict(timestamp=(T+timedelta(seconds=1)).isoformat())])
def test_bad_quote(changes):
    c=fixture("MES")
    with pytest.raises(GateError):verified_quote(c,c.id,quote(T,c,**changes),T)
def dec(c,id="a"):
    return Decision(id,c,"fixture",engine.VERSION,T.isoformat(),T,1,6000,5998,6005,70,1.)
def plan():
    c=fixture("MES");at=T+timedelta(milliseconds=5)
    return prepare(dec(c),verified_quote(c,c.id,quote(at,c),at),at)
def test_prepare_and_stale():
    c=fixture("MES");p=plan();assert p["qty"]==1
    with pytest.raises(GateError):prepare(dec(c),verified_quote(c,c.id,quote(T,c),T),T)
    with pytest.raises(GateError):prepare({"remote":True},verified_quote(c,c.id,quote(T,c),T),T)
def test_reused_engine_local_parity():
    rng=random.Random(71);opened=T-timedelta(minutes=100);bars=[];p=6000
    for i in range(100):
        c=p+rng.choice([-2,-1,-.5,0,.5,1,2]);v=rng.randrange(50,250)
        bars.append(dict(time=(opened+timedelta(minutes=i+1)).isoformat(),open=p,high=max(p,c)+.5,low=min(p,c)-.5,close=c,volume=v,delta=None));p=c
    expected,_,_=engine.research_signals(bars,opened)
    local=LocalEngine();decisions=local.evaluate(fixture("MES"),bars,T,opened,T+timedelta(hours=4))
    assert {x.strategy:x.score for x in decisions}=={n:s["score"] for n,s in expected.items()}
    assert local.evaluate(fixture("MES"),bars,T,opened,T+timedelta(hours=4))==[]
def test_history_semantics_required():
    rows=[dict(t=(T-timedelta(minutes=1)).isoformat(),o=6000,h=6001,l=5999,c=6000,v=10)]
    with pytest.raises(GateError):normalize_history(rows,T-timedelta(minutes=2),T+timedelta(hours=1),T,None)
    assert normalize_history(rows,T-timedelta(minutes=2),T+timedelta(hours=1),T,"start")[0]["time"]==T.isoformat()
def test_eight_cases(tmp_path):
    r=run(tmp_path/"evidence")
    assert r["accuracy"]=={"matching":8,"total_expected":8} and r["actual_orders"]==0
def test_duplicate_and_unresolved(tmp_path):
    f=tmp_path/"ledger";l=Ledger(f);p=plan()
    assert MockPractice(l).run(p,"timeout")[0]=="UNKNOWN";l.close()
    l=Ledger(f)
    assert l.unsafe()
    with pytest.raises(GateError):l.reserve(dict(p,execution_id="b"))
    with pytest.raises(GateError):l.reserve(p)
    l.close()
def test_lifecycle_bounds_and_changed_duplicate(tmp_path):
    l=Ledger(tmp_path/"ledger");p=dict(plan(),qty=2)
    l.reserve(p);id=p["execution_id"]
    l.change(id,"1","DISPATCH");l.change(id,"2","ACK")
    assert not l.change(id,"2","ACK")
    with pytest.raises(GateError):l.change(id,"2","FILL",1)
    l.change(id,"3","FILL",2);l.change(id,"4","PROTECT")
    l.change(id,"5","EXIT_REQUEST",1)
    with pytest.raises(GateError):l.change(id,"6","EXIT_FILL",2)
    l.change(id,"6","EXIT_FILL",1)
    assert l.row(id)[2:]==(2,1)
    l.close()

class HTTP:
    def __init__(self,answers):self.answers=iter(answers);self.calls=[]
    def post(self,url,**kw):
        self.calls.append((url,kw));status,body=next(self.answers)
        return SimpleNamespace(status_code=status,json=lambda:body)
    def close(self):pass
def ok(**x):return 200,dict(success=True,errorCode=0,**x)
def test_read_only_transport_route_allowlist():
    h=HTTP([ok(token="fixture-token")])
    a=ReadOnlyAPI(h);a.login("u","k")
    for route in ["/api/Order/place","/api/Order/cancel","/api/Position/closeContract","/api/Position/partialCloseContract"]:
        with pytest.raises(GateError):a.call(route,{})
    assert len(h.calls)==1 and not h.calls[0][1]["allow_redirects"]
def test_api_429_and_401():
    for status in (401,429,302,500):
        h=HTTP([(status,{})]);a=ReadOnlyAPI(h)
        with pytest.raises(GateError):a.login("u","k")
        assert len(h.calls)==1
def test_practice_dual_gate():
    rest=dict(id=1,name="Practice",canTrade=True,isVisible=True)
    assert not confirmed_practice(rest,rest)
    assert confirmed_practice(rest,dict(rest,simulated=True))
    for values in [dict(simulated=False),dict(id=2,simulated=True),dict(name="Practice Funded",simulated=True),dict(isVisible=False,simulated=True)]:
        assert not confirmed_practice(rest,dict(rest,**values))

class Socket:
    def __init__(self,frames):self.frames=iter(frames);self.sent=[]
    def send(self,v):self.sent.append(v)
    def recv(self,timeout):return next(self.frames)
    def close(self):pass
def test_signalr_readonly_and_replacement():
    socket=Socket(["{}"+SEP,json.dumps({"type":3,"invocationId":"1"})+SEP,json.dumps({"type":1,"target":"GatewayMarketDataReplaced","arguments":[]})+SEP])
    h=Hub("market","fixture",connector=lambda *a,**kw:socket)
    h.subscribe("SubscribeContractQuotes","CON.F.US.MES.H27")
    assert h.next() is None
    with pytest.raises(GateError):h.subscribe("PlaceOrder",{})
    with pytest.raises(GateError):h.next()

def decision():
    return dict(signal_id="d"*64,name="Range reversal",at=T.isoformat(),state="pending",reason="fixture",score=80,
                side=1,entry=6000,stop=5998,target=6004,contract="/MESH27",bar=T.isoformat())
def test_research_auth_sequence_and_no_execution():
    write="01"*32;view="02"*32
    s=Sender("fixture")
    data=seal(s.envelope(projection("MES",decision())),write,view)
    decoded=unseal(data,pubkey(write),view)
    r=Receiver()
    assert r.verify(decoded)["kind"]=="RESEARCH_ONLY"
    with pytest.raises(GateError):r.verify(decoded)
    with pytest.raises(GateError):unseal(data[:-1]+bytes([data[-1]^1]),pubkey(write),view)
    with pytest.raises(GateError):Receiver().verify(s.envelope(projection("MES",decision())))

def test_relay_auth_and_isolation():
    """Loopback only: separate relay allows one signed publisher and passive reader."""
    import hashlib,threading
    from websockets.sync.client import connect
    from websockets.exceptions import InvalidStatus
    from topstep_lab.research_cloud import relay
    from topstep_lab.research import PROTO
    a,b="ab"*32,"cd"*32
    digests={"/publish":hashlib.sha256(a.encode()).hexdigest(),"/observe":hashlib.sha256(b.encode()).hexdigest()}
    with relay(digests,"127.0.0.1",0) as server:
        port=server.socket.getsockname()[1]
        th=threading.Thread(target=server.serve_forever,daemon=True);th.start()
        base=f"ws://127.0.0.1:{port}"
        try:
            with pytest.raises(InvalidStatus):
                connect(base+"/publish",additional_headers={"Authorization":"Bearer "+b},proxy=None)
            with connect(base+"/publish",additional_headers={"Authorization":"Bearer "+a},proxy=None) as pub:
                assert pub.recv(timeout=2)==PROTO
                with connect(base+"/observe",additional_headers={"Authorization":"Bearer "+b},proxy=None) as view:
                    assert view.recv(timeout=2)==PROTO
                    frame=seal(Sender("fixture").envelope(projection("MES",decision())),a,b)
                    pub.send(frame)
                    assert view.recv(timeout=2)==frame
        finally:
            server.shutdown()
            th.join(timeout=2)
