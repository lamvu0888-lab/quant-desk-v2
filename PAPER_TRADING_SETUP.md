# Quant Desk Paper Trading

## Verify the standalone paper worker

Open **Paper worker status** in the single Trade Plan view or the standalone Paper Trading dashboard with demo data off. In the paper dashboard, select SPX, SPY or QQQ. **Refresh worker evidence** rereads the shared journal. The dashboard can export the selected ticker’s sanitized evidence. The same report for all three tickers is available with `python paper_worker_report.py` in the existing paper worker environment. The report uses a read-only transaction on `MONITOR_JOURNAL_DSN`.

1. Check a successful authenticated watchlist refresh, effective revision and monitor/paper grants. Compare the file revision with the Git blob for `monitor_data/discord_watchlist.json` on the configured branch. A recent worker heartbeat alone cannot verify a scan. Expired permissions block new entries while protective exits continue.
2. Check the timestamp of the last completed worker evaluation for each ticker. For a setup or rejection, inspect the selected cash provider, event and receipt times, setup close, Tradytics interval closes and pressure provenance. A current status can report that the ticker has not been scanned. For SPX, check the worker’s Schwab reader and its shared authorized token store. Streamlit secrets and Render worker variables are configured independently. Check the Schwab app keys and the existing `SCHWAB_TOKEN_DSN` or persistent `SCHWAB_TOKEN_PATH` privately if the reader or authorization is unavailable. Token rotation runs separately.
3. Follow a reserved candidate to the matching paper ledger row and executable contract. Record a wait or rejection if a mandatory check fails. On Dec. 4 the screenshot’s 20/100 score, missing confirmations and 0.83R room would still preclude an Original entry even with an entitled futures footprint. A valid zero-fill session is possible.
4. Read the current-session A/B/C publication and its timestamp independently. Check the comparison status separately. Plan generation retains its per-ticker AI permission and budget. `QD_PAPER_ABC_COMPARISON_ENTRIES` defaults to false for new deployments.

## Paper account limits

Each intraday paper account allows up to $10,000 of open option debit including entry fees and two open contracts across all tickers. Original, Early and KLI share one account. Each profile setup, Chart Match Breakout and the A/B/C comparison has an independent account. Standalone ATM setups still use one contract per signal and structural exits. The worker checks remaining buying power and daily risk when ranking a contract and again before a simulated fill.

A $5,000 daily loss halt applies to each account. The worker counts realized ET-session P/L and fresh bid marks on open contracts, reserves modeled risk and blocks new entries if marks are unavailable. An intraday halt blocks new entries, queues exits at verified executable bids and persists across restarts for that session. Actual simulated losses can exceed the threshold.

[Swing and LEAPS](SWING_LEAPS.md) share $20,000 of open debit per independent multi-day account. Their $5,000 daily loss halt pauses new entries for the ET session while normal position exits continue.

The [four volume profile and market structure setups](docs/PROFILE_STRUCTURE.md) use independent options paper books. Each book can hold one position per ticker at the same time as the primary account. Their results appear separately in the paper dashboard. To pause only these new entries, set `QD_PROFILE_PAPER_ENTRIES=false` on the standalone worker and restart it. Keep the worker running for protective exits. Read the profile rollback instructions before reverting to an older build.

### Reading option and opening evidence

During regular trading, the worker targets a scan starting 12 seconds after each minute boundary. Feed and ledger work can delay a pass. A late pass does not shift the target time for the rest of the session. The three symbols run in sequence, with no overlapping scanner jobs or catch-up bursts.

Standalone ranking refreshes the first two listed expirations and the selected expiration. It can evaluate other cached dates when the original quote clocks qualify. A modeled rejection on a near-money contract takes priority over stale quotes from other dates. In the session evidence, the best recorded rejected R/R uses after-cost reward and stressed loss. The original historical decisions are unchanged.

Open **Session decisions and volume-profile research** for a ticker and date. Match the immutable `paper_scan_event` to its `paper_rank_attempt` by both IDs and the decision timestamp. GET READY can have a developing contract and still lack a reservation. The ranking table separates ATM and adjacent OTM rejection counts from all venue evaluations. Counts precede deduplication. Missing historical strike groups stay blank. Book detail is bounded, with omitted counts, and cannot establish complete market coverage.

For new standalone reservations, `paper_entry_event` records up to four milestones in the ledger transaction. The worker records the reservation, first post-reservation quote reaching the execution check, first quote passing that check, and opening or rejection. An execution check can pass before a final clock or permission rejection. Filtered or missing books cannot establish a historical fill. The exact ledger row remains authoritative.

From 09:30 until 10:00 ET, Original and Early diagnostics show which gates remain after setting aside a flow wait. KLI records price confirmation, observed opposition, geometry and the unchanged score separately. These observations cannot authorize a trade. Use `python -m pytest -q tests/test_paper_decision_evidence.py tests/test_paper_rank_provenance.py tests/test_standalone_fill_replay.py` to verify against local fixtures.

### Rollback

If new scan or execution evidence is inconsistent, roll the existing paper service and the two dashboard builds back to their last verified revision. For a squash merge, revert the repair commit on main. For a two-parent merge, revert its mainline change using `git revert -m 1 <merge-sha>`. Retain the PostgreSQL database, permission rows, open positions, historical fills and existing service settings. The new latest-status rows use the existing observation table. Older releases ignore them. Check protective management of any open paper position and the worker heartbeat after rollback. Leave Discord suspended.

## Configure the A/B/C comparison

### Standalone paper worker

The standalone setup uses the existing paper worker, shared PostgreSQL journal and AI planning settings. Keep the separate monitor suspended and set both `QD_PAPER_ABC_SCHEDULER=true` and `QD_PAPER_ABC_COMPARISON_ENTRIES=true` on the paper worker. Only SPY, SPX and QQQ with fresh Monitor, Paper and AI grants qualify. Evaluations consume published plans locally, without a new model call per scan or Discord delivery. Set only the comparison flag to false and restart the worker to pause new comparison positions while continuing plan publication and protective exits.

Check the current `paper:watchlist:health` record after startup, even after hours. It reports the running scheduler (`abc_scheduler`), effective entry switch (`abc_comparison_entries`) and authorized symbols (`abc_comparison_symbols`). During market hours, `paper_scan_event.abc_comparison_status` distinguishes a disabled or unauthorized comparison, insufficient data, a wait, an evaluation error, the end of the planning window and a queued candidate. The `gemini_scan` record explains each evaluated decision. Only the paper ledger confirms fills.

After the setup and model checks, the comparison ranks available broker contracts against its own risk capacity. A stale display quote cannot supply the fill. The worker requires a valid ranked contract and fresh, sized, post-reservation quotes and verifies that the scenario is still current. Completed candles that invalidate the setup trigger an exit request. An executable bid is still required to close.

Trend entries require two completed five-minute price bars in the setup direction, even if the plan calls for one premium interval. Range reversals retain their separate follow-through and EMA turn requirements. Trade Plan shows the worker's current paper-entry permission alongside the A/B/C plan. Paper Trading shows the A/B/C reservation, first executable book check, fill or skip, and realized results separately from Original.

### Separate monitor deployment

1. Set the same `MONITOR_JOURNAL_DSN` on the monitor, paper worker and both dashboards. Use the same code revision on both workers. A dedicated read-only dashboard database role needs SELECT access to `qd_gemini_job`, the existing paper and observation tables, and `qdv3_usage` to show research spend.
2. Set `QD_AI_PLANS=true` and `QD_AI_PROVIDER=openai` on the monitor and paper worker. Put `OPENAI_API_KEY` in the **paper worker's** private environment. The existing commands are `python discord_monitor.py --interval 30` and `python paper_dashboard.py --worker`. The monitor records conditions, and the paper worker submits paper plan and review requests. The display dashboards read journal entries.
3. For the optional end-of-day research call, enable `QD_V3_RECORD=true`, `QD_V3_OPENAI=true` and `QD_V3_EXTERNAL_AGGREGATES=true` on the monitor. Set `OPENAI_API_KEY` there too. The shared dollar limits, data sent and model choices are documented in [AI intelligence](AI_INTELLIGENCE.md).
4. Open **Quant Desk → Trade Plan → A/B/C paper plan** and select a monitored ticker. Versions show publication time, model and observed coverage. If historical SPX extended sessions use SPY, their prices are labeled proxy context. Open the Paper Trading comparison in journal mode to see separate baseline and A/B/C fills, skips and after-cost results.

### How papers are evaluated

A published A/B/C scenario supplies a conditional setup, direction, trigger, target, invalidation and required flow. The monitor evaluates the actual tape locally. Each paper candidate still needs the score minimum, matching valid setup, fresh price and options data, flow confirmation, room to the target, price-path model approval and applicable contract and execution checks. Range reversals retain their rejection and follow-through checks. Existing paper risk limits apply. A pending plan or a day without a matching setup can yield zero comparison trades.

A fully closed recorded paper position can generate a review of its market context, fills, costs, outcome and one proposed experiment. A partial exit waits for the final fill. Future plans consult earlier same-symbol reviews and aggregated results available at the decision time. The original strategy and its monitor continue to run independently. Historical journal table and track identifiers containing `gemini` are retained for prior results.

## Open the dashboard on Windows

1. Extract the entire ZIP to a new folder. Install Python 3.12 if Python is missing.
2. Double-click **START_PAPER_DASHBOARD.cmd**. The launcher installs the existing Quant Desk dependencies when needed and starts the dashboard on [localhost:8502](http://localhost:8502).
3. Leave **Show demo data** on to explore the positions, fills, P/L chart, and session review. The demo uses fixed example quotes.

You can also start it with `python -m streamlit run paper_dashboard.py --server.port 8502 --server.address 127.0.0.1`.

## Follow the real alert journal in simulation

The paper worker can generate confirmed Original and Early candidates without Discord when the same shared watchlist grants each ticker monitor and paper permissions. It also accepts previously supported delivered candidates. Start the paper worker before the session you want to record. It follows candidates created after first activation; old or unfillable candidates are skipped with a reason.

1. Give the paper worker the same `MONITOR_JOURNAL_DSN` that the Discord monitoring worker uses. For processes running on the same computer, they can instead use an identical absolute `MONITOR_JOURNAL_PATH` to a local SQLite journal. If both run in this extracted folder with the defaults, they share its local journal.
2. Set `WEBULL_ENDPOINT=api.webull.com` and configure your Webull OpenAPI market data credentials and `TRADYTICS_API_KEY` in the worker environment or a private `.env`. Use a production Webull market data entitlement that reports zero delay. Tradytics supplies the next listed expiry calendar. Webull verifies the exact contract and provides the fill quotes.
3. Start the paper worker with `python paper_dashboard.py --worker`. Keep Discord suspended if alerts are not wanted. For standalone Original/Early scanning and watchlist refresh, use shared PostgreSQL and configure the same `MONITOR_GITHUB_REPO`, `MONITOR_GITHUB_TOKEN`, and `MONITOR_GITHUB_BRANCH` as the main dashboard (an explicit repository and its authenticated read-only Contents credential are sufficient). An explicit saved watchlist is required. A legacy list without per-symbol flags can retain existing journal permissions or remove names, not grant new permissions; set explicit Monitor and Paper switches to enable a new ticker.
4. Open the dashboard and turn off **Show demo data**. The dashboard process needs the same journal setting. Set `PAPER_HIDE_DEMO=1` on the dashboard to open directly in journal mode.

For separate cloud services, use shared PostgreSQL. In a separate Render worker use the existing Python build requirements and start command `python paper_dashboard.py --worker`. For a separate Streamlit app use `paper_dashboard.py` as the entry point and set `MONITOR_JOURNAL_DSN` in its private secrets. You can use a separate PostgreSQL login for that app with SELECT access to `qd_paper_trade` and `qd_paper_meta`. Run one paper worker per journal.

During a rolling deployment the replacement may log `Paper worker on standby` while the incumbent owns the PostgreSQL session lock. The replacement retries at intervals of 0.5 to 5 seconds. On SIGTERM the incumbent stops scheduling work, drains its in-flight tasks, and closes its lock connection. Only then can the replacement initialize the journal, paper ledger, feeds and AI queue. A one-shot run with `--worker --once` fails immediately if another worker owns the lock.

## How the simulator fills and exits

- The standalone SPX/SPXW, SPY and QQQ strategy books prefer the scoped expiry and compare ATM and adjacent OTM strikes. If the Trade Plan blocks a sideways setup, there is no trade to simulate.
- Standalone simulated buys use a fresh ask on the reserved series from Webull or Schwab, observed at or after the reservation. Entries need a valid bid and ask, an observed spread of at most 20% of the midpoint, and an underlying price still inside the setup. The worker skips unavailable contracts and expired signals. These three standalone symbols require observed bid and ask sizes and use one contract. Other policies retain their own recorded caps.
- It tracks the buffered underlying stop, confirmed swing adjustments, TP1, TP2 and the time remaining. Two contracts allow a partial exit at TP1. A single contract can run toward TP2 in an expanding regime. See [Adaptive paper exits](ADAPTIVE_PAPER_EXITS.md) for risk budgets, discretionary exits and research comparisons. All intraday strategies observe their account’s $5,000 daily loss halt alongside the strategy stop and invalidation rules. Losses can continue while waiting for a bid or after a price gap.
- A paper exit uses a fresh bid observed at or after the exit trigger. If a contract expires before an exit can be valued, it is marked unresolved. Open P/L uses fresh bids and displays coverage. Fees are an assumed $0.65 per contract per side. The simulator approximates small fills from displayed quotes and does not submit brokerage orders.
- Daily learning fits a regularized model using prior closed paper trades. It compares the model's suggested filter with all observed fills on later sessions and shows how many trades it would retain. Suggestions are advisory. The model cannot infer P/L for skipped alerts or unavailable contracts.

## Verification

From the extracted folder, run `python -m pytest tests/test_paper_dashboard.py -q` for tests using local fixtures. Live cloud credentials and actual service deployment must be verified in your own environment.

## After-close session research

The PostgreSQL-backed Paper worker records research observations for SPY, SPX and QQQ during regular hours, honoring their history permissions. It reuses the A/B/C scan where possible, but does not create paper entries or Discord alerts through this path. After close, open AI Learning in Quant Desk to see coverage, price events, why setups waited and why the simulator skipped entries. Fills are not required; gaps without usable observations are not scored. Existing research flags and budgets govern optional OpenAI feedback and challenger validation. Reports do not change production rules.
