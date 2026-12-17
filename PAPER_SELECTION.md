# Automatic paper strategy selection

Trade Plan shows one automatic selection for the current ticker and the latest scan of eight experimental strategies. The standalone worker scans SPX, SPY and QQQ with current monitor and paper grants. A missing or old scan displays WAIT. No browser, preview, chart replay or historical report can authorize an entry.

## How to compare

- **Overview** shows combined options P/L, daily realized results by New York exit date, and active intraday positions. Independent simulations may hold the same contract.
- **Strategies** shows the current pick for each ticker and a ticker filter for the results. Automatic picks are a subset of the eight individual simulations. Each fill counts once. Win rate uses closed trades. Net dollars include modeled fees and fresh marks on open contracts.
- **Trades** lets you inspect a strategy or the automatic subset. Use Trade history for fills, cumulative P/L and downloads.
- **Research** holds session reviews, A/B/C comparisons and experiments. Refresh reports reloads these on demand. Live updates polls every five seconds for current numbers, positions and enabled history. Pausing the display leaves the worker running.

## Rules

Use completed regular-session cash minutes and a synchronized underlying quote. Require at least 15 minutes of contiguous data and more than 15 minutes before the exchange close. The trend filter compares net movement against twice the average one-minute range of the ten bars preceding confirmation.

| Strategy | Evidence |
| --- | --- |
| Failed breakout reversal | Sweep a recent extreme or close beyond it and reclaim. Break the confirming candle without losing its extreme. |
| Overnight gap reversal | Before 10 a.m. ET, reverse an opening gap of at least three average ranges. Require room to the untouched midpoint. |
| Gamma wall rejection | From 10 a.m. ET, reject a major positive strike with verified positive total gamma. |
| First VWAP pullback | After the first five minutes, hold one side of rising or falling session VWAP until a first test and resumption. |
| CVD divergence reversal | Compare candle-signed cumulative volume at the old and new extreme. Require opposing volume pressure and a reversal. This is an estimate. |
| Volatility compression breakout | Break a tight five-minute range with candle range and volume expansion. |
| Power hour momentum | In the final hour, require the opening 30-minute move from prior close, day direction, recent trend and local breakout to agree. |
| SPY–QQQ relative strength | Compare time-aligned ten-minute returns. Require at least five basis points of relative strength or weakness and a breakout. SPX requires both ETFs moving together. |

Volume-dependent SPX studies use verified ES/MES bars with a frozen basis. VWAP needs full session volume. Missing inputs block the affected setup. Price-only setups can still qualify. The worker uses the prior regular cash close for gaps.

The selector labels the highest-scoring eligible setup before ranking its option. Rule agreement contributes 60 points for confirmation and target room, up to 15 for the regime, 10 for momentum, 5 for estimated volume pressure and 10 for context. Ties use the documented order. Opposing signals or no eligible setup produce no automatic pick. A blocked pick does not silently switch to a later winner. One automatic reservation is allowed per ticker per completed minute. Other qualifying setups are independent comparisons.

The selector has no extra balance. Performance describes a subset of fills and can include simultaneous trades across strategies. It does not simulate a separate capital-constrained portfolio. These are experimental thresholds with no assumed win rate.

## Execution

Each new strategy has independent intraday paper limits shared across its three tickers. The existing single near-money contract path checks capacity, a buffered structural stop, at least 1.35 times initial risk to target, a fresh post-reservation ask with size, a 15-minute maximum planned hold and a subsequent executable exit bid. Non-gap targets use 1.8 times planned risk. At most two contracts can be open per intraday book. Paper stops use setup invalidation or a verified bid at or below 70% of the actual option entry premium, whichever comes first. Dollar exposure, daily losses and daily trade count are uncapped. Gaps and missing quotes can cause a worse exit. All strategies retain their profit and time exits.

Set QD_ROTATION_PAPER_ENTRIES=false on the paper worker to pause new reservations and pending entries while preserving exit management. Keep the new ledger reader deployed while the new books have open trades.
