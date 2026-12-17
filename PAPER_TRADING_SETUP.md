# Quant Desk Paper Trading

## Verify the standalone paper worker

Open **Paper worker status** in the single Trade Plan view or the standalone Paper Trading dashboard with demo data off. In the paper dashboard, select SPX, SPY or QQQ. **Refresh worker evidence** rereads the shared journal. The dashboard can export the selected ticker’s sanitized evidence. The same report for all three tickers is available with `python paper_worker_report.py` in the existing paper worker environment. The report uses a read-only transaction on `MONITOR_JOURNAL_DSN`.

1. Check a successful authenticated watchlist refresh, effective revision and monitor/paper grants. Compare the file revision with the Git blob for `monitor_data/discord_watchlist.json` on the configured branch. A recent worker heartbeat alone cannot verify a scan. Expired permissions block new entries while protective exits continue.
2. Check the timestamp of the last completed worker evaluation for each ticker. For a setup or rejection, inspect the selected cash provider, event and receipt times, setup close, Tradytics interval closes and pressure provenance. A current status can report that the ticker has not been scanned. For SPX, check the worker’s Schwab reader and its shared authorized token store. Streamlit secrets and Render worker variables are configured independently. Check the Schwab app keys and the existing `SCHWAB_TOKEN_DSN` or persistent `SCHWAB_TOKEN_PATH` privately if the reader or authorization is unavailable. Token rotation runs separately.
3. Follow a reserved candidate to the matching paper ledger row and executable contract. Record a wait or rejection if a mandatory check fails. On Dec. 4 the screenshot’s 20/100 score, missing confirmations and 0.83R room would still preclude an Original entry even with an entitled futures footprint. A valid zero-fill session is possible.
4. Read the current-session A/B/C publication and its timestamp independently. Check the comparison status separately. Plan generation retains its per-ticker AI permission and budget. `QD_PAPER_ABC_COMPARISON_ENTRIES` defaults to false for new deployments.

## Paper account limits

Paper stops use setup invalidation or a verified bid at or below 70% of the actual option entry premium, whichever comes first. Dollar exposure, daily losses and daily trade count are uncapped. Gaps and missing quotes can cause a worse exit. Original, Early and KLI share two simultaneous contract slots. Each profile, rotation, Chart Match and A/B/C book has independent slots. Repeated observations of the same setup cannot create duplicate positions.

The premium test uses the actual price per contract before fees, including after partial profits. Existing [Swing and LEAPS](SWING_LEAPS.md) positions also follow the premium rule during regular hours.

## How the simulator fills and exits

- The standalone SPX/SPXW, SPY and QQQ strategy books prefer the scoped expiry and compare ATM and adjacent OTM strikes. If the Trade Plan blocks a sideways setup, there is no trade to simulate.
- Standalone simulated buys use a fresh ask on the reserved series from Webull or Schwab, observed at or after the reservation. Entries need a valid bid and ask, an observed spread of at most 20% of the midpoint, and an underlying price still inside the setup. The worker skips unavailable contracts and expired signals. These three standalone symbols require observed bid and ask sizes and use one contract. Other policies retain their own recorded caps.
- It tracks the buffered underlying stop, confirmed swing adjustments, TP1, TP2 and the time remaining. Two contracts allow a partial exit at TP1. A single contract can run toward TP2 in an expanding regime. See [Adaptive paper exits](ADAPTIVE_PAPER_EXITS.md) for discretionary exits and research comparisons. Losses can continue while waiting for a bid or after a price gap.
- A paper exit uses a fresh bid observed at or after the exit trigger. If a contract expires before an exit can be valued, it is marked unresolved. Open P/L uses fresh bids and displays coverage. Fees are an assumed $0.65 per contract per side. The simulator approximates small fills from displayed quotes and does not submit brokerage orders.
- Daily learning fits a regularized model using prior closed paper trades. It compares the model's suggested filter with all observed fills on later sessions and shows how many trades it would retain. Suggestions are advisory. The model cannot infer P/L for skipped alerts or unavailable contracts.

## Verification

From the extracted folder, run `python -m pytest tests/test_paper_dashboard.py -q` for tests using local fixtures. Live cloud credentials and actual service deployment must be verified in your own environment.

## After-close session research

The PostgreSQL-backed Paper worker records research observations for SPY, SPX and QQQ during regular hours, honoring their history permissions. It reuses the A/B/C scan where possible, but does not create paper entries or Discord alerts through this path. After close, open AI Learning in Quant Desk to see coverage, price events, why setups waited and why the simulator skipped entries. Fills are not required; gaps without usable observations are not scored. Existing research flags and budgets govern optional OpenAI feedback and challenger validation. Reports do not change production rules.
