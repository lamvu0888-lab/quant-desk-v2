"""Detached header tests. No website, broker or credentials required."""
from pathlib import Path
import pytest
from test_vanquish_split import page
from test_dxtrade_observer import scan, DEMO, SOURCE, ROOT

HTML = (Path(__file__).parent / "fixtures/vanquish_detached.html").read_text()
CALL = "SPY261218C00726000"
PUT = "SPY261218P00726000"

def test_screenshot_quotes(page):
    r = scan(page,HTML,None)
    assert r["count"] == 6, r
    for code, bid, ask in [(CALL,1.52,1.53),(PUT,1.21,1.22)]:
        q = scan(page,HTML,code)
        assert (q["code"],q["bid"],q["ask"]) == (code,bid,ask)
        assert q["quoteTimeVerified"] is False
    assert scan(page,HTML,None,url=DEMO,expected=DEMO)["count"] == 0

@pytest.mark.parametrize("old,new", [
    ("key-at","key-bz"), ("key-at","wrong-key"), ("726</td>","725</td>"),
    ('<th>Ask</th></tr></table>','<th>Bid</th></tr></table>'),
    ('<span>CALLS</span>', '<span>PUTS</span>'),
    ('data-expiration="2026-12-18"',''), ('data-expiration="2026-12-18"', 'data-expiration="2026-12-21"'),
    ('data-row-id="key-at"','data-row-id="key-at" data-strike="727"'),
    ('data-row-id="key-at"','data-row-id="key-at" data-contract=".SPY261218P726"'),
    ('data-row-id="key-at"','data-row-id="key-at" data-expiration="2026-12-21"'),
    ('data-row-id="key-at"','data-row-id="key-at" style="transform:translateY(24px)"'),
    ('class="heads"','class="heads" style="transform:translateX(90px)"'),
    ('class="bodies"','class="bodies" aria-busy="true"'),
    ('<td>1.52</td>', '<td>1.56</td>'),
])
def test_reject_unsafe_join(page,old,new):
    html = HTML.replace(old,new,1)
    assert html != HTML
    assert CALL not in scan(page,html,None)["codes"]
    assert scan(page,html,CALL)["status"] != "observed"

def test_shared_ids_scoped_by_expiration(page):
    group = HTML[HTML.index('<section'):HTML.index('</section>')+10]
    second = group.replace("2026-12-18","2026-12-21").replace("1.52","3.21").replace("1.53","3.22")
    html = HTML.replace("</main>",second+"</main>")
    assert scan(page,html,None)["count"] == 12
    assert scan(page,html,CALL)["bid"]==1.52
    assert scan(page,html,CALL.replace("261218","261221"))["bid"]==3.21

def test_indices_alone_never_count(page):
    html=HTML.replace('key-bz','0').replace('key-at','1').replace('key-cq','2')
    assert scan(page,html,CALL)["status"] != "observed"

def test_reordered_by_row_id(page):
    html=HTML.replace('key-bz','temporary',1).replace('key-at','key-bz',1).replace('temporary','key-at',1)
    assert scan(page,html,CALL)["status"] != "observed"

def test_panel_and_local_sample(page):
    import json
    from test_dxtrade_observer import URL
    page.goto(URL)
    panel = (ROOT/"index.html").read_text().split('<section id="dxtrade">')[1].split('</section>')[0]
    page.set_content(HTML+'<aside>'+panel+'</aside><p>Account SENTINEL</p>')
    page.evaluate("""() => {
      const location = {protocol:"chrome-extension:",origin:window.location.origin};
      const t={id:7,active:true,url:window.location.href};
      window.touches=0;
      document.querySelector("main").addEventListener("click",()=>window.touches++,true);
      const chrome={
        permissions:{request:async()=>true},
        tabs:{query:async()=>[t],get:async()=>t},
        scripting:{executeScript:async({func,args})=>[{frameId:0,result:func(...args)}]}
      };
    """ + SOURCE + "\n}")
    page.locator("#dx-check").click()
    save=page.locator("#dx-save")
    assert save.is_visible(), page.locator("#dx-result").inner_text()
    assert page.locator("#dx-picker option").count()==7
    for code in (CALL,PUT):
        page.locator("#dx-picker").select_option(code)
        message=page.locator("#dx-result").inner_text()
        assert message.startswith(code)
        assert CALL+" | Bid 1.52 | Ask 1.53 | Spread 0.01" in message
        assert PUT+" | Bid 1.21 | Ask 1.22 | Spread 0.01" in message
        assert "quote freshness unverified" in message
        with page.expect_download() as download:
            save.click()
        data=download.value.path().read_text()
        assert all(token not in data for token in ["key-at","SENTINEL","Account","http","726.34","<td>"])
        blob=json.loads(data)
        assert blob["selection"]==code
        assert {q["id"] for q in blob["quotes"]}=={CALL,PUT}
        assert blob["groups"][0]["strikes"][1]=={"key":2,"strike":"726"}
    assert page.evaluate("window.touches")==0
    page.locator("#dx-code").fill("x")
    assert save.is_hidden()

@pytest.mark.parametrize("root",["SPY","QQQ","SPX","SPXW"])
def test_exact_root(page,root):
    html=HTML.replace("SPY",root).replace("<section ",f'<section data-option-root="{root}" ')
    assert scan(page,html,CALL.replace("SPY",root))["bid"]==1.52
    other="SPX" if root=="SPXW" else "SPXW"
    assert scan(page,html,CALL.replace("SPY",other))["status"]!="observed"

def test_ids_with_expiry_and_strike(page):
    html=HTML.replace('data-expiration="2026-12-18"','')
    for key,strike in zip(["key-bz","key-at","key-cq"],[725,726,727]):
        html=html.replace(key,f"SPY:2026-12-18:{strike}")
    assert scan(page,html,PUT)["bid"]==1.21
    assert scan(page,html.replace(":726",":723"),PUT)["status"]!="observed"

def test_reversed_dom_order_keeps_prices(page):
    html=HTML.replace('.bodies,.heads {display:flex}', '.bodies,.heads {display:flex;flex-direction:row-reverse}').replace('.side {display:flex;', '.side {display:flex;flex-direction:row-reverse;')
    assert scan(page,html,CALL)["bid"]==1.52
    assert scan(page,html,PUT)["bid"]==1.21

def test_clock_cannot_provide_expiration(page):
    html=HTML.replace('data-expiration="2026-12-18"','')
    clock=html.replace('<section >','<section><div>18.12.2026</div>')
    r=scan(page,clock,None)
    assert r["count"]==0 and "missing option root or expiration" in r["notes"]
    assert r["fixture"]["groups"][0]["panes"][0]["columnsByName"]=={"bid":3,"ask":4}
    assert scan(page,clock.replace(">18.12.",">Expiry: 18.12."),CALL)["bid"]==1.52

def test_ambiguous_underlying_and_slots(page):
    assert scan(page,HTML.replace('SPY','SPX'),None)["count"]==0
    assert scan(page,HTML.replace('key-bz','key-0').replace('key-at','key-1').replace('key-cq','key-2'),None)["count"]==0
    assert scan(page,HTML.replace('class="bodies"','class="bodies" data-virtualized="true"'),None)["status"]=="ambiguous"

def test_split_heading_and_price_controls(page):
    html=HTML.replace("Option Chain • SPY","<span>Option Chain</span> • <span>SPY</span>")
    # Add narrow control columns around the price pair, absent from the header.
    import re
    prefix,body=html.split('<div class="bodies">')
    calls,center,puts=body.split("</table>")[:3]
    def controls(table,index):
        widths=[89,89,89,89,89]
        widths[index:index+2]=[12,77,77,12]
        cols="".join(f'<col style="width:{w}px">' for w in widths)
        def insert(match):
            cells=re.findall(r"<td>.*?</td>",match[2])
            cells[index:index+2]=["<td>+</td>",*cells[index:index+2],"<td>+</td>"]
            return match[1]+"".join(cells)+"</tr>"
        return re.sub(r"(<tr[^>]*>)(.*?)</tr>",insert,table.replace("<table>","<table>"+cols))
    html=prefix+'<div class="bodies">'+controls(calls,3)+'</table>'+center+'</table>'+controls(puts,0)+'</table></div></section></main>'
    r=scan(page,html,PUT)
    assert r["bid"]==1.21 and r["pair"]["ask"]==1.53
    assert r["fixture"]["groups"][0]["panes"][0]["columnsByName"]=={"bid":4,"ask":5}
