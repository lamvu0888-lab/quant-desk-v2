"""Local E2E smoke. Run inside a disposable test database, never production."""

import asyncio, os, secrets, base64, tempfile, sys, json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.async_api import async_playwright, expect
from execution_lab.gateway import Host, serve
from execution_lab.terminal import start, ROOT
from research_journal import Journal


async def exercise(page, key):
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    await page.locator("#key").fill(base64.b64encode(key).decode())
    await page.locator("#connect").click()
    await expect(page.locator("#banner")).to_contain_text("Connected")

    async def click(name):
        await page.get_by_role("button", name=name, exact=True).first.click(
            timeout=5000
        )

    await page.locator("#mode").select_option("Mock Automatic")
    await click("Execution")
    await expect(page.locator("#live")).to_contain_text("Option chain")
    await click("Prepare mock entry")
    await expect(page.locator("#notice")).to_contain_text("FILLED")
    await click("Positions")
    await expect(page.locator("#live")).to_contain_text("SPXW")
    await click("Exit all")
    await click("History")
    await expect(page.locator("#live")).to_contain_text("CLOSED")
    await click("Accounts")
    await click("Create")
    await expect(page.locator("#live")).to_contain_text("MOCK-005")
    await page.locator("#mode").select_option("Mock Manual")
    await click("Execution")
    await page.locator("#symbol").select_option("QQQ")
    await click("Prepare mock entry")
    await click("Execute mock order")
    await click("Positions")
    await expect(page.locator("#live")).to_contain_text("QQQ")
    await click("Emergency stop")
    await expect(page.locator("#banner")).to_contain_text("HALTED")
    await expect(page.locator("#live")).to_contain_text("No records")
    assert not errors, errors


async def test(extensions=False):
    key = secrets.token_bytes(32)
    with tempfile.TemporaryDirectory() as f:
        j = Journal(
            path=Path(f) / "sandbox.sqlite",
            dsn=os.getenv("QUANT_DESK_TEST_PG_DSN", ""),
            initialize=False,
        )
        h = Host(key, j=j)
        async with serve(
            h.handler, "127.0.0.1", 8769, max_size=16384, compression=None
        ):
            task = asyncio.create_task(h.run())
            http = start()
            try:
                async with async_playwright() as p:
                    flags = ["--disable-dev-shm-usage", "--disable-gpu"]
                    if extensions:
                        dirs = (
                            str(ROOT) + "," + str(ROOT.parent / "tradingview_extension")
                        )
                        flags += [
                            "--disable-extensions-except=" + dirs,
                            "--load-extension=" + dirs,
                        ]
                    ctx = await p.chromium.launch_persistent_context(
                        f + "/chrome",
                        channel="chromium",
                        headless=True,
                        executable_path=os.getenv("QD_CHROME") or (
                            os.getenv("QD_CHROMIUM_PATH") if "--worker-fixture" in sys.argv else None
                        ),
                        args=flags,
                    )
                    page = await ctx.new_page()
                    page.on(
                        "console",
                        lambda msg: (
                            print("console", msg.type, msg.text[:160])
                            if msg.type == "error"
                            else None
                        ),
                    )
                    page.on(
                        "pageerror", lambda err: print("Page error", str(err)[:120])
                    )
                    if extensions:
                        for _ in range(80):
                            if len(ctx.service_workers) >= 2:
                                break
                            await asyncio.sleep(0.1)
                        workers = ctx.service_workers
                        assert len(workers) == 2, [w.url for w in workers]
                        tv = await ctx.new_page()
                        await tv.goto(
                            next(
                                w.url
                                for w in workers
                                if w.url.endswith("/background.js")
                            ).replace("background.js", "popup.html")
                        )
                        await expect(tv.get_by_role("heading", name="Quant Desk", exact=True)).to_be_visible()
                        await page.goto(
                            next(
                                w.url for w in workers if w.url.endswith("/worker.js")
                            ).replace("worker.js", "index.html")
                        )
                        await expect(page.locator("#tv-read")).to_be_enabled()
                        await expect(page.locator("#dx-scan")).to_be_enabled()
                        await tv.close()
                    else:
                        if "--worker-fixture" in sys.argv:
                            # The shipping worker is unchanged. Inline its packaged
                            # imports in the isolated test closure only.
                            worker = (ROOT / "worker.js").read_text()
                            for script in ("link.js", "ledger.js"):
                                directive = f'importScripts("{script}");'
                                assert worker.count(directive) == 1
                                worker = worker.replace(directive, (ROOT / script).read_text())
                            api = (ROOT.parent / "tests" / "mock_worker_fixture.js").read_text()
                            await page.add_init_script(
                                '(() => {"use strict";\n' + api + worker + "\n})();"
                            )

                            async def panel_script(route):
                                name = route.request.url.rsplit("/", 1)[-1]
                                source = (ROOT / name).read_text()
                                condition, value = {
                                    "ui.js": ('location.protocol === "chrome-extension:"', "true"),
                                    "studio.js": ('location.protocol!=="chrome-extension:"', "false"),
                                }[name]
                                assert source.count(condition) == 1
                                await route.fulfill(
                                    status=200, body=source.replace(condition, value),
                                    content_type="text/javascript",
                                )

                            for script in ("ui.js", "studio.js"):
                                await ctx.route("http://127.0.0.1:8770/" + script, panel_script)
                        await page.goto("http://127.0.0.1:8770/")
                    if "--worker-fixture" in sys.argv and not extensions:
                        await expect(page.locator("#qd-mode")).to_be_enabled()
                        await page.get_by_role("link", name="Paper Mirror", exact=True).click()
                    await exercise(page, key)
                    if "--worker-fixture" in sys.argv and not extensions:
                        status = await page.evaluate(
                            "() => chrome.runtime.sendMessage({v:1,channel:'qd-ledger',op:'read'})"
                        )
                        assert status["ok"] and status["locked"] and status["rows"] == []
                        await expect(page.locator("#qd-unlock")).to_be_visible()
                    await ctx.close()
                    await asyncio.sleep(0.4)
                    history = h.log.tail()
                    assert len([x for x in history if x["event"] == "CLOSED"]) == 2
                    assert not h.log.read()["accounts"]["MOCK-001"]["positions"]
                    print(
                        json.dumps(
                            [
                                x
                                for x in history
                                if x["event"]
                                in ("RECEIPT", "OPENED", "CLOSED", "DISCONNECTED")
                            ]
                        )
                    )
            finally:
                http.shutdown()
                if task.done():
                    task.result()
                task.cancel()


if __name__ == "__main__":
    asyncio.run(test("--extensions" in sys.argv))
