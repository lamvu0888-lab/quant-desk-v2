"""Loopback terminal tests plus intercepted, read-only browser fixtures."""
from pathlib import Path
import pytest
from execution_lab import terminal
from test_order_preview import T, signal, setup, send, done, CODE
from test_dxtrade_observer import table, row, ROOT
from test_vanquish_split import page

DRIVER=(Path(__file__).parent/'fixtures/mock_ticket.js').read_text()

@pytest.fixture(scope="module")
def local_browser(page):
    # Use the same static server as the local simulator and the build under test.
    original=terminal.ROOT
    terminal.ROOT=ROOT
    server=terminal.start()
    try:
        yield page.context.browser
    finally:
        server.shutdown()
        server.server_close()
        terminal.ROOT=original

@pytest.fixture
def session(local_browser):
    p=local_browser.new_page()
    attempted=[]
    def restrict(route):
        if route.request.url.startswith("http://127.0.0.1:8770/") and route.request.method=="GET":
            return route.continue_()
        attempted.append(route.request.url)
        route.abort()
    p.route("**/*",restrict)
    p.goto("http://127.0.0.1:8770/")
    p.on("request",lambda r:attempted.append(r.url))
    p.on("websocket",lambda ws:attempted.append(ws.url))
    yield p
    counters=p.evaluate("stats")
    p.close()
    assert counters["clicks"]==counters["submits"]==counters["commands"]==0
    assert attempted==[]

def begin(p,s=None,**flags):
    p.evaluate(DRIVER,dict(s=s or signal(),now=T,flags=flags))
    p.locator("#dx-once").click(timeout=2000)
    p.evaluate("()=>emitSignals([signal])")
    p.wait_for_function("()=>!document.querySelector('#pv-note').textContent.includes('Checking')",timeout=2000)

def prefill(p):
    p.locator("#pv-prefill").click(timeout=2000)
    assert p.locator("#pv-prefill").is_disabled()
    return p.locator("#pv-why").inner_text()

@pytest.mark.parametrize("root",["SPY","QQQ","SPX","SPXW"])
@pytest.mark.parametrize("side",["P","C"])
def test_exact_local_draft(session,root,side):
    p=session
    s=signal(root,side)
    begin(p,s)
    assert p.evaluate("inspectMock().empty && stats.writes===0")
    assert "Mock draft verified" in prefill(p)
    assert p.evaluate("inspectMock().draft")==dict(account="MOCK-001",id=s["instrument_id"],
        side="BUY TO OPEN",quantity=2,type="LIMIT",limit=1.25)
    assert p.evaluate("stats.writes")==1

def test_market_exit(session):
    begin(session,signal(action="SELL_TO_CLOSE",order_type="MARKET"))
    assert "verified" in prefill(session)
    assert session.evaluate("inspectMock().draft")==dict(account="MOCK-001",id=CODE,
        side="SELL TO CLOSE",quantity=2,type="MARKET",limit=None)

def automatic(p,s,**flags):
    p.evaluate(DRIVER,dict(s=s,now=T,flags=flags))
    p.locator("#pv-follow").click(timeout=1500)
    p.evaluate("()=>emitSignals([signal])")
    p.wait_for_function("()=>!document.querySelector('#pv-note').textContent.includes('Checking')",timeout=2000)

@pytest.mark.parametrize("root",["SPY","QQQ","SPX","SPXW"])
@pytest.mark.parametrize("right",["C","P"])
def test_automatic_loopback_only(session,root,right):
    s=signal(root,right)
    automatic(session,s)
    assert "Mock draft verified" in session.locator("#pv-why").inner_text()
    assert session.evaluate("inspectMock().draft")==dict(account="MOCK-001",id=s["instrument_id"],
        side="BUY TO OPEN",quantity=2,type="LIMIT",limit=1.25)
    session.evaluate("()=>emitSignals([signal])")
    assert session.evaluate("stats.writes")==1
    assert session.locator("#pv-prefill").is_disabled()

@pytest.mark.parametrize("flags,writes,expected",[
    (dict(oneClick=True),0,"is on"),(dict(oneClick=None),0,"unknown"),
    (dict(occupied=True),0,"Existing ticket"),(dict(account="MOCK-002"),0,"account"),
    (dict(draftOnly=False),0,"Non-submitting"),(dict(layoutVerified=False),0,"layout"),
    (dict(contract="SPXW270115C07000000"),0,"contract"),
    (dict(after="quantity",incorrect="1"),1,"mismatch"),
    (dict(after="account"),1,"account"),(dict(fail=True),1,"No retry")])
def test_auto_refuses_or_stops(session,flags,writes,expected):
    automatic(session,signal("SPX"),**flags)
    assert expected in session.locator("#pv-why").inner_text()
    session.evaluate("()=>emitSignals([signal])")
    assert session.evaluate("stats.writes")==writes
    assert session.locator("#pv-prefill").is_disabled()

@pytest.mark.parametrize("opts,reason",[
    ({"occupied":True},"Existing ticket"),({"account":"MOCK-002"},"account"),
    ({"oneClick":True},"is on"),({"oneClick":None},"unknown"),
    ({"draftOnly":False},"Non-submitting"),({"layoutVerified":False},"layout"),
    ({"contract":"SPXW270115C07000000"},"contract"),({"contract":"SPX270115P07000000"},"contract"),
    ({"contract":"SPX270115C07005000"},"contract"),({"contract":"SPX270122C07000000"},"contract"),
    ({"ask":1.26},"outside")])
def test_preflight_denial(session,opts,reason):
    begin(session,signal("SPX"),**opts)
    assert session.locator("#pv-prefill").is_disabled()
    assert reason in session.locator("#pv-why").inner_text()
    assert session.locator("#pv-card").is_visible()
    assert session.evaluate("stats.writes")==0
    if opts.get("occupied"): assert session.evaluate("inspectMock().draft.id")=="existing"

@pytest.mark.parametrize("change,reason",[
    ("tick+=2600","Expired"),("opts.oneClick=true","is on"),("opts.oneClick=null","unknown"),
    ("opts.ask=1.30","outside"),("opts.draftOnly=false","Non-submitting"),
    ("document.querySelector('#test-account').selectedIndex=1","account"),
    ("document.querySelector('#test-contract').value='QQQ261218C00726000'","contract"),
    ("document.querySelector('#test-terminal form').elements.quantity.value='1'","Existing ticket")])
def test_race_before_click(session,change,reason):
    begin(session)
    session.evaluate(change)
    assert reason in prefill(session)
    assert session.evaluate("stats.writes")==0

@pytest.mark.parametrize("field,value,label",[
    ("account",None,"account"),("id","SPXW270115C07000000","contract"),
    ("side","SELL TO CLOSE","side"),("quantity","1","quantity"),("type","MARKET","order type"),
    ("limit","1.26","limit"),("oneClick",None,"One-click")])
def test_readback_failure(session,field,value,label):
    begin(session,signal("SPX"),after=field,incorrect=value)
    msg=prefill(session)
    assert "STOP" in msg and label in msg and "No retry" in msg
    assert session.evaluate("stats.writes")==1

def test_no_retry_after_uncertain_write(session):
    begin(session,fail=True)
    assert "No retry" in prefill(session)
    session.evaluate("()=>emitSignals([signal])")
    assert session.locator("#pv-prefill").is_disabled()
    assert session.evaluate("stats.writes")==1

@pytest.mark.parametrize("issue",["stale","duplicate","superseded","changed","disconnected"])
def test_invalidated(session,issue):
    begin(session,signal(created=T-3000,market_time=T-3000) if issue=="stale" else signal())
    if issue=="duplicate": session.evaluate("()=>emitSignals([signal,{...signal,seq:2}])")
    if issue=="changed": session.evaluate("()=>emitSignals([{...signal,limit:1.22}])")
    if issue=="superseded": session.evaluate("()=>emitSignals([signal,{...signal,seq:2,signal_id:'paper-b-0'}])")
    if issue=="disconnected": session.evaluate("()=>emitSignals([],{connected:false})")
    assert session.locator("#pv-prefill").is_disabled()
    assert session.evaluate("stats.writes")==0

@pytest.mark.parametrize("markup,expected",[
    ('<button role="switch" aria-label="One-Click Trading" aria-checked="true">On</button>',"appears on"),
    ('<button role="switch" aria-label="One-Click Trading" aria-checked="false">Off</button>',"appears off"),
    ('<button role="switch" aria-label="One-Click Trading" hidden aria-checked="false">Off</button>',"unknown"),
    ('<div data-safe-draft="true">One-Click Trading off</div>',"unknown")])
def test_site_hints_never_unlock(page,markup,expected):
    setup(page,table(row(CODE))+markup)
    send(page,signal())
    done(page)
    msg=page.locator("#pv-why").inner_text()
    assert expected in msg and "no verified Vanquish account" in msg
    assert page.locator("#pv-prefill").is_disabled()
    page.evaluate("()=>{let b=document.querySelector('#pv-prefill');b.disabled=false;b.click()}")
    done(page)
    assert page.locator("#pv-prefill").is_disabled()
    assert len(page.evaluate("ops"))==2


def test_diagnostic_has_no_ticket_values(page):
    from test_vanquish_classes import fixture, read, CALL
    extra='<button role="switch" aria-label="One-Click Trading" aria-checked="false">Off</button>'
    extra+='<section><span>Hide Order Entry</span><span>Account PRIVATE_TEST</span>'
    extra+='<input value="SECRET_TEST"><button>Confirm and Send</button></section>'
    result=read(page,extra+fixture(),CALL)
    sample=result["fixture"]
    assert sample["draftControls"]==dict(oneClickHint="off",orderEntryMarker=True,ticketState="unknown",
                                         accountVerified=False,draftPathVerified=False)
    assert "PRIVATE_TEST" not in str(sample) and "SECRET_TEST" not in str(sample)
