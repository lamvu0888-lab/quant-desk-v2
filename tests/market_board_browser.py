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
                             premium=250_000, order_type="Calls & puts")


def smoke(page, url):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(4000)
    page.goto(url)
    page.wait_for_selector("button[data-trade]")
    assert page.locator("#symbol").inner_text() == "SPY"
    for width in (1440, 1024, 820, 768, 390, 320):
        page.set_viewport_size({"width": width, "height": 900})
        for ticker in ("SPY", "QQQ", "SPX"):
            page.locator(f'[data-symbol="{ticker}"]').click()
            assert page.locator("#symbol").inner_text() == ticker
            assert page.locator('[data-study="vwap"]').is_disabled() == (ticker == "SPX")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert page.evaluate("""Array.from(document.querySelectorAll('.bar,.levelRow,.context,.stat'))
                .every(b => b.scrollWidth <= b.clientWidth + 1)"""), (ticker, width)
    page.locator('[data-symbol="SPY"]').click()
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
    for period in (15, 5, 3, 1):
        button = page.locator(f'[data-period="{period}"]')
        button.click()
        assert button.get_attribute("aria-pressed") == "true"
        assert page.locator("#noBars").is_hidden()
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
