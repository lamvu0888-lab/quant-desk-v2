"""Loopback browser fixture replay, isolated from network and real PAD."""
import os
import time
from pathlib import Path
from itertools import product
import pytest
from playwright.sync_api import sync_playwright

DIR = Path(__file__).resolve().parents[1] / "companion" / "static"
URL = "http://127.0.0.1:8775/"
BID = 'body[data-stage=ready] button[data-column=bid][data-target=yes]'
LIMIT = 'body[data-stage=draft] input#limit[aria-label="Limit Price"]'
SELL = "SELL TO CLOSE"
BUY = "BUY TO OPEN"


@pytest.fixture(scope="module")
def terminal_browser():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.environ.get("QD_CHROMIUM_PATH"),
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"])
        yield browser
        browser.close()


@pytest.fixture
def page(terminal_browser):
    errors = []
    context = terminal_browser.new_context(offline=True, service_workers="block",
                                           viewport={"width": 1200, "height": 800})
    def intercept(route):
        resource = route.request.url
        if resource == URL + "bridge.js":
            route.fulfill(content_type="text/javascript", body="// No transport in fixture.")
        elif resource in [URL, URL+"terminal.js", URL+"terminal.css"]:
            route.fulfill(path=DIR/(resource[len(URL):] or "terminal.html"),
                          headers={"Content-Security-Policy": "default-src 'self'; connect-src 'none'; form-action 'none'"})
        else:
            errors.append("network")
            route.abort()
    context.route("**/*", intercept)
    p = context.new_page()
    p.set_default_timeout(1750)
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("websocket", lambda ws: errors.append("websocket"))
    p.goto(URL)
    p.evaluate("""() => {
      window.counts={forms:0, stages:[]};
      window.addEventListener('submit',()=>counts.forms++,true);
      window.addEventListener('qd-stage',()=>counts.stages.push(terminal.snapshot().stage));
    }""")
    yield p
    assert not errors
    assert len(context.pages)==1 and p.url==URL
    assert p.locator("form,iframe,object,embed").count()==0
    assert p.evaluate("counts.forms")==0 and snap(p)["submissions"]==0
    context.close()


def fixture(root="SPY", expiration="2027-01-15", right="CALL", side=SELL, **edits):
    stamp = int(time.time()*1000)
    strike = {"SPY":722,"SPX":7000,"SPXW":7000,"QQQ":620}[root]
    code = root + expiration.replace("-", "")[2:] + right[0] + ("%08d" % (strike*1000))
    signal = dict(id="demo-test", created=stamp, expires=stamp+30000, strategy="Bid rehearsal",
        symbol=root, code=code, expiration=expiration, strike=strike, option_type=right, order_side=side,
        quantity=1, order_type="LIMIT", limit_price=1.20, reference_bid=1.23, reference_ask=1.26,
        environment="MOCK", source="Demo", zone="America/New_York", evidence="OCC+terms",
        received=stamp,validated=stamp)
    return {**signal,**edits}


def arm(page, signal=None):
    return page.evaluate("x=>terminal.arm(x,'lease-test')", signal or fixture())


def snap(page):
    return page.evaluate("terminal.snapshot()")


def type_price(page, value="1.20"):
    page.locator(LIMIT).click()
    page.keyboard.type(value)
    page.keyboard.press("Tab")


@pytest.mark.parametrize("symbol,expiry,right", list(product(
    ["SPY","SPX","SPXW","QQQ"],["2027-01-15","2027-01-22"],["CALL","PUT"])))
def test_exact_bid(page,symbol,expiry,right):
    s = fixture(symbol,expiry,right)
    assert arm(page,s)["stage"]=="ready"
    q=page.locator(BID+f'[data-code="{s["code"]}"]')
    assert q.count()==1 and q.get_attribute("aria-label")=="Bid premium "+s["code"]
    bid=float(q.inner_text())
    q.click()
    assert snap(page)["ticket"]["limit_price"]==bid
    type_price(page)
    got=snap(page)
    assert got["stage"]=="verified" and got["lease"]=="lease-test"
    assert got["ticket"]=={k:s.get(k,"MOCK-1") for k in (
        "account code symbol expiration strike option_type order_side quantity order_type limit_price".split())}
    times=[got["timing"]["T"+str(i)] for i in range(6,11)]
    assert sorted(times)==times
    names={x["name"] for x in got["events"] if x["trusted"]}
    assert names>={"pointerdown","click","focus","input","keydown","change"}
    assert page.evaluate("counts.stages").count("verified")==1


@pytest.mark.parametrize("fault", ["symbol","expiry","strike","right","ambiguous","unavailable",
    "hidden","oneclick","account","occupied","popup","confirmation","focus","obscured","stale"])
def test_preflight_rejection(page,fault):
    page.select_option("#fault",fault)
    result=arm(page)
    assert result["stage"]=="blocked" and result["reason"]
    assert "T7" not in result["timing"]


@pytest.mark.parametrize("fault", ["disabled","side","quantity","market","rerender","tracking"])
def test_bid_rejection(page,fault):
    page.select_option("#fault",fault)
    assert arm(page)["stage"]=="ready"
    page.locator(BID).click()
    result=snap(page)
    assert result["stage"]=="blocked" and result["reason"]
    assert "T9" not in result["timing"] and not any(e["name"]=="input" for e in result["events"])


def test_side_is_independent(page):
    arm(page,fixture(side=BUY))
    page.locator(BID).click()
    assert snap(page)["reason"]=="SIDE_MISMATCH" and snap(page)["ticket"]["order_side"]==SELL
    assert page.locator("#limit").is_disabled()
    page.evaluate("terminal.reset()")
    page.select_option("#behavior",BUY)
    arm(page,fixture(side=BUY,id="demo-next"))
    page.locator(BID).click()
    type_price(page)
    assert snap(page)["stage"]=="verified"


def test_expiry_duplicate_and_stop(page):
    s=fixture()
    assert arm(page,s)["stage"]=="ready"
    page.evaluate("terminal.stop();terminal.reset()")
    assert arm(page,s)["reason"]=="DUPLICATE"
    page.evaluate("terminal.reset()")
    assert arm(page,fixture(id="demo-past",expires=1))["stage"]=="blocked"


@pytest.mark.parametrize("edits",[{"symbol":"SPXW"},{"option_type":"PUT"},{"quantity":0},
    {"environment":"PAPER"},{"code":"SPY270115C00722200"},{"order_type":"MARKET"},{"limit_price":1.209},
    {"source":"Other"},{"strategy":""},{"reference_ask":1.0},{"source":"Paper snapshot"}])
def test_bad_signal(page,edits):
    assert arm(page,fixture(**edits))["stage"]=="blocked"


def test_wrong_price(page):
    arm(page)
    page.locator(BID).click()
    type_price(page,"1.21")
    assert snap(page)["stage"]=="blocked"


def test_enter_and_dom_block(page):
    arm(page)
    page.keyboard.press("Enter")
    assert snap(page)["ticket"] is None
    page.locator(BID).evaluate("e=>e.click()")
    assert snap(page)["stage"]=="blocked" and snap(page)["ticket"] is None


def test_wrong_column(page):
    arm(page)
    page.locator("#chain button[data-column=bid]").first.evaluate("e=>e.click()")
    assert snap(page)["stage"]=="blocked" and snap(page)["ticket"] is None


def test_post_selection_mutation(page):
    arm(page)
    page.locator(BID).evaluate("e=>e.closest('tr').dataset.strike='723'")
    page.locator(BID).click()
    assert snap(page)["stage"]=="blocked" and snap(page)["ticket"] is None


@pytest.mark.parametrize("fault",["reorder","prices"])
def test_safe_dynamic_updates(page,fault):
    page.select_option("#fault",fault)
    assert arm(page)["stage"]=="ready"
    page.locator(BID).click()
    type_price(page)
    assert snap(page)["stage"]=="verified"


def test_manual_edit_failure(page):
    arm(page)
    page.locator(BID).click()
    page.locator("#limit").evaluate("e=>{e.value='1.20';e.dispatchEvent(new Event('change'))}")
    assert snap(page)["stage"]=="blocked"


def test_key_focus_and_dynamic_attributes(page):
    arm(page)
    page.locator(BID).click()
    page.locator(LIMIT).click()
    assert page.locator(LIMIT).get_attribute("data-selected")=="yes"
    page.keyboard.type("1.20")
    assert page.locator(LIMIT).get_attribute("data-selected") is None
    assert page.locator(LIMIT).get_attribute("data-focused")=="yes"
    page.keyboard.press("Tab")
    assert snap(page)["stage"]=="verified"
    assert page.locator("#limit").get_attribute("value")=="1.20"
    assert page.locator("#limit").get_attribute("data-focused") is None
    assert page.locator("#account").get_attribute("value")=="MOCK-1"


@pytest.mark.parametrize("interaction",["stop","enter","focus","change","blur"])
def test_during_edit_safety(page,interaction):
    arm(page)
    page.locator(BID).click()
    page.locator(LIMIT).click()
    page.keyboard.type("1.20" if interaction!="blur" else "1.23")
    if interaction=="stop":
        page.click("#stop")
    if interaction=="focus":
        page.evaluate("window.dispatchEvent(new Event('blur'))")
    if interaction=="enter":
        page.keyboard.press("Enter")
    if interaction=="change":
        page.evaluate("document.querySelector('#quantity').value='2'")
        page.keyboard.press("Tab")
    if interaction=="blur":
        page.keyboard.press("Tab")
    assert snap(page)["stage"]=="blocked"
    assert "verified" not in page.evaluate("counts.stages")


def test_virtualized_chain(page):
    page.select_option("#fault","virtual")
    arm(page)
    page.locator("#chain").dispatch_event("wheel",{"deltaY":200})
    assert snap(page)["reason"]=="ROW_RECYCLED"
    assert page.locator(BID).count()==0


def test_ticket_not_overwritten(page):
    arm(page)
    page.locator(BID).click()
    before=snap(page)["ticket"]
    arm(page,fixture(id="demo-new"))
    assert snap(page)["reason"]=="OCCUPIED"
    assert snap(page)["ticket"]==before


def test_disabled_after_initial_click(page):
    arm(page)
    page.locator(BID).click()
    page.locator("#limit").evaluate("e=>e.disabled=true")
    assert snap(page)["stage"]!="verified"


def test_simulation_counter_is_independent(page):
    page.click("details summary");page.click("#simulate");page.click("#accept")
    assert snap(page)["submissions"]==1
    page.click("#reset")
    arm(page)
    assert page.locator("#simulate").is_disabled()
    assert snap(page)["submissions"]==0


@pytest.mark.parametrize("fault",["limit","contract","duplicate","unknown"])
def test_extra_negative_cases(page,fault):
    page.select_option("#fault",fault)
    arm(page)
    if snap(page)["stage"]=="ready":
        page.locator(BID).click()
    if snap(page)["stage"]=="draft":
        type_price(page)
    assert snap(page)["stage"]=="blocked"


def test_no_keyboard_shortcut(page):
    arm(page)
    page.locator(BID).click()
    page.locator(LIMIT).click()
    page.keyboard.press("Control+a")
    assert snap(page)["reason"]=="KEY_BLOCKED"


def test_non_strict_dom_comparison(page):
    page.uncheck("#strict")
    arm(page)
    page.locator(BID).evaluate("e=>e.click()")
    page.locator(LIMIT).evaluate("""e=>{
      e.value='1.20'; e.dispatchEvent(new Event('input')); e.dispatchEvent(new Event('change'))
    }""")
    assert snap(page)["stage"]=="verified" and not snap(page)["strict"]
    assert all(not x["trusted"] for x in snap(page)["events"])
