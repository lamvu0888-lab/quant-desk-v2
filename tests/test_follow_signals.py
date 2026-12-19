"""Intercepted tab only. Follow must touch only Executor's own picker and fields."""
import json
import pytest
from test_assisted_entry import launch, locked, ACCOUNT
from test_dxtrade_observer import table, row
from test_order_preview import signal, send, done, CODE
from test_ticket_diagnostics import panel
from test_vanquish_split import page

def begin(p,s,html=None,account=ACCOUNT,start=True):
    launch(p,s,html=html,account=account,start=False)
    p.locator('#dx-once').click(timeout=1300)  # cancel the one-shot preview
    p.locator('#pv-follow').click(timeout=1300)
    if start:
        send(p,s)
        done(p)

def check_selected(p,s):
    code=s['instrument_id']
    assert p.locator('#pv-follow').get_attribute('aria-pressed')=='true'
    assert p.locator('#dx-picker').input_value()==p.locator('#dx-code').input_value()==code
    assert p.locator('#pv-stage').get_attribute('data-state')=='selected'
    assert p.locator('#pv-prefill').is_disabled()
    assert p.evaluate('touch.length===0 && writes.length===0')

def off(p):
    locked(p)
    assert p.locator('#pv-occ').is_disabled()
    assert p.locator('#pv-follow').get_attribute('aria-pressed')=='false'
    assert p.locator('#dx-picker').input_value()==''
    assert p.evaluate('writes.length===0')

@pytest.mark.parametrize('root',['SPY','QQQ','SPX','SPXW'])
@pytest.mark.parametrize('right',['C','P'])
def test_auto_match_and_occ(page,root,right):
    s=signal(root,right)
    begin(page,s,html=table(row(s['instrument_id']))+panel())
    check_selected(page,s)
    assert page.locator('#pv-ticket').inner_text()=='Ticket empty'
    assert page.locator('#pv-account').inner_text().endswith('account unknown')
    assert page.locator('#pv-limit').inner_text()=='$1.25'
    page.locator('#pv-occ').click()
    page.wait_for_function('()=>writes.length===1',timeout=1200)
    assert page.evaluate('writes')==[s['instrument_id']]
    done(page)

def test_switch_and_renew_on_new_id(page):
    a=signal()
    b=signal('QQQ','P',seq=2,signal_id='paper-fresh-0')
    begin(page,a,html=table(row(CODE)+row(b['instrument_id'])))
    check_selected(page,a)
    send(page,{**a,'_receipt':a['created']+100})
    check_selected(page,a)
    send(page,a,b)
    done(page)
    check_selected(page,b)
    assert page.locator('#pv-right').inner_text()=='PUT'
    page.locator('#pv-follow').click()
    off(page)

@pytest.mark.parametrize("why",["wrongroot","strike","expiry","right","ambiguous","crossed"])
def test_never_guess(page,why):
    s=signal('SPX')
    code=s['instrument_id']
    bad=dict(wrongroot=code.replace('SPX','SPXW'),strike=code.replace('7000000','7005000'),
             expiry=code.replace('270115','270122'),right=code.replace('C','P'))
    html=row(bad[why]) if why in bad else row(code)+row(code) if why=='ambiguous' else row(code,'1.21','1.20')
    begin(page,s,html=table(html+row(CODE)))
    off(page)
    assert 'site match rejected' in page.locator('#pv-note').inner_text().lower()

@pytest.mark.parametrize("scenario",["stale","repeat","gap","batch","overlap","edited","change","halt","switch","disconnect","stop","expire","picker","account"])
def test_interruptions(page,scenario):
    s=signal()
    new=signal(seq=2,signal_id="paper-next-0")
    begin(page,s,start=False)
    if scenario=='stale':
        send(page,{**s,"created":s['created']-5000,"market_time":s['created']-5100})
    elif scenario=='gap': send(page,new)
    elif scenario=='batch': send(page,s,new)
    elif scenario=='overlap':
        page.evaluate("window.delay=200")
        send(page,s)
        send(page,s,new)
        page.wait_for_timeout(330)
    else:
        send(page,s)
        done(page)
        check_selected(page,s)
        if scenario=='edited': page.evaluate("document.querySelector('#pv-qty').textContent='3'")
        if scenario=='picker': page.evaluate("document.querySelector('#dx-picker').value=''")
        if scenario=='repeat': send(page,s,{**s,'seq':2})
        if scenario=='change': send(page,{**s,'limit':1.23})
        if scenario=='halt': page.evaluate('s=>feed([s],{halt:true})',s)
        if scenario=='switch': page.evaluate('activate({tabId:999,windowId:5})')
        if scenario=='account': page.evaluate("document.querySelector('#site select').selectedIndex=1")
        if scenario=='disconnect': page.evaluate('s=>feed([s],{connected:false})',s)
        if scenario=='stop': page.locator('#pv-follow').click()
        if scenario=='expire':
            page.evaluate("tick+=3000")
            locked(page)
            assert page.locator('#dx-picker').input_value()==''
            assert page.locator('#pv-occ').is_disabled()
            assert page.locator('#pv-follow').get_attribute('aria-pressed')=='true'
            page.locator('#pv-follow').click()
    off(page)

def test_manual_choice_and_no_label(page):
    begin(page,signal(),account='',start=False)
    off(page)
    assert 'label' in page.locator('#pv-note').inner_text()
    launch(page,signal(),start=False)
    page.locator('#dx-once').click()
    page.evaluate("document.querySelector('#dx-code').value='QQQ261218P00620000'")
    page.locator('#pv-follow').click()
    assert page.locator('#dx-code').input_value()=='QQQ261218P00620000'
    assert 'Manual selection preserved' in page.locator('#pv-note').inner_text()
    off(page)

def ticket(account="SIM01",qty="2",price="1.25",side="Buy to Open",extra="",summary=""):
    heads=['Spread','Symbol','Account','Side','Quantity','Expiration','Strike','Type','Order Type','Limit Price']
    fields=['Single','SPY',account,f'<select><option>{side}</option></select>',
        f'<input type="number" value="{qty}">','Dec 18, 26','726','Call','Limit',
        f'<input type="text" value="{price}">'+extra]
    return ('<section>Hide Order Entry<span>'+summary+'</span><table><tr>'+
        ''.join(f'<th>{s}</th>' for s in heads)+'</tr><tr>'+
        ''.join(f'<td>{s}</td>' for s in fields)+'</tr></table><button>Confirm and Send</button></section>')

def report(p):
    return p.evaluate("""async()=>JSON.parse(await (await fetch(document.querySelector('#dx-survey-save').href)).text())""")

def test_report_with_blank_row(page):
    begin(page,signal(),html=table(row(CODE))+panel())
    d=report(page)
    assert d['ticketState']=='empty' and d['layout']=='entry' and d['confirm']=='disabled'
    assert d['namedSwitches']==0 and d['oneClickHint']=='unknown'
    assert d['fields']['symbol']==['text'] and d['fields']['account']==['blank']
    assert not d['accountVerified'] and not d['draftPathVerified']
    assert 'SIM01' not in str(d) and CODE not in str(d)
    check_selected(page,signal())

@pytest.mark.parametrize("change,reason",[
  ({},"8 of 8"),({"price":"1.28"},"Limit 1.28"),({"qty":"1"},"Quantity 1"),
  ({"side":"Sell to Close"},"Side SELL TO CLOSE"),
  ({"account":"SIM02"},"Account labels differ"),
  ({"extra":'<input type="hidden" value="PRIVATE">'},"unverified"),
  ({"summary":"Buy To Open 2 SPY DEC 18, 26 725 CALL @ 1.25 Limit"},"unverified")])
def test_editable_readback_and_diagnostic(page,change,reason):
    html=table(row(CODE))+ticket(**change)
    begin(page,signal(),html=html)
    d=report(page)
    assert d['layout']=='single-leg' and d['fields']['side']==['select']
    assert d['fields']['quantity']==['number'] and d['fields']['limit price'][0]=='text'
    assert d['ticketLabel']==('different' if 'account' in change else 'same')
    assert not any(k in json.dumps(d) for k in ['SIM0','SPY','PRIVATE','1.25','1.28','continuity','BUY TO OPEN'])
    if 'account' in change:
        assert reason in page.locator('#pv-note').inner_text()
        assert page.locator('#pv-card').is_hidden()
        assert len(page.evaluate('ops'))==1
    else:
        assert reason in page.locator('#pv-readback').inner_text()
    if change: off(page)
    else: check_selected(page,signal())

def test_tracker_survives_label_appearing_when_same(page):
    begin(page,signal(),html=table(row(CODE))+panel())
    check_selected(page,signal())
    page.evaluate("html=>document.querySelector('#entry').outerHTML=html",ticket())
    page.wait_for_function("()=>document.querySelector('#pv-readback').textContent.includes('8 of 8')",timeout=1500)
    assert 'labels agree' in page.locator('#pv-account').inner_text()
    assert page.locator('#pv-prefill').is_disabled()
    assert page.evaluate("touch.join(',')==='mutations' && writes.length===0")
