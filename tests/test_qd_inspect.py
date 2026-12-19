"""Intercepted, separate Chromium DOM. No connection to a broker or personal profile."""
import json
from pathlib import Path

import pytest
from test_dxtrade_observer import URL
from test_vanquish_classes import fixture
from test_vanquish_split import page

SOURCE = Path(__file__).resolve().parents[1] / "executor-extension" / "inspect.js"
TOKEN = "a" * 36
CHAIN = """
<div class="optionChainNew__wrapper">
<button role="tab" type="button" aria-selected="true">Options</button>
<label>Search symbol<input aria-label="Search symbol" type="search" id="symbol-search"
  data-testid="symbol-search" class="symbol-search private-9999" data-token="PRIVATE997"></label>
<select aria-label="Expiration"><option>Dec 18, 26</option><option>Dec 21, 26</option></select>
</div>"""
TICKET = """
<section aria-label="Order Entry">
<label>Quantity<input type="number" value="777" aria-label="Quantity"></label>
<label>Account<input type="text" aria-label="Account" value="PRIVATE997"></label>
<button type="submit">Confirm and Send</button>
</section>"""


def launch(p, html=CHAIN, url=URL):
    assert SOURCE.is_file(), "No scoped element inspector is packaged"
    p.goto(url)
    p.set_content(html)
    p.evaluate("()=>{"+SOURCE.read_text()+"""
        window.inspect=req=>qdInspect(req);
        window.touches=[];
        for(const name of ["click","submit","change","keydown","input","focusin"])
          document.addEventListener(name,()=>touches.push(name),true);
        window.original=document.body.innerHTML;
    }""")


def call(p, op, token=TOKEN, **kw):
    return p.evaluate("req=>inspect(req)",dict(op=op,token=token,**kw))


def pick(p, selector):
    p.mouse.move(1000,835)
    p.evaluate("token=>{window.pick=inspect({op:'pick',token})}",TOKEN)
    p.locator(selector).first.hover(timeout=1600)
    result=p.evaluate("""()=>Promise.race([pick,new Promise(r=>setTimeout(()=>r({ok:false,error:'timeout'}),2000))])""")
    assert result["ok"],result
    return result["element"]


def test_readonly_pick_and_highlight(page):
    launch(page)
    element=pick(page,'input')
    assert element["field"]=="symbol" and element["name"]=="Search symbol"
    assert len(element["selectors"])>=2 and element["data"]=={"data-testid":"symbol-search"}
    assert 'private' not in json.dumps(element).lower()
    assert call(page,"test",element=element)["confidence"]==1
    assert call(page,"highlight",element=element)["ok"]
    assert page.evaluate("!touches.length && document.elementFromPoint(5,5)?.hasAttribute('inert')!==true")
    call(page,"cancel")
    assert page.evaluate("!touches.length && original===document.body.innerHTML")


def test_explicit_passive_recording(page):
    launch(page,CHAIN+TICKET)
    assert not call(page,"drain")["ok"]
    assert call(page,"record")["ok"]
    page.locator('input[type=search]').fill("SPY")
    page.locator('input[type=search]').blur()
    assert call(page,"pause")["ok"]
    page.locator('select').press('ArrowDown')
    assert not call(page,"resume",token="b"*36)["ok"]
    assert call(page,"resume")["ok"]
    page.locator('select').press('ArrowUp')
    page.locator('input[type=number]').fill("244")
    page.locator('input[type=number]').blur()
    page.locator('input[aria-label=Account]').fill("PRIVATE888")
    page.locator('input[aria-label=Account]').blur()
    page.locator('button[role=tab]').click()
    page.evaluate("document.querySelector('select').dispatchEvent(new Event('change',{bubbles:true}))")
    result=call(page,"stop")
    assert result["ok"],result
    assert [(s["field"],s["action"]) for s in result["steps"]]==[
        ("symbol","enter"),("expiration","select"),("quantity","verify"),("chain","navigate")]
    assert not any(token in json.dumps(result) for token in ["244","SPY","PRIVATE","777","Dec 18"])
    assert not call(page,"drain")["ok"]


def test_moved_and_ambiguous_controls(page):
    launch(page)
    item=pick(page,'input')
    page.evaluate("document.querySelector('input').removeAttribute('id')")
    resolved=call(page,'test',element=item)
    assert resolved['ok'] and resolved['recovered'] and resolved['confidence']>=.9
    page.evaluate("document.querySelector('label').after(document.querySelector('label').cloneNode(true))")
    ambiguous=call(page,'test',element=item)
    assert not ambiguous['ok'] and "ambiguous" in ambiguous['error'].lower()
    assert not call(page,"test",element={**item,"selectors":["#account",":has(*)"]})["ok"]


def test_open_shadow_and_ticket_redaction(page):
    launch(page,'<div id="host"></div>'+TICKET)
    page.evaluate("html=>{document.getElementById('host').attachShadow({mode:'open'}).innerHTML=html}", CHAIN)
    item=pick(page,'input[type=search]')
    assert item["shadow"]=="open" and call(page,'test',element=item)['ok']
    qty=pick(page,'input[type=number]')
    assert qty["scope"]=="ticket" and qty["field"]=="quantity"
    result=call(page,'resolve',element=qty)
    assert result["ok"] and not result.get("value")
    assert "777" not in json.dumps(result)
    page.evaluate("document.querySelector('input[type=number]').id='quantity'")
    assert not call(page,'resolve',element=qty)["ok"]


def test_split_heading_scope_and_dynamic_strike(page):
    launch(page,fixture())
    item=pick(page,'.optionChainNew__grid_head.optionChainNew__grid_calls th:nth-child(4)')
    assert item["field"]=="quote" and item["text"]=="Bid"
    assert "calls" in item["pane"] and call(page,"test",element=item)["ok"]
    strike=pick(page,'.optionChainNew__gridsContainer .optionChainNew__grid_strike tr:nth-child(2) td')
    assert strike['field']=='strike'
    assert call(page,"resolve",element=strike,variables={"strike":692,"expiration":"2026-12-18"})['value']=="692"
    assert not call(page,"resolve",element=strike,variables={"strike":692,"expiration":"2026-12-21"})['ok']
    assert not call(page,"resolve",element=strike,variables={"strike":790})['ok']
    assert page.evaluate("!touches.length")


@pytest.mark.parametrize('url',['https://example.com/','https://trade.vanquishtrader.com.fake/', 'https://trade.vanquishtrader.com:8443/'])
def test_wrong_host(page,url):
    launch(page,CHAIN,url)
    for op in ['pick','record','resolve']:
        assert not call(page,op)['ok']


def test_never_record_credentials_submission_or_quotes(page):
    html=CHAIN.replace('</div>','''<input type="password" aria-label="Search symbol">
    <input type="text" aria-label="Search symbol" autocomplete="one-time-code">
    <input type="text" id="secret" aria-label="Account" data-field="symbol">
    <button aria-label="Buy">Buy</button><button>Confirm and Send</button>
    <table><tr><td>1.52</td></tr></table></div>''')
    launch(page,html)
    assert not call(page,"record",token="")["ok"]
    # Visible sign-in wall requires immediate denial.
    assert not call(page,"record")["ok"]
    page.evaluate("document.querySelector('[type=password]').remove()")
    assert call(page,"record")["ok"]
    page.locator('[autocomplete=one-time-code]').fill("123456")
    page.locator('#secret').fill("PRIVATE997")
    for selector in ['button[aria-label=Buy]','button:has-text("Confirm")','td']:
        page.locator(selector).click()
    assert call(page,"stop")["steps"]==[]


def test_cancellation_and_navigation(page):
    launch(page)
    page.evaluate("token=>{window.pick=inspect({op:'pick',token})}",TOKEN)
    assert call(page,"cancel")["ok"]
    assert not page.evaluate("()=>window.pick")["ok"]
    assert call(page,"record")["ok"]
    page.evaluate("()=>{location.hash='changed'}")
    page.wait_for_timeout(50)
    assert not call(page,"stop")["ok"]


def test_index_requires_one_matching_root(page):
    launch(page,fixture())
    assert call(page,'index',variables={"symbol":"SPY"})["value"]=="SPY"
    assert not call(page,'index',variables={"symbol":"QQQ"})["ok"]
    page.evaluate("""()=>{document.querySelector('.optionChainNew__wrapper > div').textContent='Option Chain • SPXW'}""")
    assert not call(page,'index',variables={"symbol":"SPX"})["ok"]
    assert call(page,'index',variables={"symbol":"SPXW"})["ok"]
    page.evaluate("document.querySelector('.optionChainNew__wrapper').insertAdjacentHTML('beforebegin','<div class=optionChainNew__wrapper>duplicate</div>')")
    assert not call(page,'index',variables={"symbol":"SPXW"})["ok"]


def test_automatic_scroll_stays_in_requested_expiry(page):
    launch(page,fixture(second=True))
    item=pick(page,'.optionChainNew__gridsContainer .optionChainNew__grid_strike tr:nth-child(2) td')
    variables={"symbol":"SPY","strike":728,"expiration":"2026-12-21","option_type":"CALL"}
    assert not call(page,"navigate",action="scroll",element=item,variables={**variables,"symbol":"QQQ"})['ok']
    assert not call(page,"navigate",action="scroll",element=item,variables={"strike":728})['ok']
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0
    result=call(page,'navigate',action="scroll",element=item,variables=variables)
    assert result["ok"] and result["value"] is True and result["verified"]
    assert page.evaluate("document.querySelector('.viewport').scrollTop")>1300
    assert call(page,'resolve',element=item,variables=variables)["value"]=="728"
    assert page.evaluate("!touches.length")


def test_event_driven_wait(page):
    launch(page)
    item=pick(page,'input')
    page.evaluate("""()=>{window.item=document.querySelector("input"); item.remove();
      setTimeout(()=>document.querySelector('label').append(item),90)}""")
    result=call(page,'wait',element=item,timeoutMs=700)
    assert result['ok']
    page.evaluate("item.remove()")
    result=call(page,"wait",element=item,timeoutMs=120)
    assert not result["ok"] and 'timed out' in result["error"].lower()


def test_no_mutating_operations_or_ticket_navigation(page):
    launch(page, CHAIN+TICKET)
    item=pick(page,'input[type=number]')
    for op in ['click','scroll','select','navigate','clear','enter','submit']:
        assert not call(page,"navigate",element=item,action=op)["ok"]
    assert page.evaluate("original===document.body.innerHTML && !touches.length")

CONTRACT={"symbol":"SPY","expiration":"2026-12-18","strike":726,"option_type":"CALL"}


def test_locate_explicit_scroll_and_readback(page):
    launch(page,fixture(second=True))
    variables={**CONTRACT,"expiration":"2026-12-21","option_type":"PUT"}
    assert not call(page,"locate",variables=variables)["ok"]
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0
    result=call(page,"locate",variables=variables,scroll=True)
    assert result=={"ok":True,"verified":True,"value":True}
    assert page.evaluate("document.querySelector('.viewport').scrollTop")>1200
    assert call(page,"locate",variables=variables)["ok"]
    assert page.evaluate("!touches.length && original===document.body.innerHTML")


@pytest.mark.parametrize("change",[
    ("Dec 18, 26","Dec 21, 26"),
    ('>726<','>725<'),
    ('data-row-id="83352"','data-row-id="83345"'),
    ('data-row-id="83352"','data-row-id="83352" data-contract=".SPY261218P726"'),
    ('data-row-id="83352"','data-row-id="83352" style="transform:translateY(20px)"'),
    ('data-row-id="83352"','data-row-id="83352" data-expiration="2026-12-21"'),
    ('class="viewport"','class="viewport" data-virtualized="true"'),
    ('>Ask<','>Ask price unknown<'),
    ('>Calls<','>Puts<'),
])
def test_unsafe_locate_never_scrolls(page,change):
    before,after=change
    html=fixture()
    assert before in html
    launch(page,html.replace(before,after,1))
    assert not call(page,"locate",variables=CONTRACT,scroll=True)["ok"]
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0


@pytest.mark.parametrize('root',['SPX','SPXW'])
def test_index_chain_requires_exact_option_root(page,root):
    base=fixture().replace("• SPY","• SPX")
    variables={**CONTRACT,"symbol":root}
    launch(page,base)
    assert not call(page,"locate",variables=variables,scroll=True)["ok"]
    launch(page,base.replace("<li ",f'<li data-option-root="{root}" '))
    assert not call(page,"locate",variables={**variables,'symbol':'SPX' if root=='SPXW' else 'SPXW'},scroll=True)["ok"]
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0
    assert call(page,"locate",variables=variables,scroll=True)["ok"]


def test_legacy_layout_cannot_authorize_scroll(page):
    launch(page,"<table><tr><td>SPY261218C00726000</td></tr></table>")
    result=call(page,"locate",variables=CONTRACT,scroll=True)
    assert not result["ok"] and result["code"]=="NO_CHAIN"


def test_cancellation_before_scroll_and_duplicate_groups(page):
    launch(page,fixture())
    page.evaluate("req=>{window.probe=inspect(req)}",dict(op="locate",variables=CONTRACT,scroll=True,token=TOKEN))
    call(page,"cancel")
    assert page.evaluate("async()=> (await probe).code")=="CANCELLED"
    page.wait_for_timeout(150)
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0
    launch(page,fixture(second=True).replace("Dec 21, 26","Dec 18, 26"))
    assert call(page,"locate",variables=CONTRACT,scroll=True)["code"]=="AMBIGUOUS"
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0


def test_locate_rejects_recycled_rows_and_occlusion(page):
    launch(page,fixture())
    page.evaluate("""()=>setTimeout(()=>{
      document.querySelectorAll('tr[data-row-id="83352"]').forEach(row=>row.dataset.rowId="99991")
    },25)""")
    assert not call(page,"locate",variables=CONTRACT,scroll=True)["ok"]
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0
    launch(page,fixture()+'<div style="position:fixed;inset:320px 0 0;background:white"></div>')
    page.evaluate("document.querySelector('.viewport').scrollTop=550")
    assert not call(page,"locate",variables=CONTRACT,scroll=True)["ok"]
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==550


@pytest.mark.parametrize('deadline',['null','Date.now()-1000','Date.now()+75'])
def test_no_scroll_after_expiry(page,deadline):
    launch(page,fixture())
    result=page.evaluate("req=>inspect({...req,expires:"+deadline+"})",
                         dict(op="locate",token=TOKEN,scroll=True,variables=CONTRACT))
    assert not result["ok"] and result["code"]=="EXPIRED"
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0


def test_opposite_side_metadata_cannot_prove_index_root(page):
    html=fixture().replace("• SPY","• SPX")
    html=html.replace('data-row-id="83352"','data-row-id="83352" data-option-root="SPXW"',1)
    launch(page,html)
    variables={**CONTRACT,"symbol":"SPXW","option_type":"PUT"}
    assert not call(page,"locate",variables=variables,scroll=True)["ok"]
    assert page.evaluate("document.querySelector('.viewport').scrollTop")==0
