"""Local Chromium only. The broker origin is intercepted before any navigation.
Inject the shipped reader in a separate fixture document. No order service exists.
"""
import json
import os
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright, expect
from test_dxtrade_observer import ROOT, URL, table, row
from test_vanquish_classes import fixture as split, CALL, PUT

DATA=json.loads((Path(__file__).parent/"fixtures/vanquish_observed_quotes_217.json").read_text())
QUOTES={r["id"]:r for r in DATA["quotes"]}
ACCOUNT='<select aria-label="Account"><option>SIM01</option><option>SIM02</option></select>'
TICKET='<section>Hide Order Entry<span>Buy To Open 1 SPY DEC 18, 26 662 CALL @ 66.31 Limit</span><button>Confirm and Send</button></section>'

@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=os.getenv('QD_CHROMIUM_PATH'),args=['--no-sandbox'])
        yield b
        b.close()

@pytest.fixture
def rig(browser,request):
    studio=request.module.__name__.endswith("test_executor_studio")
    ctx=browser.new_context(viewport={"width":1300,"height":930})
    attempted=[]
    def intercept(route):
        if route.request.resource_type!='document':
            attempted.append(route.request.resource_type)
        route.fulfill(status=200,content_type='text/html',body='<body></body>')
    ctx.route('**/*',intercept)
    panel=ctx.new_page()
    # Both test documents share a fully intercepted origin for the fixture bridge.
    # A second Window runs the serialized function in its own DOM, like an injection.
    panel.goto(URL+"__intercepted_panel")
    with panel.expect_popup() as opened:
        panel.evaluate("url=>{window.testSite=window.open(url)}",URL)
    site=opened.value
    site.wait_for_load_state()
    panel.set_viewport_size(dict(width=355,height=870))
    panel.set_default_timeout(3500)
    errors=[]
    panel.on("pageerror",lambda e: errors.append(str(e)))
    html=(ROOT/"index.html").read_text().split("<script")[0]
    panel.set_content(html.replace('<link rel="stylesheet" href="style.css" />','').replace('<link rel="stylesheet" href="studio.css" />','')+'</body></html>')
    panel.add_style_tag(content=(ROOT/'style.css').read_text())
    if studio:
        panel.add_style_tag(content=(ROOT/'studio.css').read_text())
    panel.evaluate('(flag)=>window.useStudio=flag',studio)
    scripts='\n'.join((ROOT/name).read_text() for name in ['tradovate.js','dxtrade.js','link.js','ui.js']+(['ledger.js','flow.js','inspect.js','studio.js'] if studio else []))
    panel.evaluate("""()=>{
      window.current={active:true,url:'https://trade.vanquishtrader.com/',id:17,windowId:5};
      window.ops=[];window.sent=[];window.docKey='doc';window.grants=[];window.allowed=true;
      const location={protocol:'chrome-extension:'};
      window.mem={};
      const area={setAccessLevel:async()=>{},get:async()=>structuredClone(mem),set:async d=>Object.assign(mem,structuredClone(d)),
          remove:async k=>{delete mem[k]}};
      const chrome={storage:{local:area,onChanged:{addListener:f=>window.changed=f}},tabs:{query:async()=>[current],get:async()=>{if(window.delayTab)await new Promise(r=>setTimeout(r,delayTab));return current},
        onActivated:{addListener:f=>window.activate=f},onUpdated:{addListener:f=>window.navigate=f},
        onRemoved:{addListener:f=>window.removed=f}},
        windows:{onFocusChanged:{addListener:f=>window.focusChange=f}},
        permissions:{onRemoved:{addListener:f=>window.revoke=f},request:async o=>{grants.push(o.origins);return allowed}},
        runtime:{sendMessage:async m=>{window.log??=QDLedger.create(area);await window.log.ready;return window.log.dispatch(m)},connect:()=>({onMessage:{addListener:f=>window.incoming=f},onDisconnect:{addListener(){}},
          postMessage:m=>sent.push(m.op)})},
        scripting:{executeScript:async({func,args,target})=>{
          ops.push([func.name,args[0],target.tabId,!!args[3]]);
          if(window.waitMs) await new Promise(r=>setTimeout(r,waitMs));
          if(window.blockRead)throw Error('permission revoked');
          if(func.name!=='readDxtradeContract'&&!(useStudio&&func.name==='qdInspect')) throw Error("unexpected injection");
          const result=await testSite.Function('args','return ('+func.toString()+')(...args)')(args);
          if(window.override)Object.assign(result,override);
          return [{result,documentId:docKey,frameId:0}];
        }}};
    """+scripts+"""
    window.mirror=items=>updateDxtradeSignals({seq:items.at(-1)?.seq||0,seen:items,
      book:Object.fromEntries(items.map(s=>[s.instrument_id,{instrument_id:s.instrument_id,
      underlying:s.underlying,eligible:true,contract:s.contract}])),paper:true,connected:true,
      source_ok:true,halt:false,mode:'Observer',targets:['MOCK-001'],wall:Date.now()});
    }""")
    yield panel,site
    assert not errors,errors
    assert not attempted,attempted
    assert panel.evaluate('sent.length===0 && ops.every(x=>(x[0]==="readDxtradeContract" || (useStudio && x[0]==="qdInspect")) && x[2]===17)')
    assert panel.evaluate('grants.every(g=>g.length===1 && g[0]==="https://trade.vanquishtrader.com/*")')
    assert site.evaluate("!window.touches || !touches.length")
    assert panel.locator('#pv-prefill').is_disabled()
    ctx.close()

def start(rig,html=None,code=CALL,account=ACCOUNT):
    p,s=rig
    s.set_content(account+(html or table(row(CALL)+row(PUT))))
    if s.locator('.viewport').count():
        s.locator('.viewport').evaluate("e=>e.scrollTop=550")
    s.evaluate("""()=>{
      window.touches=[];
      for(const t of ['click','input','change','submit','keydown','pointerdown','focusin'])
        document.addEventListener(t,e=>touches.push(t),true);
      window.initial=document.body.innerHTML;
    }""")
    p.locator('#dx-check').click()
    expect(p.locator('#dx-check')).to_be_enabled()
    if code:
        pick(p,code)
    return p,s

def pick(p,code):
    p.locator('#dx-picker').select_option(value=code)
    expect(p.locator('#dx-picker')).to_be_enabled()
    expect(p.locator('#demo-id')).to_have_text(code)
    expect(p.locator('#demo-cycle')).to_be_enabled()

def press(p,kind):
    p.locator('#demo-'+kind).click()
    expect(p.locator('#dx-demo')).to_have_attribute('aria-busy','false',timeout=6000)

def report(p):
    return p.evaluate("async()=>await (await fetch(document.getElementById('demo-save').href)).json()")

def stopped(p):
    expect(p.locator('#demo-note')).to_have_attribute('data-tone','error')
    assert not p.locator('#demo-events>div').count()
    assert p.locator('#demo-save').is_hidden()

@pytest.mark.parametrize('root',['SPY','QQQ','SPX','SPXW'])
@pytest.mark.parametrize('right',['C','P'])
def test_manual_roundtrip(rig,root,right):
    code=(CALL if right=='C' else PUT).replace('SPY',root)
    html=split().replace('• SPY','• '+root)
    if root=='SPX':
        html=html.replace('<li ', '<li data-option-root="SPX" ')
    p,s=start(rig,html,code)
    assert p.locator('#demo-sell').is_disabled()
    assert p.locator('#demo-'+('put' if right=='C' else 'call')).is_disabled()
    assert root+' · 2026-12-18 · 726' in p.inner_text('#demo-name')
    # Deliberately change both prices since selection to detect any cached or neighbor read.
    q=QUOTES[CALL if right=='C' else PUT]
    pane,index=(0,3) if right=='C' else (2,0)
    def quote(b,a):
        s.evaluate("""([pane,i,b,a])=>{
          const row=document.querySelectorAll('table.table--main')[pane].rows[36];
          row.cells[i].textContent=b; row.cells[i+1].textContent=a;
          window.initial=document.body.innerHTML;
        }""",[pane,index,f'{b:.2f}',f'{a:.2f}'])
    quote(q['bid'],q['ask'])
    press(p,'call' if right=='C' else 'put')
    assert p.locator('#demo-cycle').is_disabled()
    assert p.locator('#demo-sell').is_enabled()
    assert s.evaluate('initial===document.body.innerHTML')
    quote(0.83,0.85)
    press(p,'sell')
    r=report(p)
    assert r['contract']==code and not r['submitted'] and not r['quoteTimeVerified']
    assert [x['price'] for x in r['legs']]==[q['ask'],0.83]
    assert [x['side'] for x in r['legs']]==['Buy to open','Sell to close']
    assert p.evaluate('ops.slice(-2).every(x=>x[1]===document.querySelector("#dx-code").value && x[3])')
    assert p.evaluate('grants.length')==2
    assert s.evaluate('initial===document.body.innerHTML')
    assert 'SIM01' not in json.dumps(r) and 'continuity' not in json.dumps(r)
    assert p.locator('#demo-sell').is_disabled()
    assert p.locator('#demo-cycle').is_enabled()
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")

def test_two_independent_samples(rig):
    p,s=start(rig,table(row(CALL,'0.76','0.77'))+TICKET)
    p.locator('#demo-cycle').click()
    expect(p.locator('#demo-events>div')).to_have_count(1)
    assert p.locator('#demo-cycle').is_disabled()
    assert p.locator('#demo-sell').is_disabled()
    s.evaluate("""()=>{document.querySelector('td:nth-child(2)').textContent='0.73'}""")
    expect(p.locator('#demo-events>div')).to_have_count(2,timeout=5000)
    r=report(p)
    assert [l['price'] for l in r['legs']]==[0.77,0.73]
    assert all('differs' in l['ticket'] for l in r['legs'])
    assert '-$4.00' in p.inner_text('#demo-total')
    assert p.evaluate('ops.length')==4
    assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert '662 CALL' not in json.dumps(r) and '66.31 Limit' not in json.dumps(r)
    assert s.evaluate("document.querySelector('section').innerText.includes('66.31')")
    if os.getenv('DEMO_SCREEN'):
        p.locator('#dx-demo').screenshot(path=os.getenv('DEMO_SCREEN'))
    press(p,'clear')
    assert p.locator('#demo-save').is_hidden()

def test_chain_unique_ids_from_historical_export(rig):
    assert len(QUOTES)==80
    grid=table(''.join(row(c,str(q['bid']),str(q['ask'])) for c,q in QUOTES.items()))
    p,s=start(rig,'<style>th{position:sticky;top:0;background:white}</style>'+grid,None,account='')
    assert set(p.evaluate("Array.from(document.querySelector('#dx-picker').options,o=>o.value).filter(Boolean)"))==set(QUOTES)
    for c in [CALL,PUT]:
        s.locator("tr",has_text=c).evaluate("el=>el.scrollIntoView({block:'center'})")
        pick(p,c)
        press(p,'call' if c==CALL else 'put')
        press(p,'sell')
        assert [l['price'] for l in report(p)['legs']]==[QUOTES[c]['ask'],QUOTES[c]['bid']]

@pytest.mark.parametrize('change',[
    "current.active=false","current.windowId=6","current.url+='elsewhere'","docKey='other'",
    "override={code:'SPXW261218C00726000'}","override={capturedAt:Date.now()-6000}",
    "override={bid:0}","blockRead=true","override={labelCheck:'different'}",
    "override={code:'SPY261221C00726000'}","override={code:'SPY261218P00726000'}",
    "override={code:'SPY261218C00727000'}"])
def test_host_or_contract_changed(rig,change):
    p,s=start(rig)
    p.evaluate(change)
    press(p,'call')
    stopped(p)

@pytest.mark.parametrize('content',[row(CALL)+row(CALL),row(CALL,'','1.23'),row(CALL,'1.36','1.24'),
    row(PUT),row('SPY261221C00726000'),row('SPY261218C00727000'),row('SPXW261218C00726000'),
    row(CALL)+'<div style="position:fixed;inset:0;background:red"></div>'])
def test_quote_failure(rig,content):
    p,s=start(rig)
    s.set_content(ACCOUNT+table(content))
    press(p,'call')
    stopped(p)

def test_spx_is_not_spxw(rig):
    code=CALL.replace('SPY','SPX')
    p,s=start(rig,table(row(code)),code)
    s.set_content(ACCOUNT+table(row(code.replace('SPX','SPXW'))))
    press(p,'call')
    stopped(p)

def test_account_change(rig):
    p,s=start(rig)
    s.evaluate("document.querySelector('select').selectedIndex=1")
    press(p,'call')
    stopped(p)

def test_failed_exit_never_reuses_first_bid(rig):
    p,s=start(rig)
    p.locator('#demo-cycle').click()
    expect(p.locator('#demo-events>div')).to_have_count(1)
    s.set_content(ACCOUNT+table(row(PUT)))
    expect(p.locator('#demo-note')).to_have_attribute('data-tone','error',timeout=4800)
    assert len(report(p)['legs'])==1 and p.locator('#demo-total').is_hidden()
    assert 'No exit recorded' in p.inner_text('#demo-note')

def test_stop_during_wait(rig):
    p,s=start(rig)
    p.locator('#demo-cycle').click()
    expect(p.locator('#demo-events>div')).to_have_count(1)
    press(p,'clear')
    p.wait_for_timeout(2200)
    assert p.evaluate('ops.length')==3
    assert p.locator('#demo-save').is_hidden()

def test_changed_selection_drops_pending_result(rig):
    p,s=start(rig)
    p.evaluate('waitMs=250')
    p.locator('#demo-call').click()
    pick(p,PUT)
    assert p.locator('#demo-events>div').count()==0
    assert p.locator('#demo-call').is_disabled() and p.locator('#demo-sell').is_disabled()
    assert p.locator('#demo-put').is_enabled()

def test_no_permission_no_demo(rig):
    p,s=rig
    p.evaluate("allowed=false")
    start(rig,code=None)
    assert 'not granted' in p.inner_text('#dx-result')
    assert not p.locator('#dx-demo button:enabled:visible').count()

def test_browser_context_clears(rig):
    p,s=start(rig)
    press(p,"call")
    p.evaluate("activate({tabId:88,windowId:5})")
    assert not p.locator('#dx-demo button:enabled:visible').count()
    assert p.locator('#demo-save').is_hidden()
    assert p.locator('#demo-contract').is_hidden()
    p.select_option('#dx-target','demo')
    assert p.locator('#dx-demo').is_hidden()

def test_empty_and_occupied_tickets(rig):
    from test_ticket_diagnostics import panel
    p,s=start(rig,table(row(CALL))+panel())
    press(p,'call')
    assert "empty" in report(p)['legs'][0]['ticket']
    assert s.evaluate("initial===document.body.innerHTML")
    s.set_content(ACCOUNT+table(row(CALL))+panel("SPY"))
    press(p,'sell')
    assert "occupied" in report(p)['legs'][1]['ticket']
    assert s.evaluate("document.querySelector('input[type=text]').value==='SPY'")

def test_all_80_saved_spy_pairs_in_split_chain(rig):
    """Put each historical value in its matching pane. Missing quotes stay blank.
    Widen the fixture's viewport to exercise every saved strike without scrolling.
    """
    p,s=rig
    s.set_viewport_size(dict(width=1310,height=1600))
    p,s=start(rig,split().replace('height:655px','height:1360px'),code=None)
    s.evaluate("""quotes=>{
      const grids=document.querySelectorAll("table.table--main");
      for(let i=0;i<grids[1].rows.length;i++){
        const strike=+grids[1].rows[i].cells[0].innerText;
        for(const [side,pane,j] of [['C',0,3],['P',2,0]]){
          const id='SPY261218'+side+String(strike*1000).padStart(8,'0');
          const q=quotes[id], cells=grids[pane].rows[i].cells;
          cells[j].textContent=q?q.bid.toFixed(2):'—';
          cells[j+1].textContent=q?q.ask.toFixed(2):'—';
        }
      }
      window.initial=document.body.innerHTML;
      window.changes=0;
      new MutationObserver(m=>changes+=m.length).observe(document.body,
        {attributes:true,childList:true,subtree:true,characterData:true});
    }""",QUOTES)
    p.locator('#dx-check').click()
    expect(p.locator('#dx-check')).to_be_enabled()
    offered=p.evaluate("Array.from(document.querySelector('#dx-picker').options,o=>o.value).filter(Boolean)")
    assert len(offered)==80 and set(offered)==set(QUOTES)
    for code in offered:
        q=QUOTES[code]
        pick(p,code)
        press(p,'call' if code[-9]=='C' else 'put')
        expect(p.locator('#demo-sell')).to_be_enabled()
        press(p,'sell')
        r=report(p)
        assert r['contract']==code and r['submitted'] is False
        assert [l['price'] for l in r['legs']]==[q['ask'],q['bid']],code
        assert all((l['bid'],l['ask'])==(q['bid'],q['ask']) for l in r['legs'])
    assert p.evaluate('ops.filter(x=>x[3]).length')==160
    assert s.evaluate('changes===0 && initial===document.body.innerHTML && touches.length===0')

def test_late_quote_cannot_record_or_auto_retry(rig):
    p,s=start(rig)
    p.evaluate("waitMs=2800")
    press(p,'cycle')
    stopped(p)
    p.wait_for_timeout(600)
    assert p.evaluate('ops.length')==3
    stopped(p)

def test_watchlist_price_blocked_when_headers_scrolled_away(rig):
    p,s=start(rig,table(row(CALL)))
    s.evaluate("""()=>{
      const row=document.querySelector('td').parentElement;
      const spacer=document.createElement('tr');
      spacer.style.height='1200px';
      row.before(spacer);
      row.scrollIntoView({block:'center'});
    }""")
    press(p,'call')
    stopped(p)

def test_paper_selection_cannot_arm_demo(rig):
    from test_order_preview import T,signal
    from test_ticket_diagnostics import panel
    p,s=rig
    for page in [p,s]: page.evaluate("t=>{Date.now=()=>t}",T)
    p.evaluate("mirror([])")
    start(rig,table(row(CALL))+panel(),None)
    p.locator('#pv-follow').click()
    expect(p.locator('#pv-follow')).to_have_attribute('aria-pressed','true')
    p.evaluate("s=>mirror([s])",signal())
    expect(p.locator('#pv-stage')).to_have_attribute('data-state','selected')
    assert p.locator('#dx-picker').input_value()==CALL
    assert not p.locator('#dx-demo button:enabled:visible').count()
    assert p.locator('#demo-save').is_hidden()
    assert p.locator('#pv-limit').inner_text()=='$1.25'
    p.locator('#pv-follow').click()

def test_demo_does_not_generate_paper_signal(rig):
    p,s=rig
    p.evaluate("mirror([])")
    start(rig)
    press(p,'call')
    p.evaluate("mirror([])")
    press(p,'sell')
    assert len(report(p)['legs'])==2
    assert p.locator('#pv-card').is_hidden()
    assert p.locator('#pv-follow').get_attribute('aria-pressed')=='false'
    assert p.evaluate('sent.length')==0
