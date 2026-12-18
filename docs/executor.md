# Quant Desk Executor 1.0 • simulation guide

## Start on your Windows PC

TradingView and Executor are separate unpacked Chrome extensions. Use a current desktop Chrome release, version 116 or later. There is no iPhone Chrome side panel. The existing chart extension keeps its own settings, permissions and version. If it already works, leave it installed.

1. Extract each requested ZIP to its own permanent folder. In Chrome open `chrome://extensions`, enable Developer mode and choose **Load unpacked**. Select the folder directly containing the corresponding manifest. For Executor, pin **Quant Desk Executor**. Its icon opens the side panel. For TradingView, pin **Quant Desk for TradingView**. Continue using the original recording and native host setup. Keep an existing extension in the same path so its ID and native host registration remain stable. A second copy can cause duplicate overlays.
2. Update the existing Quant Desk repository to the verified revision. With a clean working copy on main, run the following in PowerShell. If the working copy has unrelated edits, use a separate clone and leave those edits intact. Use 64-bit Python 3.12.

```powershell
Set-Location 'E:\Webull autotrade\github\quant_options_agent'
git pull --ff-only origin main
py -3.12 -m venv .executor
.\.executor\Scripts\python.exe -m pip install -r requirements.txt
.\.executor\Scripts\python.exe -m execution_lab.gateway
```

3. Keep that console private and open. The temporary pairing key lasts two hours from startup. Enter it in the Executor side panel. Never enter a brokerage, Tradytics, Vanquish or Render secret there. No trading website or TradingView tab is required.
4. Choose **Open terminal** for a full browser tab sharing the extension connection. Alternatively use the standalone terminal at http://127.0.0.1:8770/ and paste the key there. The gateway permits one controller. Disconnect the extension first to switch controllers. Closing a side panel does not stop its worker. Use **Disconnect** or **Emergency stop** before leaving.
5. For the private read-only dashboard, run the following in a second terminal in the same folder with the same database environment. Keep the server on loopback.

```powershell
.\.executor\Scripts\python.exe -m streamlit run tools/execution_dashboard.py --server.address 127.0.0.1
```

The hosted Quant Desk dashboard has **Workspace → Execution Lab**. Execution costs comes from the closed paper journal. Private timeline, diagnostics and accounts require the operator secret QD_LAB_OPERATOR plus a gateway writing to that database. A local SQLite sandbox does not automatically sync to Render. The public dashboard cannot change a mode or send an order.

## First round trip

- Start in Observer. It displays incoming signals only. OFF blocks new tickets and paper projections. Changing modes cancels outstanding entries and disarms old tickets. Existing protective exits remain managed.
- Choose Mock Manual. In Execution pick SPY, SPX or QQQ, expiration, strike and right. Verify the OCC identifier. Defaults use the simulated book. Enter a quantity of one, select accounts and choose **Prepare mock entry**. In Signals, choose **Execute mock order** before expiry. An expired ticket requires a fresh signal.
- Mock Automatic submits eligible signals after an authenticated receipt. Preparing a ticket in this mode can immediately fill it. WAIT and other informational signals never create orders. No real execution mode is implemented.
- Use Orders for order state, cancellation and lowering an entry limit. MARKET entries are capped. STOP waits for its trigger before attempting a simulated fill, and STOP_LIMIT also requires its limit. The order may remain working. Thin uses one displayed contract per side. Wide, Surge, Collapse, Chop and Outage exercise price protection. Prices and Greeks are synthetic. The demo starts at 10 a.m. ET on the latest session and runs on a simulated clock. For a range of contracts, try multiple synthetic expirations. No exchange listing is implied.
- In Positions, choose a quantity and the exit order type. Close qty reduces the position. Exit all requests a protected market exit. Confirm in Signals in manual mode. Check History for actual fills. Working and partial quantities matter. Protective exits prioritize reducing exposure and can fill past the stop.
- Accounts supports ten independent simulated accounts. Select the active account in the toolbar. Each ticket can target a subset. **Apply mirror targets** controls future paper entries. A paper exit retains the original entry's targets. Reset archives a flat account snapshot. Never reset an unresolved position.
- Risk allows a global stop, a single-account stop, a pause by exact strategy name and reconciliation. Stop cancels pending entries and requests liquidation. No fresh bid means no imaginary fill. Inspect EXIT BLOCKED and UNKNOWN events. Restore the simulated book, reconcile, verify each affected account is flat, then resume it in Observer. Re-select a mock mode deliberately. If the gateway itself is down, it cannot manage positions until restart. On restart the persisted local ledger is reconciled and open positions are scheduled for protective closure. A new pairing key is required.

## Limits, controls and evidence

Paper and mock use structural invalidation or a 30% decline from the actual entry premium, whichever comes first. Gaps can cause larger losses. Keep the score floor of 60, up to two contracts, the exact paper quantity on mirrored entries and all quote, liquidity and price checks. Default daily loss and aggregate debit caps are disabled. There is no daily count cap. The gateway migrates the old factory pair once. Explicit tighter overrides, simulated buying power, and profile drawdown remain in force. A new mirror uses a $50,000 simulated Paper account. Existing accounts retain their history and profile. To compare without prop rules, add a Paper account and apply it as the mirror target. Restart the gateway on the new backend revision to pick up the change. The extensions need no update.

### Paper quote recorder

The elected worker samples valid two-sided quotes during regular exchange sessions for authorized SPX, SPY and QQQ. It watches the nearest available call and put for each of the first two listed expirations, plus ranked pending and held contracts. It checks exact root, expiration, strike and right. It targets one Schwab batch every two seconds, with Webull fallback and separate paced Webull prefetch while an entry is pending. Provider delays, unavailable series, throttling and overflow rotation can leave gaps. Consecutive duplicate books are suppressed. No ticks are interpolated. Check **Execution Lab → Execution costs → Option bid and ask recorder** for receipt times and errors. After close, compare entry_path and entry_latency_ms on paper rows. Time starts at journal origin.

PostgreSQL stores compressed batches in qd_paper_tape_v1. Use paper_tape.archive(journal, "YYYY-MM-DD", [exact_occ]) for UTC timestamps, bid, ask and sizes. Replay still needs independent underlying events for structural exits. Use measured intervals for each test. The nominal sampling rate cannot support subsecond historical claims. No automatic deletion. Monitor database space. Set QD_PAPER_TAPE=off and restart the worker to restore the original quote path without dropping the archive. To roll back all changes redeploy the previous revision and use the earlier gateway with its original mock snapshot. Keep all paper and mock records.

Settings accepts JSON. Use Global for the default policy. For a specific account or exact strategy name enter only the overrides, for example `{"ttl":3000,"contracts":1}`. Values are milliseconds for ttl, age, wait and delay, dollars per share for spread, slip and extra, percentages for pct and adverse, contracts per displayed side for liquidity, dollars per contract per side for fee and a ratio for rr. A longer TTL cannot extend the validity encoded by the source signal. Limits are research settings. Delay adds simulated acknowledgment time. Extra adds adverse fill cost. Select Account to restrict instruments and order types with comma-separated uppercase values. The only supported roots are SPX, SPXW, SPY and QQQ. A synthetic limit or target is never trading advice.

Prop Firm Lab uses research presets based on the provider's [comparison](https://www.vanquishtrader.com/which-vanquish-plan), [Basic performance](https://support.vanquishtrader.com/en/articles/11840284), [Advanced performance](https://support.vanquishtrader.com/en/articles/12815389), [Express evaluation](https://support.vanquishtrader.com/en/articles/17655270), [Elite evaluation](https://support.vanquishtrader.com/en/articles/17655328) and [buffer](https://support.vanquishtrader.com/en/articles/17655355) references checked December 17, 2026. Recheck terms before relying on any model. $25K is hypothetical. The $10K monthly amounts are metadata. Other subscription and reset fees are optional research inputs. No billing or payouts occur. Performance flags screen for first payout eligibility only. Payout frequency, withdrawal history, provider-specific buying power and all plan exceptions require separate verification. Only long, single-leg transactions are supported, even on Advanced.

## Optional paper mirror

The simulator is isolated by default. It never reads the production connection implicitly. QD_EXEC_DSN selects an operator-provisioned PostgreSQL login with TLS and access to a dedicated mock schema. Grant the gateway only SELECT on qd_paper_trade plus the ability to create and write its own two tables. Do not embed a DSN in a ZIP or extension. Leave QD_EXEC_DSN unset for local SQLite at `~/.quant-desk/mock.sqlite3`. The database must be backed up separately from temporary recordings.

With QD_PAPER_MIRROR=1 and QD_EXEC_DSN configured on the server side, restart the gateway. It checks the current session's open and closed paper records about once a second and projects existing decisions with exact OCC IDs and timestamps. The projection begins when the journal records an entry. This adds delay beyond the strategy origin. Old signals expire. A journal snapshot does not replace a continuous market feed. Stale exit quotes can leave simulated positions unresolved until a fresh valid exit book arrives. Paper mirror has no synthetic ticket fallback. Use Observer until feed quality is verified. The sandbox and mirror are separate ledgers. Production entry, exit and contract decisions remain authoritative.

The local encrypted WebSocket is fixed to 127.0.0.1 port 8769. Session-key AES-GCM authenticates direction and message sequence with a per-connection challenge. The first authenticated controller owns the session. Session keys stay in Chrome session storage or standalone page memory. After an authentication error, check the private gateway console, close any other controller and pair again. Browser restarts require pairing. A 3.5-second heartbeat timeout blocks entries. Each key expires after two hours. To rotate it, flatten first, stop the gateway and relaunch. No private API access, external terminal scripts or browser account tokens are used.

QD_MOCK_DISCORD is an optional server-only webhook for clearly labeled, batched simulator events. It is off by default. Delivery is best effort with no blind replay. Inspect the incident ledger for detail. No webhook is bundled.

## Replay, tests and research

Use a private virtual environment and a disposable database for testing. Never set test DSNs to a production database.

```powershell
python -m pytest -q tests/test_executor.py
python -m pip install playwright
python -m playwright install chromium
python tools/mock_browser.py
python tools/mock_browser.py --extensions
python tools/execution_evidence.py > synthetic.json
python -m execution_lab.research experiment.json > scenarios.jsonl
```

Use the [Backtest Lab](backtest-lab.md) intent, candidates and events format, plus resolution_ms. Provide actual sized quotes with offset-aware source and receipt timestamps. Set maximum_entry_price in intent. Unknown or insufficient resolution is explicitly unsupported. Each variable-delay trial uses a reproducible random draw. The operator can pass a private JSON array of paper records to tools/execution_evidence.py as the first argument. The benchmark omits external access. Review scenarios separately by contract, direction and strategy. The synthetic full-session scenario uses scripted test orders and cannot validate a trading edge.

After-close reporting reads the existing journal and writes a separate execution_v1 result in qd_lab_v1. Compare the actual paper cohort to equal-quantity extra costs, including the effect of removing the best trade. The mock timeline is independent. Correlated observations, missing exit prices, one-minute candles and sparse quote books cannot support millisecond profitability or payout forecasts. The five-day block resampler requires at least 60 sessions and 100 trades. Its realized-only model cannot measure intratrade drawdowns. No automatic strategy promotion occurs.

## Maintenance and rollback

Update each unpacked extension in its own directory, then use Reload in Chrome. Preserve the chart extension's original ID. Review pairing and Observer mode again. QD_EXECUTOR=0 disables gateway startup and the hosted execution report when configured on the respective processes. Disconnect and stop the local process too. To remove the code, revert the merge of PR 90 and redeploy the prior revision. Keep qd_mock_v1, qd_mock_events_v1 and qd_lab_v1. Never drop paper tables. Confirm a recent paper worker heartbeat and both dashboards. For QNAP use a consistent SQLite backup or PostgreSQL export to a mounted, protected research folder. No new automatic NAS job or cleanup policy is enabled.

A future authorized adapter needs written platform permission, official sandbox access, an independently reviewed authentication boundary, entitlement and order-type tests, an authoritative reconciliation feed, an explicit deployment decision and user approval. Keep the normalized intent and strategy engine unchanged. Implement any multi-leg support with atomic fills and net risk verification before considering it eligible. There is no external execution switch in this release.


## Executor 1.1 — Actual DXtrade XT read-only preview

In the Chrome extension (not the local mock terminal), click **Open actual DXtrade XT** to open the official Vanquish web trader at https://trade.vanquishtrader.com/. Sign in manually on that website, never in the extension. Open the option chain. Copy the exact OCC identifier from a Quant Desk signal via **Compare on DXtrade XT**, or type it into the observer field. Click **Scan displayed quote**, and grant the optional permission for this exact website only if you agree. Keep exactly one Vanquish tab in that Chrome window.

This first preview reads only an unambiguous visible table/grid with separate Symbol/Contract, Bid and Ask columns and an entire matching OCC identifier. It never guesses a contract from a strike, maps SPX to SPXW, reads account fields or credentials, fills a ticket, clicks an order button, invokes a broker API or sends quote observations to the gateway. Unsupported layouts, missing/duplicate rows and invalid quotes are rejected. Captured time is browser observation time, not exchange time, and the display is never eligible for execution. The existing paper risk controls, mock execution, TradingView extension and local gateway stay unchanged. External routing is locked and not implemented.

The real login page was reached on December 17, 2026. The authenticated terminal DOM, entitlements and order ticket have not yet been verified; the structural reader may not support the actual chain layout. The automated checks use generic HTML fixtures, not live market data or a broker test. A signed-in authorized test session is required before claiming compatibility. Do not use the preview as a trading feed. Follow the platform's access and automation rules. Reload the unpacked extension to update; remove the optional site permission or revert to 1.0 to disable inspection.

## Executor 1.2 — Devexperts demo observer

Choose **Devexperts DXtrade XT demo** from **DXtrade website**, then choose **Open selected DXtrade site**. Sign in yourself at `https://demo-xt.dx.trade/`, never in the side panel. The selection uses the official Devexperts demo origin only. If the issued link goes elsewhere, stop and verify the provider; do not enter credentials on an unverified site.
Keep exactly one tab for the selected host in that Chrome window. With an option chain visible, use an exact OCC code and **Scan displayed quote**. Chrome requests access only to the selected host. The demo account may not offer the requested options series, and unsupported chain layouts return no result. A quote that is displayed has no verified exchange time and is not executable. Vanquish remains a separate selectable target. No live or external order path is added.
