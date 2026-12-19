# Hybrid panel handoff

The UI changes are in index.html, pad-ui.css and pad-ui.js under executor-extension. The panel keeps its original scripts, IDs and local simulator navigation. The new UI only reads the local PAD controller subscription and invokes its fixed methods from trusted UI events. No executable strings, third-party libraries, website content or account values are needed. Export and import cross the controller boundary. The visual layer never owns a queue, user pairing information or outcome verification.

## Checks

JavaScript syntax passed. Chromium 158.0.8127.0 rendered the actual local HTML and CSS with an intercepted test origin, a synthetic PAD subscription and inactive legacy scripts. The harness exercised the SPY call default, SPXW put selection, arming, cancellation, charts with 300 synthetic input records, switching back to Observer and the gateway fragment. Fourteen widths from 200 to 1,024 CSS pixels had no horizontal document overflow. The input records were display fixtures only. The visual harness changes the origin check in memory and does not establish native connectivity or Chrome permission behavior. The available headless shell did not register a service worker in this panel-only attempt. Check the final integration report separately.

For manual checks, open the extension from a fresh dedicated test profile, verify the disconnected state and try keyboard focus, permission denial, zoom, connection, a single demo, stop, lock recovery, import and chart readings. Open Executor tools to check the original dashboard. Confirm a stopped session cannot send a second signal. Use only the isolated terminal. If focusing the side panel leaves the terminal unfocused and the flow stops, preserve the failure and investigate the desktop focus handoff.

## Legacy regressions

The original 2.3.3 Studio and Bid/Ask suites passed all 33 existing cases against this panel markup and classic controllers in 53.22 seconds. The isolated harness replaced the Chrome APIs and intercepted all page requests. Those tests exercise the classic views without invoking the new hybrid controller. To reproduce, put the new executor-extension directory beside the original 2.3.3 tests directory in a temporary folder and run the following command from that folder with pytest and Playwright installed.

```sh
python -m pytest --noconftest -q tests/test_executor_studio.py tests/test_price_buttons_test_executor_studio.py
```

## Integrated panel and fixture bridge

The final panel test harness passed 23 cases in 16.64 seconds with the bundled controllers and ledger. Chrome API objects, storage and Native Messaging responses were synthetic, and browser network access was blocked. It covered narrow widths, legacy access and inspector gating, a missing companion, a declined permission, the gateway fragment, demo intent fields across all four roots, repeated and untrusted clicks, invalid limits, a lock, mismatched success replies, long diagnostic values, provisional verification and imported charts. A synthetic Paper Mirror frame reached the mock port only after an explicit watch and a new ledger arrival. Stale, missing-ledger and sequence-gap signals stopped. Disconnects, permission removal and terminal closure cancelled the watch.

The controller uses a fixed API boundary. The panel displays the browser's provisional match as awaiting PAD readback. It displays a completed result only when its controller reports the finished trial. Imported measurements are identified and plotted separately. They do not affect the active session's readback, successful and failed counts or export. Charts use nearest rank and retain at most 300 local plus 300 imported records. The numbers in the visual tests are synthetic and should never be included in the measured latency benchmark.

Run from the lab root with pytest and Chromium available.

```sh
python -m pytest --noconftest -q tests/test_panel.py
```
