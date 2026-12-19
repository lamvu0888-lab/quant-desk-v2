"""Exercise the packaged panel controller with intercepted site and test-only Chrome APIs."""
from test_vanquish_demo import rig,browser,start,expect,CALL,PUT,table,row
import pytest

def view(p,name):
    p.locator('[data-view="'+name+'"]').click()

def mode(p,name):
    p.select_option('#qd-mode',name)

def test_compact_demo_to_lock(rig):
    p,s=rig
    expect(p.locator('#qd-mode')).to_be_visible()
    mode(p,'demo')
    view(p,'demo')
    p.locator('[data-demo=call]').click()
    expect(p.locator('#qd-demo-result')).to_contain_text('SPY')
    expect(p.locator('#qd-demo-result')).to_contain_text('verified')
    assert p.locator('#qd-simulate').is_disabled()
    mode(p,'simulation')
    for action in ['mes-long','mnq-short','put','last']:
        p.locator('[data-demo='+action+']').click()
        expect(p.locator('#qd-simulate')).to_be_enabled()
        p.locator('#qd-simulate').click()
        expect(p.locator('#qd-simulate')).to_be_disabled()
    p.locator('#qd-lock').click()
    expect(p.locator('#qd-unlock')).to_be_visible()
    assert p.locator('[data-demo=call]').is_disabled()
    assert p.locator('#qd-mode').is_disabled()
    p.locator('#qd-unlock').click()
    expect(p.locator('#qd-mode')).to_have_value('observer')
    assert p.locator('[data-demo=call]').is_disabled()
    view(p,'diagnostics')
    expect(p.locator('#qd-metrics')).to_contain_text('P95')
    assert p.evaluate('document.documentElement.scrollWidth<=innerWidth')

def test_checked_contract_demo(rig):
    p,s=start(rig)
    mode(p,'demo')
    view(p,'demo')
    p.select_option('#qd-env','vanquish')
    p.locator('#qd-sample').click()
    p.locator('[data-demo=custom]').click()
    expect(p.locator('#qd-demo-result')).to_contain_text('1.20')
    expect(p.locator('#qd-demo-result')).to_contain_text('1.25')
    expect(p.locator('#qd-demo-result')).to_contain_text(CALL)
    assert s.evaluate("initial===document.body.innerHTML")
    p.fill('#qd-strike','727')
    p.locator('[data-demo=call]').click()
    expect(p.locator('#qd-demo-result')).to_contain_text('Stopped')
    assert s.evaluate("initial===document.body.innerHTML")

def test_cancel_slow_context_and_revoke(rig):
    p,s=start(rig)
    mode(p,'inspector')
    view(p,'inspector')
    p.evaluate('window.delayTab=400')
    p.locator('#qd-pick').click()
    mode(p,'observer')
    p.wait_for_timeout(550)
    assert not p.evaluate("ops.some(([fn,m])=>fn==='qdInspect'&&m.op==='pick')")
    p.evaluate("revoke({origins:['https://trade.vanquishtrader.com/*']})")
    assert p.locator('#dx-picker').is_hidden()
    assert p.locator('#qd-sample').is_disabled()

def test_record_save_replay_and_roll_back(rig):
    from test_qd_inspect import CHAIN
    p,s=start(rig,table(row(CALL)+row(PUT))+CHAIN)
    mode(p,'inspector')
    view(p,'inspector')
    p.locator('#qd-pick').click()
    p.wait_for_function("ops.some(x=>x[0]==='qdInspect'&&x[1].op==='pick')")
    s.locator('input[type=search]').hover()
    expect(p.locator('#qd-element')).to_contain_text('Search symbol')
    p.locator('#qd-test-element').click()
    p.locator('#qd-save-element').click()
    expect(p.locator('#qd-inspect-note')).to_contain_text("Saved")
    mode(p,'learning')
    view(p,'builder')
    p.locator('#qd-record').click()
    expect(p.locator('#qd-pause')).to_be_enabled()
    # Only test-operator input, in the intercepted navigator.
    s.locator('input[type=search]').fill("SPY")
    s.locator('input[type=search]').blur()
    assert s.evaluate("touches.splice(0)") == ['focusin','input','change']
    for op in ['pause','resume','stop-record']:
        p.locator('#qd-'+op).click()
    expect(p.locator('#qd-steps')).to_contain_text('$symbol')
    p.fill('#qd-title','Chain test')
    p.locator('#qd-save-flow').click()
    expect(p.locator('#qd-edit')).to_be_enabled()
    p.locator('#qd-edit').click()
    p.locator('#qd-add').click()
    p.locator('#qd-save-flow').click()
    p.locator('#qd-rollback').click()
    expect(p.locator('#qd-steps .qd-row')).to_have_count(1)
    assert not p.evaluate("['PRIVATE','SPY','SIM01'].some(x=>JSON.stringify(mem).includes(x))")
    mode(p,'demo')
    view(p,'demo')
    p.select_option('#qd-env','vanquish')
    p.locator('#qd-sample').click()
    view(p,'builder')
    p.locator('#qd-step').click()
    expect(p.locator('#qd-trace')).to_contain_text('Step verified')
    p.locator('#qd-replay').click()
    expect(p.locator('#qd-trace')).to_contain_text('Exact contract matched')
    assert s.evaluate("initial===document.body.innerHTML")
    p.once('dialog',lambda dialog:dialog.accept())
    mode(p,'learning')
    p.locator('#qd-delete').click()
    expect(p.locator('#qd-edit')).to_be_disabled()

@pytest.mark.parametrize('missing',[False,True])
def test_paper_arrival_and_resolution_persist_after_expiry(rig,missing):
    from test_order_preview import signal,T
    p,s=rig
    p.evaluate("t=>{window.now=t; Date.now=()=>window.now}",T)
    s.evaluate("t=>Date.now=()=>t",T)
    start(rig,table(row(PUT) if missing else row(CALL)),code=None)
    event=signal(strategy='Synthetic',_sent=T-1)
    p.evaluate("""async s=>{
        const key=s.accounts[0];
        window.publish=async seen=>{
          const f={seq:seen.length,mode:"Observer",wall:now,now,connected:true,source_ok:true,
           targets:[key],paper:true,halt:false,events:[],orders:[],plans:["Paper"],sizes:[50000],
           policy:{age:2500},paused:[],accounts:{[key]:{id:key,positions:{},status:"ACTIVE",
              symbols:["SPY"],types:["LIMIT"]}},seen,book:{[s.instrument_id]:{
              instrument_id:s.instrument_id,underlying:"SPY",contract:s.contract,
              bid:1.2,ask:1.25,at:s.market_time,eligible:true}}};
          await stream(f,now);
          QDStudio.frame(f);mirror(seen);
        };
        window.stream=log.stream();
        window.ev=s;
        await publish([]);
    }""",event)
    p.locator('#pv-follow').click()
    p.evaluate("()=>publish([ev])")
    p.wait_for_function("mem['qd-journal-v1']?.rows[0]?.failed!==undefined",timeout=2500)
    r=p.evaluate("mem['qd-journal-v1'].rows[0]")
    assert r['outcome']==('mismatch' if missing else 'match'),(r,p.locator('#pv-note').text_content(),p.locator('#qd-status').text_content())
    assert r['arrival']==T and r['match']>=r['arrival'] and 'prepared' not in r
    if not missing:
        assert r['quote']==T
        expect(p.locator('#dx-picker')).to_have_value(CALL)
    p.evaluate("now+=8000")
    p.wait_for_timeout(260)
    assert p.evaluate("mem['qd-journal-v1'].rows[0].outcome")==r['outcome']
    assert not p.evaluate("JSON.stringify(mem).includes('MOCK-001')")
    assert s.evaluate("initial===document.body.innerHTML")

@pytest.mark.parametrize("symbol",["SPY","QQQ"])
def test_widget_panel_both_rights_and_mismatch(rig,symbol):
    from test_vanquish_widget import widget, CALL as widget_call
    code=widget_call.replace("SPY",symbol)
    p,s=start(rig,widget(symbol),code=code)
    mode(p,"demo")
    view(p,"demo")
    p.select_option("#qd-env","vanquish")
    p.locator("#qd-sample").click()
    p.locator("#qd-reveal").check()
    result=p.locator("#qd-demo-result")
    for action,id_,bid,ask in [
            ("custom",code,"5.27","5.49"),
            ("put",code.replace("C00722","P00722"),"0.01","0.02")]:
        p.locator("[data-demo="+action+"]").click()
        expect(result).to_contain_text(id_)
        expect(result).to_contain_text(bid)
        expect(result).to_contain_text(ask)
        expect(result).to_contain_text("freshness unverified")
        expect(result).to_contain_text("Native prefill blocked")
    assert s.evaluate("initial===document.body.innerHTML && touches.length===0")
    s.evaluate("document.querySelector('.multiasset-suggest__container input').value='SPX'")
    p.locator("[data-demo=custom]").click()
    expect(result).to_contain_text("Stopped")
    assert s.evaluate("touches.length===0")

def test_widget_read_only_record_save_and_replay(rig):
    from test_vanquish_widget import widget, CALL as widget_call, SEARCH
    p,s=start(rig,widget(),code=widget_call)
    mode(p,"inspector")
    view(p,"inspector")
    p.locator('#qd-pick').click()
    p.wait_for_function("ops.some(x=>x[0]==='qdInspect'&&x[1].op==='pick')")
    s.locator(SEARCH).hover()
    expect(p.locator('#qd-element')).to_contain_text("Add Symbol...")
    p.locator('#qd-test-element').click()
    p.locator('#qd-save-element').click()
    expect(p.locator('#qd-inspect-note')).to_contain_text("Saved")
    mode(p,"learning")
    view(p,"builder")
    p.locator('#qd-record').click()
    expect(p.locator('#qd-pause')).to_be_enabled()
    # Test operator only. The intermediate symbol is never confirmed.
    for symbol in ["QQQ","SPY"]:
        s.locator(SEARCH).fill(symbol)
        s.locator(SEARCH).blur()
    p.locator('#qd-stop-record').click()
    expect(p.locator('#qd-steps .qd-row')).to_have_count(1)
    expect(p.locator('#qd-steps')).to_contain_text('$symbol')
    p.fill('#qd-title','Active widget')
    p.locator('#qd-save-flow').click()
    expect(p.locator('#qd-edit')).to_be_enabled()
    assert not p.evaluate("['SPY','QQQ'].some(x=>JSON.stringify(mem).includes(x))")
    s.evaluate('touches.splice(0)')
    mode(p,'demo')
    view(p,'demo')
    p.select_option('#qd-env','vanquish')
    p.locator('#qd-sample').click()
    view(p,'builder')
    p.locator('#qd-replay').click()
    expect(p.locator('#qd-trace')).to_contain_text('Exact contract matched')
    assert s.evaluate("initial===document.body.innerHTML && !touches.length")


def test_widget_adaptive_panel_quote_and_conflict(rig):
    import json
    from test_vanquish_adaptive import adaptive, ACTIVE
    from test_vanquish_widget import CALL as exact
    p,s=start(rig,adaptive(),code=exact)
    mode(p,'demo')
    view(p,'demo')
    p.select_option('#qd-env','vanquish')
    p.locator('#qd-sample').click()
    for action,code,bid,ask in [('custom',exact,'5.27','5.49'),
                               ('put',exact.replace('C00722','P00722'),'0.01','0.02')]:
        p.locator('[data-demo='+action+']').click()
        for value in [code,bid,ask,'freshness unverified','Native prefill blocked']:
            expect(p.locator('#qd-demo-result')).to_contain_text(value)
    assert s.evaluate('initial===document.body.innerHTML && touches.length===0')
    # Fixture-only change. Keep the outer SPY marker and move the kit marker to QQQ.
    s.evaluate("""active=>{
        const labels=document.querySelectorAll('.widget-tab__container > div');
        labels[0].classList.remove(active); labels[2].classList.add(active);
        window.snapshot=document.body.innerHTML;
    }""",ACTIVE)
    view(p,'dashboard')
    p.locator('#dx-check').click()
    expect(p.locator('#dx-result')).to_contain_text("outer and inner active tabs")
    expect(p.locator('#dx-picker')).to_be_hidden()
    expect(p.locator('#dx-code')).to_have_value("")
    expect(p.locator('#dx-save')).to_be_visible()
    sample=p.evaluate("async()=>await (await fetch(document.getElementById('dx-save').href)).json()")
    assert sample['groups'][0]['widget']['reason']=="innerActive" and sample['quotes']==[]
    assert all(k not in json.dumps(sample) for k in ('SPY','QQQ','SIM01',ACTIVE))
    assert s.evaluate("snapshot===document.body.innerHTML && !touches.length && document.querySelectorAll('input')[1].value===''")
