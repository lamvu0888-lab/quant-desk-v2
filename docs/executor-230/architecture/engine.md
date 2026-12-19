# Workflow core in Executor 2.3.0

The panel loads `executor-extension/flow.js` as a packaged, dependency-free JavaScript file. It is also a CommonJS module for the domain tests. The core cannot open a network connection, inspect the active page, access Chrome storage or issue a gateway command. It receives an explicit adapter from the panel for each run. A saved workflow is data only.

## Signal boundary

`QDFlow.validate(raw, {demo, platform, now, state, seen})` produces either a reason and stable error code or an immutable signal. The in-memory identity of a validated signal is required to start a run. A deserialized copy must be validated again. The optional `seen` set is a lookup only. The worker ledger owns durable replay protection and reserves each new signal before work begins.

| Input | Required checks |
| --- | --- |
| Paper Mirror | The existing schema 1.0 Paper snapshot with MOCK execution, MOCK_LONG permission, one simulation target, positive sequence, coherent premium, side, root, underlying, settlement and exact OCC identifier. When a state frame is supplied the book must show an eligible matching contract and the source must be connected in Observer mode. |
| Local demo | Explicit demo flag, new demo ID, creation and expiry times, exact instrument, direction, quantity and limit. No account, website destination, order routing, multi-leg structure or executable payload. A demo expires in at most five minutes. |
| Vanquish demo | Same demo validator and workflow as local options, restricted to SPY, QQQ, SPX and SPXW. Website reads use the actual display adapter. Local lifecycle operations cannot accept a site signal. |
| Additional demo symbols | Local only. AAPL, AMD, AMZN, GOOG, GOOGL, META, MSFT, NVDA, TSLA, IWM and DIA use the same OCC construction. MES and MNQ use an explicit ISO expiry and a quarter-point limit. Their local identifiers contain the full date and are never sent to a trading platform. |

The option strike must be positive and exactly representable in thousandths. The OCC strike field uses eight digits. An option limit must be expressible in cents. Quantity remains one or two contracts. A market exit from the existing mirror can include its reference ask in the legacy limit field. Only that exact value or an absent limit is accepted. The resulting market exit has no limit.

Paper expiry is the earliest applicable deadline, including five seconds after creation, 2.5 seconds after the reference quote and shorter configured deadlines. Paper signals also reject expired dates and same-day AM-settled SPX series. Explicit demos may compare historical displays and carry a historical flag. Demo prices never replace the paper limit.

## Interpreting a workflow

The panel calls `QDFlow.run(steps, signal, {perform, signal:abortSignal, onStep})`. A complete program is validated before its first operation. Every step names a field from the contract and an action from the fixed action list. Values come from the signal. Saved arguments cannot replace a strike, side, date or price. A clear operation expects an empty string. Each adapter receives only the compiled step, its expected value and a child cancellation signal. Adapters must confirm the result, including a second read for operations that alter state.

| Operation | Verification |
| --- | --- |
| Locate, scroll, wait | The adapter must confirm the requested target or return its exact expected value. An injected adapter owns any bounded DOM observation. |
| Verify, read, compare, state | A returned value must match the signal variable. A quote requires the identical contract code and valid two-sided prices. A supplied observation timestamp must be within 2.5 seconds. Exchange freshness always remains unverified. |
| Navigate, enter, clear, select | The adapter verifies the resulting state. There are no retries for these actions. Website ticket fields and ticket-scoped mutations are rejected at compile time. A recorded action does not grant permission to perform it. |
| Branch | An observed value is compared with the signal field. Each target is a zero-based index strictly ahead of the current step. Loops and executable conditions are unavailable. |
| Stop, manual | End the run with a classified result before any further adapter call. |

Runs have a 30-second overall budget and at most 64 steps. Each step defaults to two seconds and allows at most ten. Only a classified missing observation can be retried, at most twice within the original budget. There is no retry after ambiguity, a price or identity mismatch, navigation, timeout, cancellation, or rejected access. A recovered navigation observation requires confidence of at least 0.9 and a non-ticket symbol, chain or expiration field. A site adapter must independently verify recovery.

Per-step results include wall-clock start and completion, elapsed monotonic milliseconds, attempt count, field, action, and a bounded reason if unsuccessful. Unexpected adapter text is discarded. Readback results expose only expected primitives and allowlisted quote values. A quote outside the signal limit remains an observation and never modifies the signal.

## Local verification

`QDFlow.local(signal)` requires an issued local demo. Run `QDFlow.plan(signal)` with the instance's exact `perform` function. The local adapter checks the simulated search and chain sequence before reading a quote, populates an in-memory ticket, then reads each field back. The local sample book is generated from the chosen limit and the instrument tick. A sell-to-close exercise starts with a matching simulated position. Only a fresh successful verified run allows one explicit `complete()` call to simulate acceptance and a fill. Cancellation invalidates that capability. No site or gateway receives either event.

Run `node --test tests/flow.test.cjs` from the repository root. The suite covers exact contracts, market exits, side and date conflicts, timeout, replay protection, navigation recovery, cancellation, program validation, local ticket readback, and restricted website operations. The initial reproduction failed because the module was absent. New negative tests exposed insufficient recovery, duplicate, ticket-scope and post-cancellation checks before the fixes.

A Linux Node 24.24.0 microbenchmark used a 20-step SPY call plan with 20 warm-ups and 200 measured iterations. Validation through local verified readback averaged 0.159 ms, with median 0.115 ms, P95 0.382 ms and maximum 1.156 ms. This measures local functions only. It excludes browser work, signal transport, site rendering and any actual broker latency. It cannot explain a prior 7.3-second production delay.

An additional in-memory integration run used the existing `execution_lab.feed.project` projection and `tests/test_paper_handoff.py` data. Node validated all 16 generated Observer frames with eligible books, including eight entries and eight market exits across SPY, QQQ, SPX and SPXW calls and puts. No broker, production database or running gateway was involved.
