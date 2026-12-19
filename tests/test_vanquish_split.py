"""Browser tests against a sanitized reconstruction, never a live broker."""
import os
from pathlib import Path
import pytest
from playwright.sync_api import sync_playwright
from test_dxtrade_observer import URL, DEMO, scan, table, row, CODE, SOURCE, ROOT

CHAIN = (Path(__file__).parent / 'fixtures/vanquish_split.html').read_text()
CALL = 'SPY261218C00719000'
PUT = 'SPY261218P00719000'


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as engine:
        browser = engine.chromium.launch(executable_path=os.getenv("QD_CHROMIUM_PATH"), args=["--no-sandbox"])
        p = browser.new_page(viewport={"width":1200,"height":900})
        p.route("**/*",lambda r:r.fulfill(status=200,content_type="text/html",body="<body></body>"))
        yield p
        browser.close()


def test_split_chain(page):
    assert scan(page,CHAIN,None)["codes"] == [CALL, CALL.replace("719","720"), PUT, PUT.replace("719","720")]
    for requested,bid,ask in [(CALL,1.69,1.71),(PUT,2.31,2.34),(PUT.replace("719","720"),2.80,2.83)]:
        r = scan(page, CHAIN, requested)
        assert (r["code"],r["bid"],r["ask"]) == (requested,bid,ask)
        assert not r["quoteTimeVerified"] and r["capturedAt"] > 0
    assert scan(page,CHAIN,None,url=DEMO,expected=DEMO)["count"] == 0


@pytest.mark.parametrize("root",["SPY","QQQ","SPX","SPXW"])
def test_exact_root_and_expiry(page,root):
    a = CHAIN.replace("SPY",root)
    b = (a.replace("2026-12-18","2026-12-21").replace("261218","261221")
         .replace("Dec 18","Dec 21").replace("1.69","1.70").replace("s719","next719").replace("s720","next720"))
    code = CALL.replace("SPY",root)
    assert len(scan(page,a+b,None)["codes"]) == 8
    assert scan(page,a+b,code)["bid"] == 1.69
    assert scan(page,a+b,code.replace("261218","261221"))["bid"] == 1.70
    other = "SPXW" if root=="SPX" else "SPX"
    assert scan(page,a+b,CALL.replace("SPY",other))["status"] != "observed"


@pytest.mark.parametrize("before,after",[
    ('data-contract=".SPY261218C719"','data-contract=".SPY261218P719"'),
    ('data-contract=".SPY261218C719"','data-contract=".SPY261221C719"'),
    ('data-contract=".SPY261218C719"','data-contract=".SPXW261218C719"'),
    ('data-contract=".SPY261218C719"','data-contract=".SPY261218C720"'),
    ('data-contract=".SPY261218C719"','data-contract=".SPY261218C719" data-strike="720"'),
    ('data-row-key="line-a"','data-row-key="line-b"'),
    ('720.00','719.00'),
    ('<table aria-label="Calls">','<table aria-label="Calls" style="transform:translateY(24px)">'),
    ('<table aria-label="Calls">','<table aria-label="Calls" aria-busy="true">'),
    ('<table aria-label="Calls">','<table aria-label="Calls" aria-rowcount="200">'),
    ('data-contract=".SPY261218C719" data-row-key="line-a"','aria-rowindex="1"'),
    ('data-contract=".SPY261218C719"','data-contract="MALFORMED"'),
])
def test_conflicting_or_unstable_identity_cannot_quote(page,before,after):
    html = CHAIN.replace(before,after,1)
    assert html != CHAIN
    assert CALL not in scan(page,html,None)["codes"]
    assert scan(page,html,CALL)["status"] != "observed"


@pytest.mark.parametrize("bad", ["—","0","1.95","NaN",""])
def test_invalid_bid(page,bad):
    html=CHAIN.replace("1.69",bad)
    assert CALL not in scan(page,html,None)["codes"]
    assert scan(page,html,CALL)["status"]=="invalid_quote"
    assert scan(page,html,PUT)["bid"]==2.31


def test_empty_unsupported_duplicate_fallback(page):
    assert scan(page,'<div role="status">No options available</div>',None)["status"]=="no_options"
    assert scan(page,'<canvas></canvas>',None)["status"]=="unsupported_layout"
    assert scan(page,CHAIN+CHAIN,CALL)["status"]=="ambiguous"
    assert scan(page,CHAIN+table(row()),CODE)["status"]=="observed"


def test_reordered_or_number_only_rows_are_never_joined(page):
    from re import sub
    changed = sub(r'(<tr data-contract=.*?</tr>)\s*(<tr data-strike=.*?</tr>)',r'\2\1',CHAIN,count=1)
    assert changed != CHAIN
    assert scan(page,changed,CALL)["status"] == "ambiguous"
    bare = CHAIN.replace('data-contract=".SPY261218C719"','aria-rowindex="1"').replace('line-a','1')
    assert CALL not in scan(page,bare,None)["codes"]
    hidden = CHAIN.replace('<table aria-label="Calls">','<table aria-label="Calls" style="opacity:0">')
    assert scan(page,hidden,CALL)["status"] != "observed"


def test_bad_ask_and_group_boundary(page):
    for value in ("0","—","1.01",""):
        assert scan(page,CHAIN.replace("1.71",value),CALL)["status"] == "invalid_quote"
    conflict = CHAIN.replace('aria-label="Puts"', 'aria-label="Puts" data-expiration="2026-12-21"')
    assert scan(page,conflict,None)["status"] == "ambiguous"
    assert scan(page,conflict,PUT)["status"] != "observed"


def test_panel_discovery_selection_and_access(page):
    # Real HTML and shipped binding. Chrome APIs are stubbed and the tab uses the
    # intercepted fixture. No script, permission request or order reaches Vanquish.
    import re
    panel = (ROOT/"index.html").read_text().split('<section id="dxtrade">')[1].split('</section>')[0]
    for root in ("SPY","QQQ","SPX","SPXW"):
        page.goto(URL)
        page.set_content("<aside>"+panel+"</aside>"+CHAIN.replace("SPY",root))
        page.evaluate("""() => {
          const location = {protocol:"chrome-extension:",origin:window.location.origin};
          window.touches=0;
          for (const e of document.querySelectorAll('table')) {
            e.addEventListener('click',()=>window.touches++,true);
          }
          window.approved=false;
          const t={id:7,active:true,url:window.location.href};
          const chrome={
            permissions:{request:async ({origins})=>window.approved && origins.length===1 &&
              origins[0]==='https://trade.vanquishtrader.com/*'},
            tabs:{query:async()=>[t],get:async()=>t},
            scripting:{executeScript:async({func,args})=>[{frameId:0,result:func(...args)}]}
          };
        """ + SOURCE + "\n}")
        out = page.locator('#dx-result')
        page.locator('#dx-check').click()
        assert "Site access not granted" in out.inner_text()
        page.evaluate("window.approved=true")
        page.locator('#dx-check').click()
        assert page.locator('#dx-picker option').count()==5
        # Change the fixture after discovery. Selection must read anew.
        page.locator('table[aria-label=Calls] td').first.evaluate("e=>e.textContent='1.68'")
        for code, values in [(CALL, "Bid 1.68 | Ask 1.71 | Spread 0.03"),(PUT,"Bid 2.31 | Ask 2.34 | Spread 0.03")]:
            requested = code.replace("SPY",root)
            page.locator('#dx-picker').select_option(requested)
            message = out.inner_text()
            assert requested in message and values in message
            assert re.search(r'Observed .* ET',message) and "quote freshness unverified" in message
            assert "not eligible for execution" in message
        assert page.evaluate("window.touches") == 0


def test_no_row_slot_matching_or_inferred_group(page):
    # Recycled viewport slots are not strike identifiers, even if both panes
    # happen to render on the same horizontal lines.
    slots = CHAIN.replace('data-contract=".SPY261218C719"', '')
    assert CALL not in scan(page,slots,None)["codes"]
    semantic = slots.replace('line-a','strike:719.00')
    assert scan(page,semantic,CALL)["bid"] == 1.69
    no_scope = (CHAIN.replace('data-option-root="SPY" data-expiration="2026-12-18"','')
                .replace('<h3>SPY · Dec 18, 2026</h3>',''))
    assert scan(page,no_scope,None)["codes"] == [CALL]
    assert scan(page,no_scope,PUT)["status"] != "observed"


def test_multiple_independent_chains_and_clipping(page):
    second = (CHAIN.replace('SPY','SPXW').replace("s719","z719").replace("s720","z720")
              .replace('1.69','1.51'))
    assert scan(page,CHAIN+second,CALL)["bid"]==1.69
    assert scan(page,CHAIN+second,CALL.replace('SPY','SPXW'))["bid"]==1.51
    cut = CHAIN.replace('class="chain"', 'class="chain" style="height:48px;overflow:hidden"')
    assert scan(page,cut,None)["codes"]==[CALL,PUT]
    assert scan(page,cut,CALL.replace('719','720'))["status"] != "observed"
