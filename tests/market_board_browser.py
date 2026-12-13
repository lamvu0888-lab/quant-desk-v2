"""Optional offline QA. Run from the repo root as described in docs/MARKET_WORKSPACE.md."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os

from playwright.sync_api import sync_playwright
from streamlit.testing.v1 import AppTest

from market_board import INTERVALS, board_assets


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
            widget = app.segmented_control(key="overview_timeframe")
            if widget.value != interval:
                widget.set_value(interval).run()
            assert not app.exception, app.exception
            (board,) = (n.proto for n in app.get("component_instance")
                        if n.proto.component_name.endswith(".market_board"))
            data = json.loads(board.json_args)["data"]
            assert (data["mode"], data["ticker"], data["interval"]) == ("Preview", ticker, interval)
            snapshots[ticker][interval] = data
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
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.evaluate("""() => ['.primary', '.nearest', '.levels', '.delta', '.changes']
                .every(selector => {
                    const el = document.querySelector(selector);
                    const bounds = el.getBoundingClientRect();
                    return bounds.width > 0 && bounds.height > 0 && bounds.top >= 0 &&
                        bounds.bottom <= innerHeight && bounds.left >= 0 && bounds.right <= innerWidth;
                })"""), (width, height, ticker)
            assert page.locator('#nearTitle').inner_text() == "0DTE gamma"
            assert page.locator('#nearPlot .main-svg').first.is_visible()
            assert page.locator('#nearChart [data-near]').count() > 0
            assert orders() > 0
            assert page.locator('#bubbleToggle').get_attribute("aria-pressed") == "true"
            assert page.locator('#chart').evaluate("g => !g.data.some(t => /^EMA /.test(t.name))")
            assert page.locator('#deltaChart svg').is_visible() == (ticker != 'SPX')
            assert page.locator('#changes > div').count() == 4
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


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        board_assets(Path(tmp))
        preview = Path(tmp) / "index.html"
        payload = json.dumps(demo(), allow_nan=False).replace("<", r"\u003c")
        tag = '<script src="plotly.min.js">'
        markup = preview.read_text(encoding="utf-8").replace(
            tag, f'<script type="application/json" id="sampleData">{payload}</script>{tag}')
        preview.write_text(markup, encoding="utf-8")
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        smoke(browser.new_page(offline=True), preview.as_uri())
        browser.close()
    print("Offline market board checks passed.")
