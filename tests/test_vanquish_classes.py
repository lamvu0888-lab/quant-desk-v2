"""Authenticated structural evidence, synthetic row identifiers and prices. Offline only."""
import json
from pathlib import Path
import pytest
from test_vanquish_split import page
from test_dxtrade_observer import URL, SOURCE, ROOT, scan

LIVE=json.loads((Path(__file__).parent/"fixtures/vanquish_live_structure.json").read_text())
CALL="SPY261218C00726000"
PUT="SPY261218P00726000"

def cls(selector):
    return selector.removeprefix("li.").strip(".").replace("."," ")

def fixture(overlap=False, second=False, scroll=0):
    # Replay the measured X values with positioned cells, or widen the entire chain.
    style="""<style>body{margin:0}table{border-collapse:collapse}th,td{position:absolute;width:70px;padding:0;height:25px;text-align:center}
    .optionChainNew__upperHeader{display:flex;justify-content:space-around}
    .optionChainNew__headers{height:56px;background:white;position:relative;z-index:10}
    .viewport{overflow:auto;height:655px}li{list-style:none}.optionChainNewHeadline__datesValue{height:25px}
    .optionChainNew__gridsContainer,.headerline{position:relative;display:flex;width:1080px}
    .optionChainNew__grid_head,.scrollable--content,.optionChainNew__gridsContainer>.optionChainNew__grid_strike{position:relative;width:360px}
    table{width:100%}tr{height:25px}th,td{transform:translateX(-50%)}</style>"""
    es=LIVE["expirationStructure"]
    heads=[]; panes=[]
    for i,pane in enumerate(LIVE["panes"]):
        def xpos(j,ishead):
            if overlap:
                return pane["headerX" if ishead else "bodyX"][j]-360*i
            return (36+j*72 if i!=1 else 180) + (0 if ishead else [0,2,4][i]) - scroll
        th="".join(f'<th style="left:{xpos(j,True)}px"><span class="table--columnTitle" aria-hidden="true">{v}</span></th>' for j,v in enumerate(pane["headerCells"]))
        heads.append(f'<div class="{cls(pane["headerAncestor"])}"><table><tr>{th}</tr></table></div>')
        rows=[]
        for n in range(pane["keyedRows"]):
            strike=690+n
            # Distinct neighbors expose a wrong-strike join even when every row is two-sided.
            cb,pb=152+(726-strike)*2,121+(strike-726)*2
            vals=[["3.00","19%","0.5",f"{cb/100:.2f}",f"{(cb+1)/100:.2f}"],[strike],
                  [f"{pb/100:.2f}",f"{(pb+1)/100:.2f}","-0.4","22%","2"]][i]
            td="".join(f'<td style="left:{xpos(j,False)}px">{v}</td>' for j,v in enumerate(vals))
            rows.append(f'<tr data-row-id="{83100+n*7}">{td}</tr>')
        panes.append(f'<div class="{cls(pane["bodyAncestor"])}"><table class="table--main"><tbody>{"".join(rows)}</tbody></table></div>')
    bands="".join(f'<span class="{cls(v.split(" > ")[1])}">{k}</span>' for k,v in LIVE["sideBands"].items())
    header=f'<div class="{cls(LIVE["headerStrip"])}"><div class="optionChainNew__upperHeader">{bands}</div><div class="headerline">{"".join(heads)}</div></div>'
    group=f'<li class="{cls(es["group"])}"><div class="{cls(es["dateNode"])}">{es["renderedLabel"]}</div><div class="{cls(es["quoteContainer"])}">{"".join(panes)}</div></li>'
    if second:
        group+=group.replace("Dec 18, 26","Dec 21, 26").replace("1.52","1.42").replace("1.53","1.43")
    return style+f'<div class="optionChainNew__wrapper"><div>Option Chain • SPY</div>{header}<div class="viewport">{group}</div></div>'

def read(page,html,requested=None,y=550,change=""):
    page.goto(URL)
    page.set_content(html)
    page.locator(".viewport").evaluate("(e,y)=>e.scrollTop=y", y)
    return page.evaluate("(code)=>{"+SOURCE+"\n"+change+"\nreturn readDxtradeContract(code);}", requested)

def test_class_match(page):
    html=fixture()
    r=read(page,html)
    assert CALL in r["codes"] and PUT in r["codes"],r.get("notes")
    for code,bid,ask in [(CALL,1.52,1.53),(PUT,1.21,1.22)]:
        r=read(page,html,code)
        assert (r["code"],r["bid"],r["ask"])==(code,bid,ask)
        assert r["pair"]["code"] in {CALL,PUT}-{code}
        assert not r["quoteTimeVerified"]
        assert "83352" not in json.dumps(r)
    assert read(page,html,None,0)["count"]>0
    assert read(page,fixture(scroll=12),CALL)["bid"]==1.52

def test_scoped_expiries(page):
    html=fixture(second=True)
    assert read(page,html,CALL)["bid"]==1.52
    assert read(page,html,CALL.replace("261218","261221"),1825)["bid"]==1.42
    assert read(page,html,CALL,1825)["status"]!="observed"

def test_overlapping_x(page):
    html=fixture(overlap=True)
    result=read(page,html)
    trace=result["fixture"]["groups"][0]
    assert [p["role"] for p in trace["panes"]]==["C","S","P"]
    assert [p["columnsByName"] for p in trace["panes"]]==[{"bid":3,"ask":4},{"strike":0},{"bid":0,"ask":1}]
    page.set_viewport_size({"width":150,"height":900})
    try:
        r=read(page,html)
        assert r["count"]==0 and "missing headers" not in str(r)
    finally:
        page.set_viewport_size({"width":1200,"height":900})

@pytest.mark.parametrize("bad,new,note",[
    ('class="optionChainNew__headers"','class="other"',"missing headers"),
    ("optionChainNew__grid_head optionChainNew__grid_calls","optionChainNew__grid_head optionChainNew__grid_puts","missing headers"),
    ("scrollable--content optionChainNew__grid_calls","scrollable--content optionChainNew__grid_puts","column mapping"),
    ("left:252px","left:152px","column mapping"),
    ("Dec 18, 26","Feb 30, 26","expiration"),
    ('data-row-id="83352"','data-row-id="83345"',"row matching"),
    ('data-row-id="83352"','data-row-id="83352" data-strike="725"',"row matching"),
    ('data-row-id="83352"','data-row-id="83352" data-expiration="2026-12-21"',"row matching"),
    ('data-row-id="83352"','data-row-id="83352" data-contract=".SPY261218P726"',"row matching"),
    ('data-row-id="83352"','data-row-id="83352" style="transform:translateY(25px)"',"row matching"),
    ('class="viewport"','class="viewport" data-virtualized="true"',"row matching"),
])
def test_conflict_diagnostic(page,bad,new,note):
    html=fixture()
    assert bad in html
    r=read(page,html.replace(bad,new,1))
    assert CALL not in r["codes"] and note in str(r.get("notes")),r.get("notes")

def test_inflight_change(page):
    for change in ["document.querySelector('.viewport').scrollTop+=25",
                   "document.querySelectorAll('table.table--main')[1].rows[36].cells[0].textContent='728.5'"]:
        r=read(page,fixture(),change="setTimeout(()=>{"+change+"},30);")
        assert r["status"]=="ambiguous" and "row matching" in str(r["notes"])

def test_roots(page):
    for root in ["SPY","QQQ","SPX","SPXW"]:
        html=fixture().replace("• SPY","• "+root)
        if root=="SPX":
            assert read(page,html)["count"]==0
            html=html.replace('<li ', '<li data-option-root="SPX" ')
        assert read(page,html,CALL.replace("SPY",root))["bid"]==1.52
        assert read(page,html,CALL.replace("SPY","SPXW" if root!="SPXW" else "SPX"))["status"]!="observed"

def test_position_keys_and_duplicate_identity(page):
    html=fixture()
    for i in range(50):
        html=html.replace(f'"{83100+i*7}"',f'"{i}"')
    assert read(page,html)["count"]==0
    assert read(page,fixture().replace('>726</td>','>725</td>'))["status"]=="ambiguous"
    # A rearranged DOM with the same number of rows cannot silently mispair.
    bad=fixture().replace('"83352"','"x"',1).replace('"83345"','"83352"',1).replace('"x"','"83345"',1)
    assert read(page,bad)["status"]=="ambiguous"

def test_panel_class_binding(page):
    panel = (ROOT/"index.html").read_text().split('<section id="dxtrade">')[1].split('</section>')[0]
    page.goto(URL)
    page.set_content(fixture()+'<aside style="position:absolute;top:0;left:1100px;width:90px">'+panel+'</aside>')
    page.locator(".viewport").evaluate("e=>e.scrollTop=550")
    page.evaluate("""() => {
      const location = {protocol:"chrome-extension:",origin:window.location.origin};
      const t={id:7,active:true,url:window.location.href};
      window.touches=0;
      document.querySelector(".optionChainNew__wrapper").addEventListener("click",()=>window.touches++,true);
      const chrome={
        permissions:{request:async()=>true},
        tabs:{query:async()=>[t],get:async()=>t},
        scripting:{executeScript:async({func,args})=>[{frameId:0,result:await func(...args)}]}
      };
    """ + SOURCE + "\n}")
    page.locator("#dx-check").click()
    page.locator("#dx-picker").wait_for(state="visible",timeout=3500)
    assert {CALL,PUT} <= set(page.locator("#dx-picker option").all_text_contents())
    # Independently read the known fixture row before each selection. Feed a
    # price change between reads to catch stale picker state or side swapping.
    def prices(side):
        return page.locator(f".optionChainNew__grid_{side} .table--main tr[data-row-id='83352'] td")
    assert prices("strike").all_inner_texts()==["726"]
    for code in (CALL,PUT):
        if code==PUT:
            prices("calls").nth(3).evaluate("e=>e.textContent='1.50'")
            prices("puts").nth(1).evaluate("e=>e.textContent='1.25'")
        call,put=prices("calls").all_inner_texts()[3:5],prices("puts").all_inner_texts()[:2]
        page.locator("#dx-picker").select_option(code)
        page.wait_for_function("c=>document.querySelector('#dx-result').textContent.startsWith(c)",arg=code,timeout=3500)
        message=page.locator("#dx-result").inner_text()
        for contract, (bid,ask) in [(CALL,call),(PUT,put)]:
            assert f"{contract} | Bid {bid} | Ask {ask}" in message
        assert "quote freshness unverified" in message
    assert page.evaluate("window.touches")==0

def test_invalid_or_obscured_prices(page):
    for value in ("","0","—","2.30"):
        assert CALL not in read(page,fixture().replace(">1.52<",">"+value+"<"))["codes"]
    cover='<div style="position:fixed;left:208px;top:0;bottom:0;width:78px;z-index:12"></div>'
    assert CALL not in read(page,fixture()+cover)["codes"]

def test_rendered_titles_in_visible_cells(page):
    # The live title spans are excluded from the accessibility tree but painted.
    # All three pane wrappers and each owning th retain their normal visibility.
    r=read(page,fixture())
    labels=page.locator('th > span.table--columnTitle[aria-hidden=true]')
    assert labels.count()==11
    assert labels.evaluate_all("""els=>els.every(el=>el.getBoundingClientRect().width>0 &&
        getComputedStyle(el).visibility==='visible' && !el.parentElement.closest('[aria-hidden=true],[hidden]'))""")
    assert r["status"]=="checked",r["fixture"]["groups"]
    assert {CALL,PUT}.issubset(r["codes"])
    trace=r["fixture"]["groups"][0]
    assert trace["expiration"]==LIVE["expiration"] and trace["matchedKeys"]==50
    assert [(v["role"],v["renderedTitles"],v["ariaHiddenSpans"]) for v in trace["headerChecks"]]==[
        ("C",5,5),("S",1,1),("P",5,5)]
    assert [p["columnsByName"] for p in trace["panes"]]==[{"bid":3,"ask":4},{"strike":0},{"bid":0,"ask":1}]
    assert read(page,fixture().replace(' aria-hidden="true"',''),CALL)["bid"]==1.52

@pytest.mark.parametrize("change",[
    'th.setAttribute("aria-hidden","true")',
    'th.hidden=true',
    'th.style.opacity="0"',
    'th.parentElement.setAttribute("aria-hidden","true")',
    'title.style.visibility="hidden"',
    'title.style.display="none"',
    'title.style.opacity="0"',
    'title.style.transform="translateX(150px)"; title.style.display="inline-block"',
    'title.hidden=true',
    'title.outerHTML="<div aria-hidden=true>"+title.outerHTML+"</div>"',
    'title.after(title.cloneNode(true))',
    'title.innerText="Ask"',
])
def test_invisible_or_duplicate_title_fails_closed(page,change):
    js="""const title=document.querySelector('.optionChainNew__grid_calls th:nth-child(4) .table--columnTitle');
    const th=title.closest('th');""" +change+";"
    r=read(page,fixture(),change=js)
    assert r["count"]==0 and "missing headers" in str(r["notes"])

def test_exception_is_header_only(page):
    html=fixture()
    for selector in [".optionChainNewHeadline__datesValue",
                     ".optionChainNew__callsCol",
                     ".optionChainNew__grid_calls.table--main, .optionChainNew__grid_calls .table--main",
                     ".optionChainNew__grid_puts .table--main tr[data-row-id='83352']"]:
        r=read(page,html,change=f'document.querySelector("{selector}").setAttribute("aria-hidden","true");')
        assert not r["codes"]

def test_manual_ticket_is_independent(page):
    ticket="""<section><div><span>Hide Order Entry</span>
      <div><span>Buy To Open 1</span> SPY DEC 18, 26 662 CALL @ 66.31 Limit</div></div>
      <span>Account SENTINEL</span><button>Confirm and Send</button></section>"""
    html=fixture()+ticket
    r=read(page,html,CALL)
    assert r["code"]==CALL and r["ask"]==1.53
    assert r["ticket"]==dict(id="SPY261218C00662000",action="BUY TO OPEN",status="summary",quantity=1,limit=66.31,inList=False)
    message=page.evaluate("(r)=>{"+SOURCE+"\nreturn formatDxtradeSnapshot(r);}",r)
    assert "TICKET MISMATCH" in message and "SENTINEL" not in json.dumps(r)
    assert "ticket" not in r["fixture"]
    assert read(page,html+ticket,CALL)["ticket"]["status"]=="unverified"
