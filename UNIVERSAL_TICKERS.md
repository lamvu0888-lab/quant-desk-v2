# Universal ticker workspaces

Open a symbol in the header, choose a favorite, or select a scanner or stock money-map row. The address bar preserves the selected symbol, favorites and recent symbols for a reload or bookmark. Company-name search uses a configured Schwab account. Preview uses labeled synthetic observations. Live mode requires the selected provider to return data for the requested instrument.

## Data coverage

| Workspace | Behavior |
| --- | --- |
| Prices, EMA and volatility | Equity and ETF price history is scoped by symbol. Cash SPX retains its Schwab route. Data Health identifies the active source and available alternatives. |
| Flow, dealer positioning and dark pool | These views need corresponding Tradytics coverage. An equity can use its own footprint when available. Candle-based CVD is labeled as an estimate. SPX can use a labeled ES/MES proxy. |
| Contracts and option scenarios | Select an actual listed expiry. Rank and price verified contracts using their own multiplier, exact series and executable quote checks. An unavailable chain leaves underlying analysis accessible. |
| Adjusted contracts | A verified simple share deliverable can be modeled when the shares and premium multiplier agree. Mixed deliverables, cash-in-lieu adjustments and unknown index terms require a different payoff model and are excluded. |
| Futures | Enter /ES or /MES to inspect completed regular-session front-contract prices, EMA and observed flow with Webull futures access. Equity option planning and paper fills are unavailable on this route. |
| A/B/C plans | Trade Plan displays the selected ticker's cached scenario. An explicit request queues work when AI planning is configured, the market is open, evidence is ready and the dashboard can write to the worker journal. Existing validation and API budgets apply. Earnings and events are labeled unavailable when the evidence has no verified calendar. |

## Watchlist and paper risk

Under **Feed controls**, open **Discord ticker monitoring**. Enter the watchlist and the permitted symbols for market monitoring, Discord, AI, paper trading, historical collection and machine learning. Market monitoring is the master switch for a background symbol. Historical collection supplies training data. Enter a symbol in its individual permission fields and save to enable those jobs. The existing watchlist capacity is 12 background symbols. On-demand analysis has no 12-symbol universe restriction.

Existing shared watchlists retain their settings. Without a configured list the default is SPY, SPX and QQQ. The account simulator checks pending paper fills serially under the existing worker lock. Standard and Early entries share remaining daily capacity and open contract/debit capacity across symbols. Closing contracts releases their open debit reservation. A fresh mark is required on existing open positions before a ranked entry. Independent research comparison books keep separate balances. Existing open positions continue to receive exit management after a symbol is removed from new entries.

Open **Paper Trading** in Quant Desk to see the selected ticker’s positions, fills, comparisons and learning reports. The separately hosted Paper Trading app retains its account view. Selecting a symbol in either the cloud watchlist or the personal favorites list opens its workspace. Only saving worker permissions changes the background jobs.

The end-of-day report evaluates both directions for each pair of tickers enabled for historical collection. A pair needs overlapping, time-aligned observations before its lead/lag estimate can be interpreted.

The minimum evidence score is 60. The active paper book caps open debit at $10,000, open quantity at two contracts and daily loss at $5,000. Its structural and emergency exits use the existing adaptive-exit policy. Gaps and thin markets can produce losses beyond a modeled exit. Per-symbol research uses chronological samples. Additional tickers require recorded data before their thresholds or models can be validated.

## Verification

The full automated suite passed on November 30, 2026: **427 passed**, with 8 dependency deprecation warnings. The run used a disposable PostgreSQL server and the SQLite tests. Streamlit tests switched among SPY, SPX, QQQ, NVDA, TSLA, AAPL, AMD, AVGO, META, MSFT, IWM, DIA, FIZZ and BRK.B across 15 pages. Additional tests exercised the embedded paper ledger, cloud watchlist selection, verified series and multiplier handling, missing listings, invalid symbols, stale quotes, provider fallback and per-account paper limits. Broker responses in these checks came from fixtures. Production entitlements, live provider coverage and external alert delivery require separate verification.

## Review in the existing Windows project

These commands fetch the review branch and show its modified files. They can run with uncommitted local changes.

```bat
cd /d "E:\Webull autotrade\github\quant_options_agent"
git remote get-url origin
git fetch origin main review/universal-ticker-intelligence
git diff --name-status origin/main...origin/review/universal-ticker-intelligence
git log -1 --oneline origin/review/universal-ticker-intelligence
```

Use the origin pointing to lamvu0888-lab/quant-desk-v2. To test locally, commit or otherwise save your local edits first, then switch to a local review branch tracking origin/review/universal-ticker-intelligence. Run the project test suite with `python -m pytest -q -rs`. PostgreSQL integration tests use the disposable test database settings referenced by the suite. Keep production credentials out of test runs.

The published review branch is the upload. To upload additional local revisions, commit the intended files on a review branch and push that branch with `git push -u origin HEAD:review/universal-ticker-intelligence`. A rejected non-fast-forward push requires reviewing and integrating remote changes first. Merging to main is a separate release decision on hosts configured for automatic deployment.

## Rollback

Before merge, close the review PR. To exit a local review, save any edits and run `git switch -` to return to the previous branch. After a merge, use GitHub's **Revert** on the merged pull request and review the generated rollback PR. This patch makes no database schema or deployment configuration changes. Keep historical journal rows. If worker permissions were edited after rollout, disable the affected background jobs before rolling code back, because older workers interpret the original watchlist format.
