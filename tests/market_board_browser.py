"""Optional offline QA. Run from the repo root as described in docs/MARKET_WORKSPACE.md."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os

from playwright.sync_api import sync_playwright
from streamlit.testing.v1 import AppTest

from market_board import INTERVALS, PROFILE_SWITCHES, board_assets


def demo():
    """Use the actual Streamlit chart settings and synthetic snapshots only."""
    app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "terminal.py"), default_timeout=40)
    app.session_state["desk_mode"] = "Preview"
    app.run()
    snapshots = {}
    for ticker in ("SPY", "SPX", "QQQ"):
        if ticker != "SPY":
            app.button(key="watch_" + ticker).click().run()
        snapshots[ticker] = {}
        for interval in INTERVALS:
            app.session_state["overview_timeframe"] = interval
            app.run()
            assert not app.exception, app.exception
            (board,) = (n.proto for n in app.get("component_instance")
                        if n.proto.component_name.endswith(".market_board"))
            data = json.loads(board.json_args)["data"]
            assert (data["mode"], data["ticker"], data["interval"]) == ("Preview", ticker, interval)
            snapshots[ticker][interval] = data
    for key in PROFILE_SWITCHES:
        app.session_state[key] = True
    app.session_state["overview_timeframe"] = "5m"
    for symbol in ("SPY", "SPX"):
        app.button(key="watch_" + symbol).click().run()
        (board,) = (n.proto for n in app.get("component_instance") if n.proto.component_name.endswith(".market_board"))
        snapshots[symbol]["profile"] = json.loads(board.json_args)["data"]
    return snapshots


def smoke(page, url):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    page.set_default_timeout(6000)
    page.goto(url)
    page.wait_for_selector("#chart .boxlayer path.box")
    assert page.locator("#symbol").inner_text() == "SPY"

    def drawn():
        page.wait_for_function("""() => {
            const graph = document.getElementById('chart');
            return graph.layout?.width === document.getElementById('plot').clientWidth &&
                graph.layout.height === document.getElementById('plot').clientHeight;
        }""")
        page.evaluate("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")
        assert page.locator("#notice").is_hidden()
        assert page.locator("#noBars").is_hidden()

    def orders():
        return page.locator("#chart").evaluate("""g => g.data.filter(t => t.meta === 'large-orders')
            .reduce((n,t) => n + t.x.length, 0)""")

    for width, height in ((1440, 900), (1366, 768), (1024, 720), (820, 700), (768, 768),
                          (440, 796), (390, 700), (320, 640)):
        page.set_viewport_size({"width": width, "height": height})
        for ticker in ("SPY", "QQQ", "SPX"):
            page.locator(f'[data-symbol="{ticker}"]').click()
            page.evaluate("scrollTo(0, 0)")
            drawn()
            assert page.locator("#symbol").inner_text() == ticker
            assert page.evaluate("""() => { const rect=s=>document.querySelector(s).getBoundingClientRect(); return rect("#intraday").top >= rect(".primary").bottom-1 && rect(".studiesRow").top >= rect("#intraday").bottom-1 }""")
            assert "Possible support" in page.locator("#gammaGuide").inner_text()
            assert "Crash" in page.locator("#warnings").inner_text() and "Rally" in page.locator("#warnings").inner_text()
            assert page.locator("#warnings .wrail").count()==2
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.evaluate("""() => ['.primary', '.nearest', '.levels', '.delta', '.changes']
                .every(selector => {
                    const el = document.querySelector(selector);
                    const bounds = el.getBoundingClientRect();
                    return bounds.width > 0 && bounds.height > 0 && bounds.top >= 0 &&
                        bounds.bottom <= document.documentElement.scrollHeight+1 && bounds.left >= 0 && bounds.right <= innerWidth;
                })"""), (width, height, ticker)
            toggle, menu = page.locator("#filterToggle"), page.locator("#priceFilters")
            assert menu.is_hidden() and toggle.get_attribute("aria-expanded") == "false"
            toggle.click()
            assert menu.is_visible() and toggle.get_attribute("aria-expanded") == "true"
            assert page.locator("#proxyField").is_visible() == (ticker == "SPX")
            assert page.locator("#filterContext").inner_text() == f"{ticker} · 5m · ET"
            assert page.locator("input[name=premium]").input_value() == ("500000" if ticker == "SPX" else "250000")
            assert page.evaluate("""[...document.querySelectorAll('#priceFilters,.filterBody,.filterRow,.chartbar')]
                .every(e => e.scrollWidth <= e.clientWidth + 1)"""), (ticker, width)
            page.keyboard.press("Escape")
            assert menu.is_hidden()
            assert page.locator('#nearTitle').inner_text() == "0DTE gamma"
            assert page.locator('#nearPlot .main-svg').first.is_visible()
            assert page.locator('#nearChart [data-near]').count() > 0
            assert orders() > 0
            assert page.locator('#bubbleToggle').get_attribute("aria-pressed") == "true"
            assert page.locator('#chart').evaluate("g => !g.data.some(t => /^EMA /.test(t.name))")
            assert page.locator('#deltaChart svg').is_visible() == (ticker != 'SPX')
            assert page.locator('#changes > div').count() == 4
            assert page.locator('#flowScopeHint').is_hidden()
            assert page.evaluate("""() => {
                const rows = [...document.querySelectorAll('#trades .tradeRow')];
                const fills = rows.map(row => row.querySelector('.flowRead small'))
                    .filter(el => /^(Buy|Sell) · [0-9]/.test(el.textContent));
                return fills.length > 0 && fills.every(el => el.offsetWidth > 0 && el.offsetHeight > 0)
                    && rows.every(row => row.scrollWidth <= row.clientWidth + 1);
            }"""), (ticker, width)
            assert page.evaluate("""Array.from(document.querySelectorAll('.bar,.levelRow,.context,.stat'))
                .every(b => b.scrollWidth <= b.clientWidth + 1)"""), (ticker, width)
    page.set_viewport_size({"width": 440, "height": 796})
    page.locator('[data-symbol="SPY"]').click()
    drawn()
    auto_count = orders()
    page.locator("#bubbleSettings").click()
    page.locator('[data-density="all"]').click()
    drawn()
    assert orders() > auto_count
    assert orders() == page.locator("#trades button").count()
    page.locator("#bubbleToggle").click()
    drawn()
    assert not orders()
    page.locator("#bubbleToggle").click()
    page.locator("#bubbleSettings").click()
    page.locator('[data-density="auto"]').click()
    drawn()
    assert orders() == auto_count
    # Click through Plotly's interaction layer, not directly on a hidden path.
    page.locator('#chart').evaluate("el=>el.scrollIntoView({block:'center',behavior:'instant'})")
    box = page.locator('#chart .scatterlayer path.point').first.bounding_box()
    page.mouse.click(box['x'] + box['width']/2, box['y'] + box['height']/2)
    page.locator("#pin").wait_for()
    assert page.locator("#trades button[aria-pressed=true]").count() == 1
    page.locator("#pin").click()
    page.locator("#bubbleSettings").click()
    page.locator('[data-kind="Call"]').click()
    assert page.locator('[data-type="Call"]').get_attribute("aria-pressed") == "true"
    assert set(page.locator(".tradeRow .right").all_inner_texts()) == {"C"}
    page.locator('[data-type="All"]').click()
    page.locator('[data-near]').first.click()
    assert "Net GEX" in page.locator("#pin").inner_text()
    assert page.locator("[data-near]").first.get_attribute("aria-pressed") == "true"
    page.locator("#pin").click()
    page.locator('[data-type="Put"]').click()
    assert set(page.locator(".tradeRow .right").all_inner_texts()) == {"P"}
    page.locator('[data-sort="premium"]').click()
    page.locator('[data-trade="0"]').click()
    assert "contracts" in page.locator("#printDetail").inner_text()
    assert page.locator("#pin").is_visible()
    page.locator("#pin").click()
    assert page.locator("#printDetail").is_hidden()
    page.locator('[data-gamma="net"]').click()
    page.locator("#center").click()
    page.locator(".strikeRow.atm").click()
    assert "Strike" in page.locator("#pin").inner_text()
    page.locator("button[data-level]").first.click()
    assert page.locator("button[data-level]").first.get_attribute("aria-pressed") == "true"
    page.locator('[data-symbol="QQQ"]').click()
    assert page.locator("#pin").is_hidden()
    assert page.locator('[data-type="All"]').get_attribute("aria-pressed") == "true"
    page.set_viewport_size({"width": 1340, "height": 1000})
    for period in INTERVALS:
        button = page.locator(f'[data-period="{period}"]')
        button.click()
        drawn()
        assert button.get_attribute("aria-pressed") == "true"
        assert page.locator("#bubbleToggle").is_disabled() == (period == "1D")
        assert bool(orders()) == (period != "1D")
        axis = "g => g.layout.xaxis.range"
        original = page.locator("#chart").evaluate(axis)
        page.locator('[data-action="in"]').click()
        drawn()
        assert page.locator("#chart").evaluate(axis) != original
        page.locator('[data-action="reset"]').click()
        drawn()
        assert page.locator("#chart").evaluate(axis) == original
    page.locator('[data-action="focus"]').click()
    assert page.locator("#levels").is_hidden()
    page.keyboard.press("Escape")
    assert page.locator("#levels").is_visible()
    page.locator("#healthButton").click()
    assert page.locator("#health").is_visible()
    assert not errors, errors


def check_filter_submit(browser, path, data):
    """Use the real iframe protocol with synthetic Streamlit snapshots."""
    host = path / "host.html"
    host.write_text("""<!doctype html>
        <script>
          window.events = [];
          window.addEventListener("message", e => {
            if (e.data.type === "streamlit:setComponentValue") events.push(e.data.value);
          });
        </script>
        <iframe src="index.html" width="400" height="900"></iframe>""", encoding="utf-8")
    page = browser.new_page(offline=True)
    page.set_default_timeout(6000)
    page.goto(host.as_uri())
    frame = page.frames[1]

    def render(snapshot):
        page.evaluate("""data => document.querySelector('iframe').contentWindow.postMessage(
            {type:'streamlit:render',args:{data}}, '*')""", snapshot)

    # A background history poll must not start a second chart runtime.
    render({"archiveOnly": True, "ticker": "SPY", "channel": "test-archive",
            "history": {"loading": True, "request": "one"}})
    page.wait_for_function("() => events.length === 1")
    assert page.evaluate("events.pop()") == {"ticker": "SPY", "poll": 1, "request": "one"}
    assert frame.locator("script[src='plotly.min.js']").count() == 0
    page.reload()
    frame = page.frames[1]
    render(data["SPY"]["5m"])
    frame.wait_for_selector("#chart .boxlayer path.box")
    assert frame.locator("script[src='plotly.min.js']").count() == 1
    menu = frame.locator("#priceFilters")
    frame.locator("#filterToggle").click()
    premium = menu.locator("[name=premium]")
    menu.locator("#profilePicker summary").click()
    for key in PROFILE_SWITCHES:
        menu.locator(f"[name={key}]").check()
    premium.fill("500000")
    menu.locator("[name=price_order_type]").select_option("Puts")
    menu.locator("[name=price_ema]").check()
    menu.locator("#studyPicker summary").click()
    menu.locator("[name=studies]").first.check()
    render(data["SPY"]["5m"])
    frame.wait_for_function("() => document.querySelector('#priceFilters').hidden === false")
    assert premium.input_value() == "500000"
    assert page.evaluate("events.length") == 0
    menu.locator("#applyFilters").click()
    page.wait_for_function("() => events.length === 1")
    event = page.evaluate("events[0]")
    assert menu.is_hidden() and event["ticker"] == "SPY" and event["interval"] == "5m"
    expected = data["SPY"]["5m"]["chartControls"]
    assert event["filters"] == dict(expected["values"], premium=500000, price_ema=True,
                                    price_order_type="Puts", studies=expected["choices"]["studies"][:1],
                                    **dict.fromkeys(PROFILE_SWITCHES, True))
    frame.locator("#filterToggle").click()
    premium.fill("1000000")
    menu.locator("#resetFilters").click()
    assert premium.input_value() == "250000"
    render(data["SPX"]["5m"])
    menu.wait_for(state="hidden")
    assert page.evaluate("events.length") == 1
    render(data["SPY"].pop("profile"))
    for kind in ("Bin", "Level", "Zone", "Event"):
        frame.locator("#profileOverlay .profile" + kind).first.wait_for(state="attached")
    frame.locator("#profileReadout").click()
    assert "VAH" in frame.locator("#profileDetail").inner_text()
    page.keyboard.press("Escape")
    assert frame.locator("#profileDetail").is_hidden()
    render(data["SPX"].pop("profile"))
    frame.wait_for_function("() => !document.querySelector('.profileBin') && document.querySelector('.profileEvent')")
    render(data["SPY"]["1D"])
    frame.locator("#profileReadout").wait_for(state="hidden")
    assert page.evaluate("events.length") == 1
    spy, qqq = data["SPY"]["5m"], data["QQQ"]["5m"]
    # A contract midpoint remains a reference even when direction is inferred.
    source = spy["prints"][-1]
    row = frame.locator(f'button[data-key="{source["flowId"]}"]')
    mid = dict(source, price=None, bid=None, ask=None, midPrice=4.975, hit="MID REF",
               reading="Bullish estimate", side="Buy", bias=1)
    render(dict(spy, prints=[*spy["prints"][:-1], mid],
                smartFlow=dict(spy["smartFlow"], summaryCount=1)))
    basis = frame.locator("#flowBasis")
    basis.wait_for()
    assert "Mid = contract midpoint" in basis.inner_text() and "checked side and aggression" in basis.inner_text()
    assert "Mid $4.975" in row.inner_text() and "@" not in row.inner_text()
    tip = row.get_attribute("title")
    assert "Contract midpoint $4.975" in tip and "Execution price unavailable" in tip
    assert "Estimated premium" in tip and "Bid" not in tip and "Ask" not in tip
    row.click()
    assert frame.locator("#printDetail").inner_text() == tip
    row.click()
    render(dict(spy, prints=[*spy["prints"][:-1], mid], smartFlow=dict(spy["smartFlow"], summaryCount=0)))
    frame.wait_for_function("() => !document.querySelector('#flowBasis').textContent.includes('aggression')")
    assert basis.is_visible() and "Mid = contract midpoint" in basis.inner_text()
    render(spy)
    basis.wait_for(state="hidden")
    assert "@ $" in row.inner_text() and "Execution price $" in row.get_attribute("title")
    # The component may request a published print ID, never an arbitrary symbol.
    frame.locator('[data-scope="focus"]').click()
    page.wait_for_function("() => events.length === 2")
    event = page.evaluate("events[1]")
    assert event["action"]=="scope" and event["watch"] and event["ticker"]=="SPY"
    target = next(r for r in qqq["prints"] if r["printX"] is not None)
    key = target["flowId"]
    focus = dict(spy["smartFlow"], watch=True, names=["SPY","QQQ"], ready=["SPY","QQQ"],
                 floors={"SPY":250000,"QQQ":250000}, others=[target])
    render(dict(spy,smartFlow=focus,scope="0 DTE · "+spy["session"]))
    frame.locator("#flowScopeHint").wait_for()
    assert "All DTE" in frame.locator("#flowScopeHint").inner_text()
    render(dict(spy,smartFlow=focus,scope="All DTE"))
    frame.locator("#flowScopeHint").wait_for(state="hidden")
    frame.locator(f'button[data-key="{key}"]').click()
    page.wait_for_function("() => events.length === 3")
    event=page.evaluate("events[2]")
    assert event["action"]=="locate" and event["ticker"]=="SPY" and event["flowId"]==key
    render(dict(qqq,smartFlow=dict(qqq["smartFlow"],watch=True,pin=key)))
    frame.locator(f'button[data-key="{key}"][aria-pressed="true"]').wait_for()
    assert frame.locator("#pin").is_visible()
    assert frame.locator("#flowTicker").inner_text()=="QQQ"
    render(dict(qqq,smartFlow=dict(qqq["smartFlow"],watch=True,pin="no-longer-available")))
    frame.locator("#locateStatus").wait_for()
    assert page.evaluate("events.length")==3
    frame.locator("#warnings").click()
    page.wait_for_function("() => events.length === 4")
    assert page.evaluate("events[3].action") == "warnings"
    assert page.evaluate("events[3].ticker") == "QQQ"
    page.close()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        board_assets(Path(tmp))
        preview = Path(tmp) / "index.html"
        snapshots = demo()
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        check_filter_submit(browser, Path(tmp), snapshots)
        payload = json.dumps(snapshots, allow_nan=False).replace("<", r"\u003c")
        tag = '<script src="bubbles.js">'
        markup = preview.read_text(encoding="utf-8").replace(
            tag, f'<script type="application/json" id="sampleData">{payload}</script>{tag}')
        preview.write_text(markup, encoding="utf-8")
        smoke(browser.new_page(offline=True), preview.as_uri())
        browser.close()
    print("Offline market board checks passed.")
