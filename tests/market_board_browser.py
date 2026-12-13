"""Optional offline QA. Run from the repo root as described in docs/MARKET_WORKSPACE.md."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os

from playwright.sync_api import sync_playwright

from terminal_demo import DEMO_AT, DemoStore
from terminal_views import Desk, read_workspace
from workspace_data import workspace_payload


def demo(ticker):
    desk = Desk(ticker, DEMO_AT, DemoStore(ticker), True, False, 0, False)
    read = read_workspace(desk)
    tape, feed = desk.tape(min_premium=250_000)
    return workspace_payload(desk, read, {"status": "WAIT", "score": 0}, tape, feed,
                             premium=250_000, order_type="Calls & puts",
                             nearest=(0, desk.expiry, read["gamma_feed"]))


def smoke(page, url):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(4000)
    page.goto(url)
    page.wait_for_selector("button[data-trade]")
    assert page.locator("#symbol").inner_text() == "SPY"
    for width, height in ((1440, 900), (1366, 768), (1024, 720), (820, 700), (768, 768),
                          (440, 796), (390, 700), (320, 640)):
        page.set_viewport_size({"width": width, "height": height})
        for ticker in ("SPY", "QQQ", "SPX"):
            page.locator(f'[data-symbol="{ticker}"]').click()
            assert page.locator("#symbol").inner_text() == ticker
            assert page.locator('[data-study="vwap"]').is_disabled() == (ticker == "SPX")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.evaluate("scrollTo(0, 0)")
            page.evaluate("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")
            assert page.evaluate("""() => ['#drawing', '.flowLabel', '.nearest', '.levels', '.delta', '.changes']
                .every(selector => {
                    const el = document.querySelector(selector);
                    const bounds = el.getBoundingClientRect();
                    return bounds.width > 0 && bounds.height > 0 && bounds.top >= 0 &&
                        bounds.bottom <= innerHeight && bounds.left >= 0 && bounds.right <= innerWidth &&
                        el.scrollHeight <= el.clientHeight+1;
                })"""), (width, height, ticker)
            assert page.locator('#nearChart [data-near]').count() > 0
            assert page.locator('#bubbles button').count() > 0
            assert page.locator('#bubbleToggle').get_attribute("aria-pressed") == "true"
            for study in ("fast", "slow"):
                assert page.locator(f'[data-study="{study}"]').get_attribute("aria-pressed") == "true"
            assert page.locator('#deltaChart svg').is_visible() == (ticker != 'SPX')
            assert page.locator('#changes > div').count() == 4
            assert page.evaluate("""Array.from(document.querySelectorAll('.bar,.levelRow,.context,.stat'))
                .every(b => b.scrollWidth <= b.clientWidth + 1)"""), (ticker, width)
    page.locator('[data-symbol="SPY"]').click()
    # Trade bubbles are on the main EMA pane. Auto suppresses collisions but
    # preserves true time/price, including when the chart interval changes.
    dots = page.locator("#bubbles button")
    auto_count = dots.count()
    assert auto_count and page.locator("#bubbleToggle").is_visible()
    page.locator("#bubbleSettings").click()
    page.locator('[data-density="all"]').click()
    assert dots.count() > auto_count
    assert dots.count() == page.locator("#trades button").count()
    page.locator("#bubbleToggle").click()
    assert not dots.count()
    assert page.locator('[data-study="fast"]').get_attribute("aria-pressed") == "true"
    page.locator("#bubbleToggle").click()
    page.locator("#bubbleSettings").click()
    page.locator('[data-density="auto"]').click()
    assert dots.count() == auto_count
    first = dots.first
    first.hover()
    assert "Bid / ask" in page.locator("#bubbleTip").inner_text()
    first.click()
    assert page.locator("#pin").is_visible()
    assert page.locator("#trades button[aria-pressed=true]").count() == 1
    assert first.get_attribute("aria-label").split(" ET")[0] in page.locator("#pin").inner_text()
    page.locator("#pin").click()
    page.locator("#bubbleSettings").click()
    page.locator('[data-kind="Call"]').click()
    assert page.locator('[data-type="Call"]').get_attribute("aria-pressed") == "true"
    assert set(dots.all_inner_texts()) == {"C"}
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
    assert page.locator("#drawing circle").count() == 1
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
    dots.last.click()
    selected = page.locator('#bubbles [aria-pressed="true"]')
    trade = selected.get_attribute("aria-label")
    for period in (15, 5, 3, 1):
        button = page.locator(f'[data-period="{period}"]')
        button.click()
        assert button.get_attribute("aria-pressed") == "true"
        assert page.locator("#noBars").is_hidden()
        for action in ("in", "fit"):
            page.locator(f'[data-action="{action}"]').click()
            assert selected.get_attribute("aria-label") == trade
            # The tape pin is drawn independently in the price SVG. Its
            # center and the HTML bubble must agree to within one CSS pixel.
            assert selected.evaluate("""el => {
                const dot = el.getBoundingClientRect();
                const pin = document.querySelector('#drawing circle').getBoundingClientRect();
                return Math.hypot(dot.x + dot.width/2 - pin.x - pin.width/2,
                                  dot.y + dot.height/2 - pin.y - pin.height/2) < 1;
            }"""), (period, action)
    page.locator("#pin").click()
    page.locator("#flowMode").click()
    assert "Cumulative" in page.locator("#flowMode").inner_text()
    page.locator("#chartStyle").click()
    assert page.locator("#chartStyle").get_attribute("aria-label") == "Switch to candles"
    page.locator('[data-action="focus"]').click()
    assert page.locator("#levels").is_hidden()
    page.locator("#plot").press("ArrowLeft")
    assert page.locator("#pointer svg").count() == 1
    full = page.locator("#chartTime").inner_text()
    page.locator("#plot").press("+")
    assert page.locator("#chartTime").inner_text() != full
    page.locator("#plot").press("Home")
    assert page.locator("#chartTime").inner_text() == full
    page.keyboard.press("Escape")
    assert page.locator("#levels").is_visible()
    page.locator("#healthButton").click()
    assert page.locator("#health").is_visible()
    assert not errors, errors


if __name__ == "__main__":
    source = Path(__file__).resolve().parents[1] / "market_workspace"
    snapshots = {ticker: demo(ticker) for ticker in ("SPY", "SPX", "QQQ")}
    payload = json.dumps(snapshots, allow_nan=False).replace("<", r"\u003c")
    markup = (source / "index.html").read_text(encoding="utf-8").replace(
        "<head>", f'<head><base href="{source.as_uri()}/"><script type="application/json" id="sampleData">{payload}</script>')
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        preview = Path(tmp) / "index.html"
        preview.write_text(markup, encoding="utf-8")
        browser = pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"))
        page = browser.new_page(offline=True)
        smoke(page, preview.as_uri())
        browser.close()
    print("Offline market board checks passed.")
