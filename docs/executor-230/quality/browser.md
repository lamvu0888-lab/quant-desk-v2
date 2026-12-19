# Browser lifecycle verification

Checked on December 19, 2026 with Playwright for Python 1.62.0 and an isolated Linux test profile. The original Windows Chrome session was inaccessible to this test. No user profile, gateway, trading account or broker page is used.

## Scope

The executable test at `tests/executor_chromium_230.py` uses the [persistent Chromium extension harness](https://playwright.dev/python/docs/chrome-extensions). It discovers the extension identity from the running worker. It opens the exact packaged panel document at its extension origin. It first checks the manifest version, access defaults and locked status, then performs a local SPY demo and reloads the page. It checks that the first mismatch survives expiry, locks the panel and verifies the worker's lock response. The harness targets only that worker using the [Chrome termination test method](https://developer.chrome.com/docs/extensions/how-to/test/test-serviceworker-termination-with-puppeteer). It reopens the page and restarts the browser against the same disposable profile. The lock and the first result must survive. Returning to Observer requires an explicit click and the same signal ID must be rejected as a duplicate.

The script aborts HTTP, HTTPS and WebSocket requests and declines to use a pre-existing browser profile. It never requests broker permissions. Its `tree_sha256` digest hashes each file's relative path and a zero byte followed by the binary SHA-256 digest of that file, in sorted path order. This identifies extracted contents independently of ZIP metadata.

## Local evidence

| Check | Result | Scope |
| --- | --- | --- |
| Full browser dependency check | Pass | Google Chrome for Testing 151.0.7922.34 executed its version check and linked all required libraries. |
| Executor 2.2.1 install attempt | Blocked before installation | The host does not permit the Linux local process singleton socket required by Chrome. Both normal headless mode and single process test mode stopped before window creation. |
| Executor 2.3.0 candidate | Blocked before installation | Full Chrome stopped at the same mandatory OS socket. Extension installation, panel startup, demo, emergency lock, restart and worker recovery remain unverified in this environment. |
| Headless shell control | No extension worker | Chromium headless shell 158.0.8127.0 launched both directories but exposed no extension worker. The candidate timed out after 12 seconds waiting for the worker. |
| Worker termination test method | Pass for a normal web worker registration | A disposable loopback-only service worker appeared as one target and disappeared after the test requested closure. This does not establish extension termination or recovery. |
| Native side panel, keyboard, Windows upgrade prompts, permission grant and revocation | Not run | Require the authorized Chrome UI. |
| Signed-in Vanquish, actual broker account and external order lifecycle | Not run | No live site or order is in scope for this harness. |

The baseline unpacked tree had digest `7f3c59b5eac7bfceac0ceba1059f5feb2a414d66ed6a5c8d73fd763b2b8e30f6`. Both candidate launch checks used tree `3f585e33c862aa22141dc8e7bbf3bb472c51ad65eb1476938fb68ed1357c5e5b`. Any later edits require another run. These results describe a launch prerequisite, not a determination of extension compatibility.

## Repeat on a supported runner

With Playwright installed in a test environment and a current full Chromium build, run the following from the repository root.

```sh
python -m playwright install --with-deps chromium --no-shell
python tests/executor_chromium_230.py
```

For a release check, extract the install ZIP to an empty directory and pass `--extension PATH` pointing directly at the directory containing `manifest.json`. An explicit Chrome for Testing executable can be supplied via `--browser PATH`. Each passing stage prints one JSON record. A launch error, missing worker, timeout or failed assertion prevents a pass. A prepared CI job requires its own completed run as evidence.

## Manual Windows checks

Back up the installed directory, replace its files in place and reload the existing extension. Check the version, the original extension ID and REAL ORDERS LOCKED. Verify observer mode, keyboard navigation and recovery after closing the panel. In a test with no gateway connection, perform a local demo, engage Emergency stop, restart Chrome, reopen the panel and verify the lock persists. Return to Observer explicitly. On the authorized site, check that access denial leaves controls inactive before trying any site-specific read. Inspect by hovering over a supported non-executable label. Never click a quote or order control for a test. Verify expiry, strike, right, root and both displayed prices independently and document any discrepancy with the sanitized diagnostics.
