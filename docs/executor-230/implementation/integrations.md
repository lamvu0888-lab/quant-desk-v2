# Vanquish element inspection and observation

Reviewed 19 December 2026. The integration is the packaged `executor-extension/inspect.js` entry point `qdInspect`. The side panel injects this function into the selected document in Chrome's isolated world using the existing optional permission for `https://trade.vanquishtrader.com/*`. Top-frame and exact-origin checks also run inside the injected function. There is no broker URL supplied by the page, no page message bridge, and no broker API, credential, or network dependency in this module.

## Where the evidence applies

The sanitized December 18 header structure describes the separate calls, strike and puts panes, detached headers, a painted span marked hidden from accessibility underneath a rendered column header, and expiration-scoped strike rows. The order-entry observations describe column labels, a blank Symbol input and an ambiguous One-Click widget. [DXtrade XT's product page](https://dx.trade/dxtrade-xt/dxtrade-xt-web-trader/) documents the chain and analysis tools. It does not establish that a Vanquish order-control interaction is safe. The Chrome documentation describes [isolated worlds](https://developer.chrome.com/docs/extensions/develop/concepts/content-scripts) and [document-targeted script execution](https://developer.chrome.com/docs/extensions/reference/api/scripting). These sources were checked on the review date.

The original Windows profile, website session, current control labels and event behavior remain unverified. One-Click Trading was reported on. A disabled confirmation button on an empty ticket cannot verify the effects of editing a ticket. The injected module never issues a website click, dispatches a synthetic event or edits an input. Scrolling requires a unique verified navigation target, an exact matching chain, and a subsequent read of the same visible DOM node. An expiry and strike must belong to the same expanded group before scrolling a center strike. Hidden, ambiguous, replaced, and busy controls can stop the check. No nearby contract, chronological guess or generated row ordinal is accepted.

## Inspector and recording

1. In the signed-in tab, keep one option chain visible. Check the site in the side panel and request Inspector mode. Select Inspect Element, then hold the pointer still over an allowed control for one second. No website click is needed. The temporary inert outline accepts no pointer or keyboard input.
2. Test the descriptor and review the fields before saving. The descriptor includes a sanitized tag, label, role, stable approved ID or classes when present, filtered data attributes, input type, enabled state, parent context, scope, pane, frame and accessible shadow context. Unknown strings and row keys are omitted. Selector suggestions are display data. The resolver computes candidate controls from the bundled schema and never executes a supplied selector.
3. In Learning mode, start a recording explicitly. Demonstrate non-trading navigation only. Committed changes to a recognized symbol search, option filters and explicit navigation labels produce variable-based steps. Exact ticket-field changes can produce observation-only verification steps. The recorder ignores unrelated controls, synthetic changes, quote clicks, account controls, submission buttons and keyboard contents. Actual typed values are excluded. Pause and resume share the originating observation handle. Stop returns the captured list for local review. A recording is bounded to 50 steps and a 90-second safety expiry. The panel asks to stop after 85 seconds. Page hiding, route changes, cancellation or a visible sign-in wall invalidate the session.
4. Save or roll back profiles and workflows in the panel. A unique navigation-only candidate with unchanged field, label, role, parent, frame, shadow context, control behavior and a surviving selector can be proposed for read-only recovery. The 0.92 score is a deterministic confidence tier, not a calibrated probability. Changed ticket or price controls require inspection. No recovery authorizes a website change.
5. Use Demo Testing to confirm the exact chain and quote with the existing contract reader. A matching index or successful scroll only verifies navigation. Exact bid/ask and ticket checks are separate. Type or select the requested series yourself when a control lacks verified non-submitting behavior.

## Exact strike location

The locator searches the displayed chain for a requested root, ISO expiration, strike and call or put. One matching expanded date group must have the expected three panes with unique, matching row keys. The locator checks the rendered column headings, pane ownership, column geometry, row alignment and any embedded contract identifiers. A generic SPX title requires additional explicit option-root evidence. An identifier belonging only to the opposite side cannot establish that evidence. Without the split-chain wrapper, `NO_CHAIN` leaves the separate read-only exact-symbol reader available. An ambiguous split chain stops the operation.

The locator returns immediately for a fully exposed row. With explicit scroll authorization, a vertically clipped row can be centered once. The locator waits 120 ms and rechecks the relevant nodes, position, row key, signal deadline and document before scrolling. It checks the same nodes and visible price columns again after 120 ms. A changed row, occluding control, partially clipped pane, expired signal, closed session, or unverified postcondition stops the operation. No quote cell receives a pointer event. Values come from the separate quote reader.

## Limits and test evidence

The injected picker has a 20-second lifetime, 900 ms hover dwell and no global keystroke listener. A live highlight clears after 1.7 seconds. Waiting uses a bounded MutationObserver with animation-frame batching, up to 16 checks and a maximum of 2.5 seconds. Inspection supports the top document and open shadow roots within a fixed traversal budget. Cross-origin frames and closed shadow roots have no fallback. Page-side session state is transient. The worker and panel own authorization, active-tab checks, storage, lock state and profile version rollback.

The first missing-module regression failed on the 2.2.1 baseline. The first browser pass exposed two harness issues. CSS hover state was unreliable in headless Chromium and a scripted dropdown-selection helper generated an untrusted event. The picker now rechecks the trusted pointer's geometry and hit target, and the recorder test uses real keyboard selection. Neither fix weakens recording consent.

Run `python -m pytest -q tests/test_qd_inspect.py` with the project's Python requirements, Playwright and an isolated Chromium test executable. Chromium 158.0.8127.0 in this workspace passed the intercepted-page checks for actual trusted pointer and input events, shadow and header scope, dynamic expiry and strike, scroll verification, recovery, ambiguity, hidden credentials, wrong origin, cancellation, event-driven waiting, recording and submission boundaries. These tests use intercepted markup and browser input. They do not prove installation, the Windows side panel, native execution safety or current live website compatibility.

In a separate intercepted page with 50 rows per pane and a visible target, 24 consecutive in-document calls per operation measured the following durations in milliseconds using `performance.now()`.

| Operation | Median | P95 | Maximum |
| --- | ---: | ---: | ---: |
| Check displayed chain title | 0.25 | 0.6 | 1.2 |
| Resolve saved strike descriptor | 0.5 | 0.9 | 1.8 |
| Verify visible contract location | 1.95 | 2.8 | 3.4 |

This small local benchmark excludes signal transport, extension injection, the side panel, scrolling, the price reader and trading-system latency. It cannot explain or measure a change in the earlier 7.3-second observation.
