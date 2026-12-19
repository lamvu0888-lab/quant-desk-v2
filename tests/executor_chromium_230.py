"""Opt-in Executor smoke test in a fresh Chrome for Testing profile, with real APIs.

Run from the repository root after 'python -m playwright install --no-shell chromium':
    python tests/executor_chromium_230.py
To repeat on the exact unpacked ZIP, pass --extension /path/to/unpacked.
All HTTP(S) traffic is blocked. The gateway and broker are never started.
"""
import argparse
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright, expect

DEFAULT = Path(__file__).resolve().parents[1] / "executor-extension"
TEST_ID = "demo-chromium-restart"


def digest(root):
    result = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_file():
            result.update(path.relative_to(root).as_posix().encode() + b"\0")
            result.update(hashlib.sha256(path.read_bytes()).digest())
    return result.hexdigest()


def event(name, **values):
    print(json.dumps({"test": name, **values}, sort_keys=True), flush=True)


def launch(pw, profile, root, executable):
    args = [
        "--disable-extensions-except=" + str(root),
        "--load-extension=" + str(root),
        "--disable-background-networking",
        "--host-resolver-rules=MAP * ~NOTFOUND",
    ]
    ctx = pw.chromium.launch_persistent_context(
        profile, channel="chromium", headless=True, executable_path=executable,
        args=args, viewport={"width": 380, "height": 860},
    )
    ctx.set_default_timeout(10_000)
    ctx.route(re.compile(r"^https?://"), lambda route: route.abort())
    ctx.route_web_socket(re.compile(r"^wss?://"), lambda socket: socket.close())
    event("browser", version=ctx.browser.version)
    return ctx


def installed_id(ctx):
    def is_executor(worker):
        url = urlsplit(worker.url)
        return url.scheme == "chrome-extension" and url.path == "/worker.js"

    worker = next((w for w in ctx.service_workers if is_executor(w)), None)
    if worker is None:
        worker = ctx.wait_for_event("serviceworker", predicate=is_executor, timeout=12_000)
    identifier = urlsplit(worker.url).hostname
    assert identifier and re.fullmatch(r"[a-p]{32}", identifier)
    return identifier


def open_panel(ctx, identifier, version, errors):
    # The runtime page exercises packaged scripts with the real extension origin.
    # Browser toolbar placement and the native side-panel container remain manual.
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(error.name))
    page.goto("chrome-extension://" + identifier + "/index.html")
    assert page.evaluate("chrome.runtime.getManifest().version") == version
    assert page.evaluate("chrome.runtime.id") == identifier
    expect(page.locator("header")).to_contain_text("REAL ORDERS LOCKED")
    assert page.evaluate("typeof chrome.scripting.executeScript === 'function'")
    assert not page.evaluate(
        "() => chrome.permissions.contains({origins:['https://trade.vanquishtrader.com/*']})"
    )
    if version == "2.3.1":
        expect(page.locator("#qd-mode")).to_be_visible()
        assert page.locator("#qd-mode option").evaluate_all(
            "opts=>opts.map(o=>o.value).sort()"
        ) == sorted(["observer", "inspector", "learning", "demo", "assisted", "simulation"])
    return page


def ledger(page, op, **kwargs):
    payload = dict(v=1, channel="qd-ledger", op=op, **kwargs)
    result = page.evaluate(
        """m => Promise.race([chrome.runtime.sendMessage(m),new Promise((_,reject)=>
          setTimeout(()=>reject(new Error("No ledger reply within 5 seconds")),5000))])""",
        payload,
    )
    assert isinstance(result, dict) and isinstance(result.get("locked"), bool)
    return result


def check_original(row):
    assert row["outcome"] == "mismatch" and row["last"] == "expired"
    assert row["match"] >= row["start"] > 0
    assert TEST_ID not in json.dumps(row)


def local_demo(page):
    """Only the built-in local simulator, never an external permission prompt."""
    page.select_option("#qd-mode", "demo")
    page.locator('[data-view="demo"]').click()
    expect(page.locator("#qd-env")).to_have_value("local")
    page.locator('[data-demo="call"]').click()
    expect(page.locator("#qd-demo-result")).to_contain_text("SPY")
    expect(page.locator("#qd-demo-result")).to_contain_text("verified")
    expect(page.locator("#qd-simulate")).to_be_disabled()
    assert not page.evaluate(
        "() => chrome.permissions.contains({origins:['https://trade.vanquishtrader.com/*']})"
    )
    page.reload()
    expect(page.locator("#qd-mode")).to_have_value("observer")
    event("local-demo-reload", result="pass")


def stop_worker(ctx, identifier):
    # Target only the unpacked test extension. Use a plain spare page for CDP.
    cdp = ctx.new_cdp_session(ctx.new_page())
    expected = "chrome-extension://" + identifier + "/worker.js"
    def targets():
        return [t["targetId"] for t in cdp.send("Target.getTargets")["targetInfos"]
                if t["type"] == "service_worker" and t["url"] == expected]
    try:
        active = targets()
        assert len(active) == 1, "Expected the test extension worker to be running"
        cdp.send("Target.closeTarget", {"targetId": active[0]})
        deadline = time.monotonic() + 6
        while active[0] in targets() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert active[0] not in targets(), "Original worker did not terminate"
    finally:
        cdp.detach()


def smoke(root, executable, baseline):
    manifest = json.loads((root / "manifest.json").read_text())
    version = manifest["version"]
    assert manifest["manifest_version"] == 3
    assert version == ("2.2.1" if baseline else "2.3.1")
    event("build", version=version, tree_sha256=digest(root))
    with tempfile.TemporaryDirectory(prefix="qd-executor-test-") as profile, sync_playwright() as pw:
        errors = []
        ctx = launch(pw, profile, root, executable)
        try:
            identifier = installed_id(ctx)
            page = open_panel(ctx, identifier, version, errors)
            event("unpacked-install", result="pass")
            if baseline:
                return
            expect(page.locator("#qd-mode")).to_have_value("observer")
            assert ledger(page, "read")["locked"] is False
            local_demo(page)
            now = int(time.time()*1000)
            claimed = ledger(page, "reserve", id=TEST_ID, data={"start":now,"kind":"demo"})
            assert claimed["ok"] and claimed["fresh"]
            first = ledger(page, "record", id=TEST_ID,
                           data={"outcome":"mismatch","reason":"contract","match":now+1})
            assert first["ok"]
            after = ledger(page, "record", id=TEST_ID, data={"outcome":"expired"})
            def verify_row(response):
                matching = [row for row in response["rows"] if row["key"] == claimed["key"]]
                assert len(matching) == 1
                check_original(matching[0])
            verify_row(after)
            event("first-result-preserved", result="pass")
            page.locator("#qd-lock").click()
            expect(page.locator("#qd-unlock")).to_be_visible()
            assert ledger(page, "read")["locked"] is True
            assert not ledger(page,"reserve",id="demo-blocked",data={"kind":"demo"})["ok"]
            event("emergency-lock", result="pass")
            page.close()
            stop_worker(ctx, identifier)
            page = open_panel(ctx, identifier, version, errors)
            recovered = ledger(page, "read")
            assert recovered["ok"] and recovered["locked"]
            verify_row(recovered)
            event("worker-revival", result="pass")
            page.close()
        finally:
            ctx.close()
        ctx = launch(pw, profile, root, executable)
        try:
            # Use the identity discovered at installation. Reopening the page
            # also wakes the worker on builds that do not start it at launch.
            page = open_panel(ctx, identifier, version, errors)
            expect(page.locator("#qd-unlock")).to_be_visible()
            restored = ledger(page, "read")
            assert restored["locked"]
            verify_row(restored)
            page.locator("#qd-unlock").click()
            expect(page.locator("#qd-unlock")).to_be_hidden()
            expect(page.locator("#qd-mode")).to_have_value("observer")
            assert not ledger(page, "read")["locked"]
            duplicate = ledger(page, "reserve", id=TEST_ID, data={"kind":"demo"})
            assert not duplicate["ok"] and duplicate["error"] == "duplicate"
            assert not errors, f"{len(errors)} extension page error(s)"
            event("browser-restart-lock-and-deduplication", result="pass")
        finally:
            ctx.close()


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extension", type=Path, default=DEFAULT)
    parser.add_argument("--browser", default=os.environ.get("QD_CHROME"))
    parser.add_argument("--baseline", action="store_true", help="Only check installation of 2.2.1")
    opts=parser.parse_args()
    smoke(opts.extension.resolve(),opts.browser,opts.baseline)
