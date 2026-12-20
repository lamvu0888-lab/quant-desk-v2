"""Actual unpacked extension on a synthetic TradingView page. No external requests."""
import re
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright, Error

ROOT = Path(__file__).resolve().parents[1] / "tradingview_extension"
URL = "https://www.tradingview.com/chart/qd-bubble-qa/"

with tempfile.TemporaryDirectory() as profile, sync_playwright() as pw:
    ctx = pw.chromium.launch_persistent_context(
        profile, channel="chromium", headless=True,
        args=[f"--disable-extensions-except={ROOT}", f"--load-extension={ROOT}",
              "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"],
        viewport={"width": 1000, "height": 700},
    )
    try:
        def route(r):
            if r.request.url == URL:
                r.fulfill(content_type="text/html", body="<html><body><div>Offline chart fixture</div></body></html>")
            else:
                r.abort()
        ctx.route(re.compile(r"^https?://"), route)
        ctx.route_web_socket(re.compile(r"^wss?://"), lambda s: s.close())
        page = ctx.new_page()
        cdp = ctx.new_cdp_session(page)
        worlds = []
        cdp.on("Runtime.executionContextCreated", lambda e: worlds.append(e["context"]["id"]))
        cdp.send("Runtime.enable")
        page.goto(URL)
        page.locator("#qd-tv-root").wait_for(state="attached", timeout=15000)
        world = None
        for _ in range(30):
            for w in list(worlds):
                try:
                    value = cdp.send("Runtime.evaluate", {"contextId": w, "expression":
                        "typeof QDeskChart", "returnByValue": True})
                    if value["result"].get("value") == "object":
                        world = w
                        break
                except Error:
                    pass
            if world is not None:
                break
            page.wait_for_timeout(200)
        assert world is not None, "Actual injected chart module not found"
        result = cdp.send("Runtime.evaluate", {"contextId": world, "returnByValue": True,
            "expression": """(() => {
              const chart=QDeskChart.create(),t=1797861600,r={left:10,top:20,width:400,height:250},
                 axis={seconds:60,bars:[[t,100,160]]},map={chartRect:r,at:p=>100-(p-6000)*4};
              const item=(id,type,side)=>({id,type,side,premium_usd:1000000,time:new Date((t+5)*1000).toISOString(),spot:6000});
              const snapshot={symbol:"SPY",orders:[item("cb","call","bought"),item("ps","put","sold"),item("pb","put","bought"),item("cs","call","sold")]};
              const depth={symbol:"ES1!",prints:[{side:"buy",t:t+10,price:6001,size:5},{side:"sell",t:t+11,price:6001,size:5}]};
              chart.draw(map,axis,snapshot,"off",depth,1,true,65,55,null);
              const groups=[...[...document.querySelectorAll("#qd-live-overlay")].at(-1).querySelectorAll("[data-qd-bubbles]")];
              const rows=groups.flatMap(g=>[...g.querySelectorAll("[data-qd-bubble-id]")]).map(n=>({
                   side:n.dataset.qdBubbleSide, fill:getComputedStyle(n).fill, fillOpacity:getComputedStyle(n).fillOpacity, stroke:getComputedStyle(n).stroke}));
              const leaders=groups[0].querySelectorAll("[data-qd-bubble-leader]").length, hit=chart.byIds(["ps"])[0];
              chart.setBubbleOpacity(35);
              return {rows,leaders,offset:hit.offset,spot:hit.item.spot,anchorY:hit.anchorY,
                opacities:groups.map(g=>getComputedStyle(g).opacity)};
            })()"""})
        assert "exceptionDetails" not in result, result.get("exceptionDetails")
        actual = result["result"]["value"]
        assert len(actual["rows"]) == 6, actual
        for row in actual["rows"]:
            buy = row["side"] in ("buy", "bought")
            assert (row["fill"] != "none") == buy, row
            assert row["fillOpacity"] == ("1" if buy else "0"), row
        assert actual["leaders"] > 0 and actual["offset"]
        assert actual["spot"] == 6000 and actual["anchorY"] == 120
        assert actual["opacities"] == ["0.35", "0.35"], actual
        print("PASS actual extension injection, Chromium SVG styles, leaders, hit mapping, opacity")
        print("Synthetic page only; no live chart or account accessed.")
    finally:
        ctx.close()
