"""Offline only. Playwright intercepts the whole page. No installed extension."""
import json
from pathlib import Path

import pytest
from test_vanquish_split import page
from test_order_preview import T, CODE, PANEL, signal, send, done
from test_dxtrade_observer import ROOT, SOURCE, URL, row, table
from test_ticket_diagnostics import panel
from test_vanquish_classes import fixture as split

DATA = json.loads((Path(__file__).parent/'fixtures/vanquish_observed_quotes_217.json').read_text())
ACCOUNT='<select aria-label="Account"><option>SIM01</option><option>SIM02</option></select>'
TICKET='<section>Hide Order Entry<span>Buy To Open 2 SPY DEC 18, 26 726 CALL @ 1.25 Limit</span><button>Confirm and Send</button></section>'
FIELDS=['root','expiry','strike','right','side','qty','type','limit']

def launch(page,s,html=None,account=ACCOUNT,clip='ok',start=True):
    page.goto(URL)
    html=html or table(row(s['instrument_id'],'1.31','1.35'))
    page.set_content(f'<div id="site">{account}{html}</div><aside>{PANEL}</aside>')
    page.add_style_tag(content=(ROOT/'style.css').read_text())
    page.add_style_tag(content="""aside {position:absolute;top:0;left:850px;width:338px}
      #site{width:830px} #site section {padding:0} #site th,#site td{font-size:9px}
      #site input {width:66px} #site td {min-width:24px}
      #site table{border-collapse:collapse} #dxtrade,#dx-paper{display:none}""")
    if 'optionChainNew__wrapper' in html:
        page.add_style_tag(content="""aside {left:1100px} #site{width:1080px} #site th,#site td{font-size:12px}""")
        page.locator(".viewport").evaluate("e=>e.scrollTop=550")
    page.evaluate("""([t,clip])=>{
      window.tick=t;Date.now=()=>window.tick;
      const location={protocol:'chrome-extension:',origin:window.location.origin};
      const site=document.querySelector('#site');
      window.current={url:window.location.href,id:17,active:true,windowId:5};
      window.touch=[];Object.defineProperty(window,'touches',{get:()=>touch.length});window.ops=[];window.writes=[];window.documentKey='one';
      for(const event of ['click','submit','input','change','keydown','pointerdown'])
        site.addEventListener(event,()=>touch.push(event),true);
      window.initial=site.innerHTML;
      const observer=new MutationObserver(list=>touch.push('mutations'));
      observer.observe(site,{subtree:true,childList:true,characterData:true,attributes:true});
      Object.defineProperty(navigator,'clipboard',{value:clip==='missing'?undefined:{
        writeText:async text=>{if(clip==='denied') throw Error(); writes.push(text);}
      }});
      const chrome={permissions:{request:async()=>true},tabs:{
        query:async()=>[current],get:async()=>current,
        onActivated:{addListener:fn=>window.activate=fn},
        onUpdated:{addListener:fn=>window.navigate=fn}},
        scripting:{executeScript:async({func,args})=>{
          ops.push(func.name);
          if(window.delay)await new Promise(r=>setTimeout(r,delay));
          const result=await func(...args);
          if(/SIM01|SIM02/.test(JSON.stringify(result))) throw Error('Leaked account');
          return [{result,documentId:documentKey}];
        }}};
    """ + SOURCE + """
      window.feed=(items,patch={})=>updateDxtradeSignals({seq:items.at(-1)?.seq||0,seen:items,
        book:Object.fromEntries(items.map(s=>[s.instrument_id,{instrument_id:s.instrument_id,
          underlying:s.underlying,eligible:true,contract:s.contract}])),paper:true,connected:true,
          source_ok:true,halt:false,mode:'Observer',targets:['MOCK-001'],wall:Date.now(),...patch});
      feed([]);
    }""",[T,clip])
    page.evaluate("document.querySelector('#dx-check').onclick()")
    page.locator('#dx-once').click(timeout=1500)
    if start:
        send(page,s)
        page.wait_for_function("()=>!document.querySelector('#pv-note').textContent.includes('Checking')",timeout=2600)

def button(page,key):
    return page.locator(f'button[data-field="{key}"]')

def click(page,key):
    button(page,key).click(timeout=1400)
    page.wait_for_timeout(10)

def locked(page):
    page.wait_for_function("()=>[...document.querySelectorAll('button[data-field]')].every(b=>b.disabled)",timeout=1600)
    assert page.locator('#pv-card').get_attribute('data-copy')=='off'
    assert page.locator('#pv-prefill').is_disabled()
    assert page.evaluate("touch.length===0 && ops.every(o=>o==='readDxtradeContract')")

@pytest.mark.parametrize('root',['SPY','QQQ','SPX','SPXW'])
@pytest.mark.parametrize('right',['C','P'])
def test_copy_each_field(page,root,right):
    s=signal(root,right)
    launch(page,s)
    assert 'Ask above signal limit' in page.locator('#pv-comparison').inner_text()
    for field in FIELDS:
        click(page,field)
    c=s['contract']
    assert page.evaluate('writes')==[root,c['expiration'],str(c['strike']),c['option_type'],'BUY TO OPEN','2','LIMIT','1.25']
    assert page.locator('#pv-limit').inner_text()=='$1.25'
    assert page.locator('#pv-prefill').is_disabled()
    done(page)
    assert page.evaluate("ops.every(o=>o==='readDxtradeContract')")

def test_observed_pairs(page):
    assert DATA['groupCount']==1 and len(DATA['quotes'])==80
    assert DATA['draftControls']==dict(oneClickHint='unknown',orderEntryMarker=True,
                                     accountVerified=False,draftPathVerified=False)
    for right in 'CP':
        s=signal(right=right)
        q=next(r for r in DATA['quotes'] if r['id']==s['instrument_id'])
        launch(page,s,table(row(q['id'],str(q['bid']),str(q['ask'])))+panel())
        obs=page.locator('#pv-comparison').inner_text()
        assert f"Bid ${q['bid']:.2f}" in obs and f"Ask ${q['ask']:.2f}" in obs
        assert 'freshness unverified' in obs
        assert page.locator('#pv-ticket').inner_text()=='Ticket empty'
        assert page.locator('.pv-match').all_inner_texts()==['Unknown']*8
        click(page,'limit')
        assert page.evaluate('writes')==['1.25']
        done(page)

@pytest.mark.parametrize('clip',['missing','denied'])
def test_select_when_clipboard_unavailable(page,clip):
    launch(page,signal(),clip=clip)
    click(page,'limit')
    assert page.evaluate("getSelection().toString()")=='1.25'
    assert page.evaluate('writes')==[]
    page.evaluate('tick+=2501')
    locked(page)
    assert page.evaluate("getSelection().toString()")==''

@pytest.mark.parametrize('action',[
    'tick+=2500','current.active=false',"current.url+='?other'","documentKey='two'",
    "current.windowId=3","activate({tabId:8,windowId:5})","navigate(17,{status:'loading'})",
    "document.querySelector('#site select').selectedIndex=1",
])
def test_context_change(page,action):
    launch(page,signal())
    assert button(page,'root').is_enabled()
    page.evaluate(action)
    locked(page)
    assert page.evaluate('writes')==[]

def test_click_before_background_check(page):
    launch(page,signal())
    page.evaluate("document.querySelector('#site select').selectedIndex=1")
    click(page,'strike')
    locked(page)
    assert page.evaluate('writes')==[]

@pytest.mark.parametrize('patch',[dict(targets=['MOCK-002']),dict(connected=False),dict(source_ok=False),
                                  dict(halt=True),dict(mode='Mock Automatic'),dict(client='other')])
def test_stream_changed(page,patch):
    s=signal()
    launch(page,s)
    page.evaluate('([s,p])=>feed([s],p)',[s,patch])
    locked(page)

def test_interrupted_async_copy(page):
    s=signal()
    launch(page,s)
    page.evaluate('window.delay=250')
    click(page,'qty')
    send(page,s,signal(seq=2,signal_id='paper-new-0'))
    page.wait_for_timeout(300)
    locked(page)
    assert page.evaluate('writes')==[]

def test_match_all_fields_and_unknown_account(page):
    launch(page,signal(),table(row(CODE))+TICKET)
    assert page.locator('.pv-match').all_inner_texts()==['Match']*8
    assert 'account unknown' in page.locator('#pv-account').inner_text()
    assert 'occupied' in page.locator('#pv-ticket').inner_text()
    page.locator('#pv-compare').click()
    done(page)
    click(page,'strike')
    assert page.evaluate('writes')==['726']

@pytest.mark.parametrize('new,fields',[
    ('Buy To Open 1 SPY DEC 18, 26 726 CALL @ 1.35 Limit',['qty','limit']),
    ('Sell To Close 2 SPY DEC 18, 26 726 PUT @ 1.25 Limit',['right','side']),
    ('Buy To Open 2 SPY DEC 21, 26 727 CALL @ 1.25 Limit',['expiry','strike']),
    ('Buy To Open 2 SPXW DEC 18, 26 726 CALL @ 1.25 Limit',['root']),
    ('Sell To Close 2 SPY DEC 18, 26 726 PUT Market',['right','side','type','limit']),
])
def test_ticket_mismatch(page,new,fields):
    html=TICKET.replace('Buy To Open 2 SPY DEC 18, 26 726 CALL @ 1.25 Limit',new)
    launch(page,signal(),table(row(CODE))+html)
    locked(page)
    assert [k for k in FIELDS if page.locator('#match-'+k).inner_text()=='Differs']==fields
    assert 'mismatch' in page.locator('#pv-copy-state').inner_text()
    done(page)

@pytest.mark.parametrize('html',[panel('SPY'),panel(disabled=False),'<section>Hide Order Entry<button>Confirm and Send</button></section>'])
def test_partial_or_unknown_ticket(page,html):
    launch(page,signal(),table(row(CODE))+html)
    locked(page)
    assert page.locator('.pv-match').all_inner_texts()==['Unknown']*8

def test_no_account_label(page):
    launch(page,signal(),account='')
    locked(page)
    assert 'account label' in page.locator('#pv-copy-state').inner_text()

def test_wrong_or_changed_contract(page):
    launch(page,signal('SPX'),table(row('SPXW270115C07000000')))
    locked(page)
    launch(page,signal())
    page.evaluate("""()=>{document.querySelector('#site td').textContent='SPY261218C00727000';}""")
    page.wait_for_function("()=>document.querySelector('#pv-card').dataset.copy==='off'")
    assert page.evaluate("writes.length===0 && touch.join(',')==='mutations'")

def test_market_exit_no_fake_limit(page):
    s=signal(action='SELL_TO_CLOSE',order_type='MARKET')
    html=TICKET.replace('Buy To Open','Sell To Close').replace('@ 1.25 Limit','Market')
    launch(page,s,table(row(CODE))+html)
    assert page.locator('.pv-match').all_inner_texts()==['Match']*8
    assert button(page,'limit').is_disabled()
    click(page,'type')
    click(page,'side')
    assert page.evaluate('writes')==['MARKET','SELL TO CLOSE']
    done(page)

def test_no_copy_from_historical_comparison(page):
    launch(page,signal(),table(row(CODE))+TICKET)
    page.evaluate('tick+=3000')
    locked(page)
    page.locator('#pv-compare').click()
    assert page.locator('.pv-match').all_inner_texts()==['Match']*8
    locked(page)
    done(page)

def test_no_route_manifest_and_worker():
    m=json.loads((ROOT/'manifest.json').read_text())
    assert m['version']=='2.3.0'
    assert m['permissions']==['sidePanel','storage','alarms','scripting']
    assert not any(p in m for p in ['content_scripts','host_permissions','externally_connectable'])
    assert 'clipboardRead' not in m['permissions'] and 'clipboardWrite' not in m['permissions']
    assert all(x not in SOURCE for x in ['.click(','.submit(','.dispatchEvent(','.execCommand(','chrome.runtime.sendMessage','fetch(','XMLHttpRequest','WebSocket('])

@pytest.mark.parametrize("summary,comparison",[
    ("","Match"),
    ("Buy To Open 2 SPY DEC 18, 26 726 CALL @ 1.25 Limit","Match"),
    ("Buy To Open 2 SPY DEC 18, 26 727 CALL @ 1.25 Limit","Unknown"),
])
def test_expanded_row_and_summary_must_agree(page,summary,comparison):
    names=['Spread','Symbol','Account','Side','Quantity','Expiration','Strike','Type','Order Type','Limit Price']
    terms=['Single','SPY','SIM01','Buy to Open','2','Dec 18, 26','726','Call','Limit','1.25']
    html='<section>Hide Order Entry<span>'+summary+'</span><table><tr>'
    html+=''.join(f'<th>{n}</th>' for n in names)+'</tr><tr>'
    html+=''.join(f'<td>{n}</td>' for n in terms)+'</tr></table><button>Confirm and Send</button></section>'
    launch(page,signal(),table(row(CODE))+html)
    assert page.locator('.pv-match').all_inner_texts()==[comparison]*8
    if comparison=='Unknown': locked(page)
    else: assert button(page,'strike').is_enabled()
    done(page)

def test_blurred_or_missing_label_blocks(page):
    launch(page,signal(),account='<span>Account SIM01</span><span>Account SIM02</span>')
    locked(page)
    launch(page,signal(),account='<span>Account SIM01</span>')
    click(page,'expiry')
    assert page.evaluate('writes')==['2026-12-18']
    done(page)

def test_stale_while_copy_checks(page):
    launch(page,signal())
    page.evaluate('window.delay=180')
    click(page,'strike')
    page.evaluate('tick+=2600')
    locked(page)
    page.wait_for_timeout(240)
    assert page.evaluate('writes')==[]

def test_forced_button_and_synthetic_click(page):
    launch(page,signal(),account='')
    locked(page)
    page.evaluate("""()=>{const b=document.querySelector('button[data-field]');b.disabled=false;b.click()}""")
    assert page.evaluate('writes')==[]
    done(page)

@pytest.mark.parametrize('right',['C','P'])
def test_reconstructed_chain_with_exported_prices(page,right):
    # The saved file contains prices and header checks, not full native markup.
    quotes={q['id']:q for q in DATA['quotes']}
    call,put=quotes[CODE],quotes[CODE.replace('C00','P00')]
    html=split()
    for old,new in zip(['1.52','1.53','1.21','1.22'],[call['bid'],call['ask'],put['bid'],put['ask']]):
        html=html.replace('>'+old+'<',f'>{new:.2f}<')
    page.set_viewport_size({'width':1500,'height':1000})
    try:
        s=signal(right=right)
        launch(page,s,html,account='<div>Account SIM01</div>')
        q=quotes[s['instrument_id']]
        observed=page.locator('#pv-comparison').inner_text()
        assert f"Bid ${q['bid']:.2f}" in observed and f"Ask ${q['ask']:.2f}" in observed,observed
        click(page,'right')
        page.wait_for_function("()=>writes.length===1",timeout=1500)
        assert page.evaluate('writes')==[s['contract']['option_type']]
        assert page.locator('#pv-limit').inner_text()=='$1.25'
        done(page)
    finally:
        page.set_viewport_size({'width':1200,'height':900})

def test_different_explicit_picker_selection(page):
    launch(page,signal(),start=False)
    page.evaluate("document.getElementById('dx-code').value='SPY261218P00726000'")
    send(page,signal())
    done(page)
    locked(page)
    assert 'Selected contract differs' in page.locator('#pv-copy-state').inner_text()

def test_symbol_edit_cannot_use_old_ticket_summary(page):
    before='<span>Buy To Open 2 SPY DEC 18, 26 726 CALL @ 1.25 Limit</span>'
    launch(page,signal(),table(row(CODE))+panel('QQQ',extra=before))
    locked(page)
    assert page.locator('.pv-match').all_inner_texts()==['Unknown']*8
    done(page)

def test_shorter_deadline_and_no_receipt_rearm(page):
    s=signal(signal_validity_seconds=.45)
    launch(page,s)
    assert button(page,'root').is_enabled()
    page.wait_for_timeout(550)
    locked(page)
    send(page,{**s,'_receipt':T+500})
    locked(page)
    assert 'Expired' in page.locator('#pv-note').inner_text()
