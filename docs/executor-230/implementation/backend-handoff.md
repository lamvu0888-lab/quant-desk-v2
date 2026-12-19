# Executor 2.3.0 worker handoff

## Boundary and recovery

The worker extends the 2.2.1 loopback gateway client. It registers listeners synchronously before loading state. The existing encrypted connection stays on the local machine. There are no new hosts, privileges, remote scripts, service subscriptions or telemetry destinations. The standalone client still accepts the original four arguments. The worker passes a fifth argument that checks frame shape, captures receipts and drops queued writes on lock.

Only a top-level extension panel at the exact packaged index page or its Paper Mirror anchor can use the runtime channel and mock port. A web page or content script does not qualify. The mock command list rejects unknown operations, extra routing fields, client-supplied receipts and malformed settings. The local gateway remains authoritative. Manual mock execution requires a current, unhandled, actionable mock signal and matching gateway mode. Paper Mirror cannot issue a mock ticket or change the mock quote scenario through the worker. Neither channel has a broker route or native website writer.

The existing connection material stays in trusted session storage with a two-hour reconnect window. Worker suspension can reuse it while valid. A full browser restart, extension reload or upgrade can clear it. Disconnect clears just the connection keys. The existing recovery alarm checks disconnected sessions. A gateway policy refusal clears the session instead of retrying indefinitely with the same invalid pairing. A socket's first state and any sequence rollback establish a baseline. History cannot start a workflow or trigger an automatic mock receipt. The worker processes only subsequently observed events for that connection.

Emergency lock cuts off new workflow reservations and further mock actions immediately in the worker. Queued writes recheck the lock before sending. The worker attempts the existing local mock stop if paired. A connected mock gateway may flatten its own simulated positions as part of that stop. Heartbeats and disconnect remain available. A disconnected gateway cannot receive a stop. The lock persists in local extension storage, and unlocking does not resume a halted simulation, switch gateway mode or replay a signal. If storage fails, the worker denies new operations. If persisting a lock fails, close all panels and disconnect the simulator before recovery. Verify the lock again after restart.

## Journal

The panel sends version 1 messages on `qd-ledger`. Responses include `ok`, `locked` and sanitized `rows`. Invalid requests can return an error alone with `ok=false`. Operations and scope follow.

| Operation | Effect |
| --- | --- |
| `read` | Return the newest evidence first. |
| `reserve` | Pass a raw signal ID and optional stage fields. The first eligible request returns `fresh=true` and a SHA-256 digest in `key`. Two panels racing for a single ID cannot both succeed. A reservation grants no trading permission. |
| `record` | Append missing evidence to a previously reserved ID. Keep the first timestamps, reason and outcome. Later status goes to `last`. |
| `lock`, `unlock` | Set or explicitly release the persistent extension emergency lock. |
| `clear` | Erase the journal details while retaining bounded replay protection and the lock. |

Trusted local storage uses `qd-journal-v1` for at most 200 detail rows and the last 2,048 distinct event digests. `qd-lock-v1` stores a boolean. A rolling limit bounds restart protection. Clearing extension storage or removing the extension erases that protection. A digest links repeated events locally and is not a promise of anonymity. The journal excludes original IDs, account information, contract values, quotes, URLs, page text and secrets. Its only supplementary fields are fixed categories, flags, duplicate counts and integer Unix milliseconds. Optional fields remain absent when unknown. Unchanged gateway refreshes do not write the journal. Diagnostic data never leaves the extension automatically.

The current socket alone can reserve an unclaimed paper event. Reconnect, a sequence reset, worker restart or emergency lock invalidates pending claims. A failed or interrupted attempt can leave an arrival-only or unfinished row, which must remain distinct from a failed match. Storage writes are serialized and complete before the worker acknowledges new paper events. Browser termination during an uncommitted operation can still lose that observation.

## Reading latency evidence

| Stage | Clock source |
| --- | --- |
| `origin` | Paper event origin if supplied. |
| `created` | Mirrored event creation time or synthetic creation time. |
| `sent` | Gateway event stamp before persistence and socket send. |
| `arrival` | Local WebSocket message callback before decryption and validation, retained only after acceptance. A demo starts locally and never measures gateway transit. |
| `start`, `search`, `match`, `quote` | Panel and adapter observations. A single exact scan can finish search and match together. Quote observation is a local display timestamp. |
| `prepared`, `verified`, `confirmed` | Optional observations only. This build has no verified Vanquish preparation or manual confirmation timestamp. |

The local gateway's RECEIPT event stores the callback time in `received`. Its `returned` field records when the gateway processes the acknowledgement. Subtracting `sent` from `arrival` includes database commit, scheduling, serialization and transport. It cannot isolate socket time. The journal follower normally waits about one second between feed passes. The gateway updates its source-health flag before draining its input queue. On first refresh after a gap the flag can lag the new signal by one frame. The panel must check current source health before proceeding.

An arrival, a receipt, an exact contract match and a paper fill each measure a different milestone. The earlier 7.3-second entry delay cannot be attributed from these fixtures. Collect new same-definition samples using a connected Observer session, an open eligible panel and the exact displayed chain. Keep demo, replayed history and incomplete intervals outside that comparison. Separate entry and exit samples and check for clock skew.

## Verification

Run `node --test tests/ledger.test.cjs` from the repository root. Eight tests passed against local fixtures, including parallel panels, immutable first match and mismatch, lock and restart, forged sender and command rejection, stale socket handling, bounded retention and storage failure. The service-worker harness runs in a JavaScript VM with simulated Chrome APIs.

A separate local smoke check connected the actual worker code and encrypted loopback client to the Python gateway on an isolated port with a temporary SQLite journal and synthetic data. One mock open followed by emergency stop ended halted and flat. One synthetic paper event had the same local arrival and gateway receipt time. Its gateway stamp to arrival was 2 ms, and stamp to returned acknowledgement was 12 ms in one run. The 50 ms origin-to-created interval was supplied by the fixture. These timings do not measure an installed Windows extension, Vanquish or a naturally occurring signal.

For an upgrade, retain the previous unpacked folder and use the same extension identity. Reconnect the local mirror if Chrome has cleared the session. On rollback, disconnect first and restore the prior folder. The earlier client has no journal lock and cannot enforce this version's emergency state. Recheck Observer mode and external routing restrictions before reconnecting.

References include the Chrome guides for [extension storage](https://developer.chrome.com/docs/extensions/reference/api/storage), [messaging](https://developer.chrome.com/docs/extensions/develop/concepts/messaging) and [service worker lifecycle](https://developer.chrome.com/docs/extensions/develop/concepts/service-workers/lifecycle). The relevant gateway sources are `execution_lab/gateway.py` and `execution_lab/feed.py`.
