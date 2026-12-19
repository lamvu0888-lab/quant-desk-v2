# Executor 2.3.0 security review

Reviewed on December 19, 2026 by a separate reviewer for the extension. The review covered the packaged extension sources only. I did not review my own Python research importer, the production backend or a broker session.

**Suitable for isolated testing.** Production compatibility and automatic deployment remain unverified. No path from an extension workflow to native order entry or external submission was found. One-Click Trading was reported on. Keep it unchanged and keep native writes disabled. A quote, a displayed account label or a disabled confirmation button cannot authorize a trade.

The reference 2.2.1 ZIP has SHA-256 `12fa42e5069ac1c3fca793e8fd5c5df183c1ef0e43aeb4e1d5b135e7b26e590a`. The 2.3.0 review snapshot has runtime digest `768f6be25b9352550af87003ab2814c596d5d8bc9445245a965acbff829f4fec`. For this digest apply SHA-256 to the concatenation of each sorted top-level JS, JSON, CSS and HTML filename in UTF-8, a zero byte and the binary SHA-256 of that file. This excludes installation notes, tests and ZIP metadata. Check the release checksum separately and recheck any runtime changes.

## Findings and remediation

| Priority | Trigger and impact | Review of the revised source |
| --- | --- | --- |
| High | Changing the URL fragment from a demo link could make the worker reject subsequent reservations and Emergency Stop. | `studio.js` 132–138 now keeps navigation internal to the page. `worker.js` 11–14 still checks the extension ID, exact URL and top frame. Sender rejection passed in the VM. Test actual Chrome URL behavior before deployment. |
| Medium | A mode change during a pending tab lookup could start an obsolete recorder. Revoking access could leave an old selection. | `studio.js` 139–149 and 259–280 invalidate sessions before cleanup and check context before and after injection. `dxtrade.js` 2300–2315 resets on permission or tab changes. The inspector times out independently if cancellation cannot reach the document. Native Chrome permission prompts and revocation are untested. |
| Medium | A quote check or expired signal could trigger a stale saved scroll. | `studio.js` 559–568, 654–666 and 798–808 require explicit scroll consent, separate quote-only checks and recheck current signal and target. `inspect.js` 334 and the two scroll sites check the deadline. Wrong series, imminent expiry, cancellation, obstructed and replaced rows were exercised in an intercepted browser. |
| Medium | A later failed step could erase evidence of the first quote. Verification time could be omitted when a simulated ticket succeeded. | `studio.js` 671–708 queues the first quote outcome immediately and records verification after the local workflow completes. The worker retains the first outcome across later status changes. A workflow interrupted before persistence can still leave incomplete evidence. |
| Low | An emergency lock previously made disconnect inaccessible. Private browsing could share normal diagnostics. | `studio.js` 107–108 keeps Disconnect available. `worker.js` 81–90 allows it while locked. The manifest now disallows incognito. |

## Granted capabilities and data

The 2.2.1 and 2.3.0 manifests have the same four permissions, three optional HTTPS hosts, minimum Chrome 116 and extension-page CSP. No persistent site permission is required at installation. No external messaging endpoint, web-accessible resource, externally supplied script, runtime evaluation or remote script dependency was found in the reviewed sources.

| Permission or boundary | Purpose and restriction |
| --- | --- |
| `sidePanel` | Open the packaged interface from the toolbar. Existing minimum version retained. Actual Chrome 116 was not run. |
| `storage` | Restrict local data to trusted contexts. The existing local simulator pairing stays in session storage with a two-hour reconnect deadline. Disconnect removes connection material. No broker credentials are required. |
| `alarms` | One-minute recovery check for the existing loopback gateway. A new socket starts with a historical baseline. Recovery cannot replay those signals. |
| `scripting` | Inject packaged functions into approved tabs. Inspector requests pin a document and require the top frame. Saved selector strings are descriptive. The resolver constructs its own queries. |
| `trade.vanquishtrader.com` | User-initiated permission for quote reads, ticket comparison, explicit inspection, passive recording and opted-in scrolling. No quote clicks, keystroke capture or ticket edits. Blocked access leaves local simulation available. |
| `demo-xt.dx.trade` | Optional legacy DXtrade quote check on the selected origin. No inspector or order writer for that origin. |
| `trader.tradovate.com` | Unchanged optional diagnostic. It scans visible page text locally to identify connection labels and contract symbols. Its response contains categorized results. No credential or account verification. |
| Gateway and messaging | Extension page CSP permits packaged scripts and the existing local WebSocket on port 8769. Worker checks panel identity, protocol, command and payload shape. The command surface is local mock only. Enqueued sends recheck the lock generation. A mock stop can affect simulated positions. A disconnected gateway cannot receive a stop. |

New UI data goes through text rendering. Legacy HTML templates depend on escaping text and gateway validation of numeric cells, account keys and enumerations. Keep the validator paired with these templates. The recorder uses trusted committed interactions on an allowlist, with up to 50 steps and a 90-second page limit. It omits entered values and sensitive controls. Highlighting adds a temporary inert outline. Opted-in scrolling can move a view. Neither operation proves order-control behavior.

Profiles and workflows retain up to four revisions locally. Use generic workflow names. Forget saved data removes definitions and workflow revisions. Clear history removes timing rows but retains the rolling 2,048 signal fingerprints for duplicate protection. Up to 200 timing rows contain categories, times, counters and local digests. Diagnostic exports omit digests, account text, signal IDs, prices, contracts and URLs. Separate opt-in quote exports can contain contract IDs and prices. Clipboard and downloaded files can persist outside the extension. Displayed account continuity is a temporary salted comparison. Nothing in these checks verifies ownership.

## Evidence and remaining checks

The static MV3 checker reported zero errors and zero warnings. The independent Node run passed 57 checks in `tests/flow.test.cjs`, `tests/ledger.test.cjs` and `tests/dxtrade_observer.test.cjs`. Intercepted Chromium passed 122 checks across `test_qd_inspect.py`, `test_vanquish_classes.py`, `test_vanquish_detached.py` and `test_vanquish_split.py`, plus six controller cases in `test_executor_studio.py`. These are fixture and simulated-API results. See [browser evidence](browser.md) for the blocked real extension installation and restart checks.

Before deployment, repeat the exact unpacked ZIP on a supported Chrome runner, verify user-granted, denied and revoked hosts, exercise the emergency lock across two panels and restart, and compare the first fresh Observer event with a read-only signed-in display. No production browser, client account, external network integration or order was exercised. No Store publication or policy certification is covered.

Review references include Chrome's [side panel](https://developer.chrome.com/docs/extensions/reference/api/sidePanel), [scripting](https://developer.chrome.com/docs/extensions/reference/api/scripting), [storage](https://developer.chrome.com/docs/extensions/reference/api/storage), [security guidance](https://developer.chrome.com/docs/extensions/develop/security-privacy/stay-secure) and [Store policies](https://developer.chrome.com/docs/webstore/program-policies/policies).
