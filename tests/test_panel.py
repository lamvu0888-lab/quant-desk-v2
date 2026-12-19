"""Render the extension UI with isolated Chrome and Native Messaging fixtures.
No install, gateway, external requests, website controls or Windows input.
"""
import os
from pathlib import Path
import re

import pytest
from playwright.sync_api import expect, sync_playwright

EXT = Path(__file__).resolve().parents[1] / "executor-extension"
PANEL = "https://panel.invalid/index.html"
HTML = (EXT / 'index.html').read_text()
ASSETS = re.findall(r'<script src="([^"]+)"', HTML)

HARNESS = r"""() => {
  const location = {protocol:"chrome-extension:",hash:window.location.hash,
                    origin:"chrome-extension://"+"a".repeat(32)};
  window.mem = {};
  window.requests = [];
  window.unexpected = [];
  window.frames = [];
  window.sent = [];
  window.allow = true;
  window.available = true;
  window.nativeStatus = {stage:"idle",terminal:false,pad:true,queue:0,error:"",n:0,latest:null};
  function events(){
    const listeners = new Set();
    return {
      addListener:f=>listeners.add(f),
      removeListener:f=>listeners.delete(f),
      fire:(...args)=>listeners.forEach(f=>f(...args))
    };
  }
  const changed = events();
  const area = {
    setAccessLevel:async()=>{}, get:async()=>structuredClone(mem),
    set:async data=>{
      const changes={};
      for(const [k,v] of Object.entries(data)) {
        changes[k]={oldValue:mem[k], newValue:v};
        mem[k]=structuredClone(v);
      }
      changed.fire(changes,"local");
    },
    remove:async k=>{delete mem[k]}
  };
  function mockNative(host) {
    if (!available) throw Error('Missing host');
    window.calls = (window.calls||0)+1;
    const onMessage=events(),onDisconnect=events();
    const port={
      onMessage,onDisconnect,
      disconnect:()=>{if(!port.closed){port.closed=true; onDisconnect.fire(port);}},
      postMessage:msg=>{
        if(port.closed)throw Error('Closed fixture');
        const {op,v,request}=msg;
        requests.push(structuredClone(msg));
        const reply={v,op,request,status:nativeStatus};
        if(op==="open")reply.fragment="e".repeat(64);
        if(op==="stop")nativeStatus.stage="stopped";
        if(op==="intent"){
          reply.accepted=true;
          nativeStatus.queue=1;
          nativeStatus.stage="pending";
        }
        queueMicrotask(()=>onMessage.fire(structuredClone(reply)));
      }
    };
    window.native=port;
    return port;
  }
  const chrome=window.chrome={
    permissions:{
      request:async d=>{requests.push({op:'permit',details:d}); return allow;},
      contains:async()=>allow,onRemoved:events()
    },
    storage:{local:area,onChanged:changed},
    tabs:{
      query:async()=>[],create:async o=>{
          if(o.url!=='http://127.0.0.1:8775/#'+'e'.repeat(64)||o.active!==true)unexpected.push('tab');
          nativeStatus.terminal=true;
          return {id:20};
        },
      get:async()=>null,onActivated:events(),onUpdated:events(),onRemoved:events(),onReplaced:events(),onDetached:events()
    },
    windows:{onFocusChanged:events()},
    scripting:{executeScript:async()=>{unexpected.push('injection');return [];}},
    runtime:{
      id:"a".repeat(32),getURL:v=>location.origin+"/"+v,
      getManifest:()=>({version:"2.4.0"}),
      sendMessage:async m=>{
        window.log??=QDLedger.create(area);
        await window.log.ready;
        return window.log.dispatch(m);
      },
      connect:()=>{
        const onMessage=events(),onDisconnect=events();
        frames.push(onMessage);
        return {onMessage,onDisconnect,postMessage:m=>sent.push(m.op),disconnect:()=>onDisconnect.fire()};
      },
      connectNative:mockNative
    }
  };
"""

@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get('QD_CHROMIUM_PATH'),
                              args=['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND'])
        yield b
        b.close()


@pytest.fixture
def view(browser, request):
    errors = []
    ctx = browser.new_context(offline=True,service_workers="block",viewport={"width":320,"height":840})
    def fulfil(route):
        url = route.request.url
        if url.split('#')[0] == PANEL:
            body=HTML.split('<script')[0]+'</body></html>'
            route.fulfill(content_type="text/html",body=body)
        elif url in {"https://panel.invalid/"+f for f in ("style.css","studio.css","pad-ui.css")}:
            route.fulfill(content_type='text/css',body=(EXT/url.rsplit('/',1)[-1]).read_text())
        else:
            errors.append("unexpected request")
            route.abort()
    ctx.route("**/*", fulfil)
    p=ctx.new_page()
    p.set_default_timeout(3000)
    p.on('pageerror',lambda e:errors.append(str(e)))
    p.on("websocket",lambda w:errors.append("unwanted socket"))
    p.goto(PANEL+getattr(request,'param',''))
    # Execute unchanged bundled controllers in load order, with isolated API substitutes.
    scripts='\n'.join((EXT/name).read_text() for name in ['ledger.js',*ASSETS])
    p.evaluate(HARNESS+scripts+"\n}")
    p.wait_for_function("() => !document.querySelector('#qd-mode').disabled")
    yield p
    assert not errors,errors
    assert p.evaluate("unexpected.length===0 && sent.length===0")
    assert p.locator('#pv-prefill').is_disabled()
    assert len(ctx.pages)==1
    ctx.close()


def test_legacy_views(view):
    p=view
    expect(p.locator('#pad-lab')).to_be_visible()
    expect(p.locator('#pad-demo')).to_be_disabled()
    expect(p.locator('#pad-connect')).to_be_enabled()
    assert p.evaluate("requests.length===0")
    p.locator('#pad-switch').click()
    expect(p.locator('#qd-mode')).to_have_value('observer')
    expect(p.locator('#dx-check')).to_be_visible()
    p.select_option('#qd-mode','demo')
    p.locator('[data-view=demo]').click()
    p.locator('[data-demo=call]').click()
    expect(p.locator('#qd-demo-result')).to_contain_text('SPY')
    expect(p.locator('#qd-demo-result')).to_contain_text('verified')
    p.select_option('#qd-mode','simulation')
    p.locator('[data-demo=mes-long]').click()
    expect(p.locator('#qd-simulate')).to_be_enabled()
    p.locator('#qd-simulate').click()
    expect(p.locator('#qd-simulate')).to_be_disabled()
    p.locator('#pad-switch').click()
    assert p.locator('#pad-lab').is_hidden()
    p.select_option('#qd-mode','observer')
    for name in ('profiles','inspector','builder','diagnostics','dashboard'):
        p.locator('[data-view='+name+']').click()
        expect(p.locator('#pane-'+name)).to_be_visible()
    p.locator('#pad-switch').click()
    assert p.locator('#pad-lab').is_visible()
    assert p.evaluate('requests.length===0')


@pytest.mark.parametrize("view",["#qd-gateway"],indirect=True)
def test_gateway_link(view):
    expect(view.locator('#pad-lab')).to_be_hidden()
    expect(view.locator('#qd-gateway')).to_be_visible()
    assert view.evaluate("requests.length===0")


def test_compact_layout(view):
    for w in (200,250,280,300,320,365,390,480,520,530,580,680,800,1024):
        view.set_viewport_size({'width':w,'height':820})
        assert view.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert view.evaluate("new Set([...document.querySelectorAll('[id]')].map(e=>e.id)).size===document.querySelectorAll('[id]').length")
    expect(view.locator('#pad-charts .pad-plot')).to_have_count(3)
    assert view.locator('#pad-charts .pad-scale').count()==0
    view.evaluate("document.getElementById('pad-connect').click()")
    assert view.evaluate("!requests.length")


@pytest.mark.parametrize("error",['allow','available'])
def test_connection_failure(view,error):
    view.evaluate("window."+error+"=false")
    view.locator("#pad-connect").click()
    expect(view.locator('#pad-host')).to_have_text('Offline')
    expect(view.locator('#pad-demo')).to_be_disabled()
    expect(view.locator('#pad-arm')).to_be_disabled()
    expect(view.locator('#pad-error')).not_to_have_text("—")
    assert view.evaluate("!requests.some(m=>m.op==='intent')")
    view.locator('#pad-switch').click()
    expect(view.locator('#dx-check')).to_be_visible()


def connect(p):
    p.locator('#pad-connect').click()
    expect(p.locator('#pad-host')).to_have_text('Ready')
    expect(p.locator('#pad-demo')).to_be_disabled()
    p.locator('#pad-open').click()
    expect(p.locator('#pad-demo')).to_be_enabled()
    expect(p.locator('#pad-arm')).to_be_disabled()
    assert p.evaluate("!requests.some(m=>m.op==='intent')")


@pytest.mark.parametrize('symbol,right,strike,side',[
    ('SPY','CALL',722,'SELL TO CLOSE'),
    ('QQQ','PUT',620,'SELL TO CLOSE'),
    ('SPX','CALL',7000,'BUY TO OPEN'),
    ('SPXW','PUT',7000,'BUY TO OPEN'),
])
def test_panel_intent(view,symbol,right,strike,side):
    p=view
    connect(p)
    p.select_option('#pad-symbol',symbol)
    p.select_option('#pad-right',right)
    p.select_option('#pad-side',side)
    p.fill('#pad-expiration','2027-01-22')
    p.fill('#pad-limit','1.17')
    p.locator('#pad-demo').click()
    p.wait_for_function("requests.some(m=>m.op==='intent')")
    m=p.evaluate("requests.filter(m=>m.op==='intent')")
    assert len(m)==1
    intent=m[0]['intent']
    assert intent['symbol']==symbol
    assert intent['code']==symbol+"270122"+right[0]+f"{strike*1000:08}"
    assert intent['order_side']==side
    assert intent['strike']==strike
    assert intent['quantity']==1
    assert intent['limit_price']==1.17
    assert intent['order_type']=='LIMIT'
    assert intent['environment']=='MOCK' and intent['source']=='Demo'
    assert intent['id'].startswith('demo-')
    assert intent['created']<=intent['received']<=intent['validated']<intent['expires']
    expect(p.locator('#pad-queue')).to_contain_text('1')
    expect(p.locator('#pad-demo')).to_be_disabled()
    expect(p.locator('#pad-switch')).to_be_disabled()


def test_invalid_limit_and_duplicate_click(view):
    p=view
    connect(p)
    p.fill('#pad-strike','721.5')
    p.select_option('#pad-symbol','SPXW')
    expect(p.locator('#pad-strike')).to_have_value("721.5")
    for text in ('1.123','0','-1',''):
        p.fill('#pad-limit',text)
        p.locator('#pad-demo').click()
        assert p.evaluate("!requests.some(m=>m.op==='intent')")
    p.fill('#pad-limit','1.20')
    p.evaluate("document.querySelector('#pad-demo').click()")
    assert p.evaluate("!requests.some(m=>m.op==='intent')")
    p.locator('#pad-demo').dblclick()
    p.wait_for_function("requests.some(m=>m.op==='intent')")
    assert p.evaluate("requests.filter(m=>m.op==='intent').length===1")


def test_emergency_lock(view):
    p=view
    connect(p)
    p.locator('#qd-lock').click()
    expect(p.locator('#qd-unlock')).to_be_visible()
    expect(p.locator('#pad-demo')).to_be_disabled()
    expect(p.locator('#pad-arm')).to_be_disabled()
    p.wait_for_function("requests.some(m=>m.op==='stop')")
    assert p.evaluate("!requests.some(m=>m.op==='intent')")
    p.locator('#qd-unlock').click()
    expect(p.locator('#qd-mode')).to_have_value('observer')
    assert p.evaluate("!requests.some(m=>m.op==='intent')")


@pytest.mark.parametrize("changed", [False, True])
def test_native_result_must_correspond_to_reserved_demo(view, changed):
    p=view
    connect(p)
    p.locator('#pad-demo').click()
    expect(p.locator('#pad-queue')).to_contain_text('1')
    p.evaluate("""changed=>{
      const i=requests.find(m=>m.op==='intent').intent;
      const code=changed?i.code.replace('SPY','QQQ'):i.code;
      nativeStatus.n=1;
      nativeStatus.queue=0;
      nativeStatus.stage='reset';
      nativeStatus.latest={mode:'C',id:i.id,code,verified_code:code,limit_price:i.limit_price,
        verified_limit:i.limit_price,ok:true,reason:'VERIFIED',ms:231.8,timing:{T10:Date.now()}};
    }""",changed)
    if changed:
        expect(p.locator('#pad-host')).to_have_text('Offline')
        expect(p.locator('#pad-verified')).to_have_text('—')
        expect(p.locator('#pad-error')).not_to_have_text('—')
    else:
        expect(p.locator('#pad-verified')).to_have_text('SPY270115C00722000 · $1.20')
        expect(p.locator('#pad-outcome')).to_contain_text('231.8 ms')
        expect(p.locator('#pad-charts .pad-scale')).to_have_count(1)
        expect(p.locator('#pad-demo')).to_be_disabled()


def test_long_comparison_labels_do_not_appear_as_current_readback(view, tmp_path):
    import json
    row=dict(code='SPXW270122P07000000',verified_code='SPXW270122P07000000',
             limit_price=1.2,verified_limit=1.2,ok=True,reason='VERIFIED')
    rows=[dict(row,id='demo-'+('x'*90)+str(i),mode=mode,ms=45678.88+i) for i,mode in enumerate('ABC')]
    def load_fixture():
        path=tmp_path / "synthetic.json"
        path.write_text(json.dumps(dict(version=1,rows=rows)))
        with view.expect_file_chooser() as event:
            view.locator('#pad-pick').click()
        event.value.set_files(path)
    load_fixture()
    expect(view.locator('#pad-charts .pad-scale')).to_have_count(3)
    expect(view.locator('#pad-samples')).to_contain_text('3 imported')
    expect(view.locator('#pad-verified')).to_have_text('—')
    expect(view.locator('#pad-id')).to_have_text('—')
    expect(view.locator('#pad-count')).to_have_text('0 / 0')
    expect(view.locator('#pad-export')).to_be_disabled()
    assert view.evaluate('document.documentElement.scrollWidth<=innerWidth && requests.length===0')
    rows[0]['verified_limit']=1.23
    load_fixture()
    expect(view.locator('#pad-error')).not_to_have_text('—')
    expect(view.locator('#pad-samples')).to_contain_text('3 imported')
    assert view.evaluate('requests.length===0')


def test_inspector_disabled_without_site_and_lock_roundtrip(view):
    p=view
    p.locator('#pad-switch').click()
    p.locator('[data-view=inspector]').click()
    expect(p.locator('#qd-pick')).to_be_disabled()
    p.select_option('#qd-mode','inspector')
    expect(p.locator('#qd-pick')).to_be_enabled()
    expect(p.locator('#qd-save-element')).to_be_disabled()
    p.locator('#qd-lock').click()
    expect(p.locator('#qd-pick')).to_be_disabled()
    p.locator('#qd-unlock').click()
    expect(p.locator('#qd-mode')).to_have_value('observer')
    expect(p.locator('#qd-pick')).to_be_disabled()
    p.locator('#pad-switch').click()
    expect(p.locator('#pad-connect')).to_be_enabled()


@pytest.mark.parametrize("scenario", ["fresh","stale","gap","disconnect","revoke","close","unobserved"])
def test_synthetic_paper_mirror_single_use(view,scenario):
    """Use a synthetic frame and the actual ledger. No authentication or network."""
    p=view
    connect(p)
    p.evaluate("""async()=>{
      const key="MOCK-001",code="SPY270115C00722000", now=Date.now();
      const contract={root:"SPY",multiplier:100,settlement:"PHYSICAL",expiration:"2027-01-15",strike:722,option_type:"CALL"};
      window.frame={seq:0,mode:"Observer",wall:now,now,connected:true,source_ok:true,targets:[key],paper:true,
        halt:false,events:[],orders:[],plans:["Paper"],sizes:[50000],paused:[],seen:[],book:{},
        policy:{age:2500,ttl:5000,score:60,spread:0.10,contracts:2,fee:0.65,liquidity:1,rr:1,adverse:0.01},
        accounts:{[key]:{id:key,positions:{},limits:{},status:"ACTIVE",symbols:["SPY"],types:["LIMIT"],
          equity:50000,room:1000,cash:50000,today:0}}};
      window.newItem=async scenario=>{
        const t=Date.now(), at=scenario==="stale"?t-9000:t-80;
        frame.seq=scenario==="gap"?2:1;
        frame.now=frame.wall=t;
        frame.seen=[{schema_version:"1.0",environment:"MOCK",execution_mode:"MOCK",source:"Paper snapshot",
          seq:frame.seq,signal_id:"paper-lab-0",instrument_id:code,contract,underlying:"SPY",permissions:["MOCK_LONG"],
          accounts:[key],action:"ENTER_CALL",quantity:1,order_type:"LIMIT",limit:1.2,created:at,
          market_time:at-100,signal_validity_seconds:5,reference_bid:1.2,reference_ask:1.25,maximum_entry_price:1.25,
          _sent:t-10,strategy:"Fixture",stop:718,target:735,underlying_price:722,score:85,regime:"Test"}];
        frame.book[code]={instrument_id:code,contract,underlying:"SPY",at:at-100,bid:1.2,ask:1.25,
          eligible:true,bid_size:2,ask_size:2,regime:"Test",spot:722};
        if(scenario!=="unobserved")await stream(frame,t);
        frames[0].fire(structuredClone(frame));
      };
      window.stream=log.stream();
      await stream(frame,now);
      frames[0].fire(structuredClone(frame));
    }""")
    expect(p.locator('#pad-arm')).to_be_enabled()
    p.locator('#pad-arm').click()
    expect(p.locator('#pad-demo')).to_be_disabled()
    expect(p.locator('#pad-arm')).to_have_attribute('aria-pressed','true')
    if scenario=='disconnect':
        p.evaluate('frames[0].fire({offline:true})')
    elif scenario=='revoke':
        p.evaluate('chrome.permissions.onRemoved.fire({permissions:["nativeMessaging"]})')
    elif scenario=='close':
        p.evaluate('chrome.tabs.onRemoved.fire(20)')
    else:
        p.evaluate("s=>newItem(s)",scenario)
    expect(p.locator('#pad-arm')).to_have_attribute('aria-pressed','false')
    intents=p.evaluate("requests.filter(m=>m.op==='intent')")
    if scenario=='fresh':
        assert len(intents)==1
        signal=intents[0]["intent"]
        assert signal['environment']=='MOCK' and signal['id']=='paper-lab-0'
        assert signal['order_side']=='BUY TO OPEN' and signal['limit_price']==1.2
        assert signal['reference_ask']==1.25 and signal['source']=='Paper snapshot'
        assert signal['code']=='SPY270115C00722000'
        assert 'MOCK-001' not in str(signal)
        p.evaluate('frames[0].fire(structuredClone(frame))')
        assert p.evaluate("requests.filter(m=>m.op==='intent').length===1")
    else:
        assert not intents


def test_pending_until_readback(view):
    p=view
    connect(p)
    p.locator('#pad-demo').click()
    expect(p.locator('#pad-queue')).to_contain_text('1')
    p.evaluate("nativeStatus.stage='verified'")
    expect(p.locator('#pad-stage')).to_have_text("Awaiting PAD readback")
    expect(p.locator('#pad-outcome')).to_have_text("Pending")
    expect(p.locator('#pad-verified')).to_have_text("—")
    expect(p.locator('#pad-demo')).to_be_disabled()
