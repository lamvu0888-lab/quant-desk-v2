# Futures research audit — December 22, 2026 (ET)

Scope: saved independently recorded paper simulations, MES/MNQ CME trade dates Dec 18, 21, 22. Partial coverage, changing builds and concurrent books; not a single-account portfolio or a complete market replay. P/L is saved modeled net realized P/L. No new trading rule.

## Findings
- MES: 946 closed book trades, -$4,082.50; 485 distinct signal times. MNQ: 676 closed book trades, -$188; 365 distinct signal times.
- Failed Breakout Reversal and Liquidity Sweep Reversal share one detector at the audited base. Their fill, exit, side, price and P/L matched for all 70 MES and 74 MNQ pairs. Each MES book lost $192.50; each MNQ book gained $492. Retain separate ledger books, but group their shared hypothesis in prospective research.
- MNQ compression/expansion +$426 (58 trades, positive each observed day). Breakout/retest -$595.50 (61), volume expansion breakout -$494.50 (88), both negative each day. MES support/resistance bounce -$642.50 (76), range reversal -$498.75 (104), breakout/retest -$442.50 (83), each negative all three days.
- MES 248/485 and MNQ 172/365 signal times had multiple books; maximum 6 and 8, respectively. MNQ's Dec 22 11:39 cluster lost $1,156 across 8 books. Cluster and day-level analysis are essential.

## Dec 22 regular-hours parity shadow cohorts
Cash-side alignment was recorded in existing shadow trade metadata. Not a controlled matched comparison; no inference of a causal treatment effect. The old archive does not retain all individual context timestamps.

| Symbol | Context | Trades | Wins | Net P/L | Distinct times within cohort |
|---|---|---:|---:|---:|---:|
| MES | Aligned | 70 | 29 | -397.50 | 35 |
| MES | Opposing | 11 | 0 | -216.25 | 4 |
| MES | Mixed | 6 | 2 | -225.00 | 2 |
| MES | Missing/not recorded | 20 | 8 | -102.50 | 17 |
| MNQ | Aligned | 80 | 37 | +810.00 | 33 |
| MNQ | Opposing | 26 | 8 | -886.50 | 7 |
| MNQ | Missing/not recorded | 16 | 10 | +376.00 | 16 |

Missing/not recorded includes research paths without attribution; do not infer provider outage. Signal-time cohorts can overlap. Existing parity shadow changes several variables and its P/L is not attributable to cash context alone.

## Proposed research instrumentation
Use the existing persisted Quant Desk SPX/SPY and QQQ context, not provider requests. Record as-of classification, regime, available bar/receipt timestamps and fresh gamma/flow evidence in the first shadow decision event; use signal ID to join with existing reservation, fill and exit events. Respect the existing regular-session scope, 90-second freshness check and opening flow exclusion; unavailable/neutral is not opposing. Never map cash-price levels into futures without verified basis. Mark the shared reversal hypothesis. No trade decisions, settings, execution logic, thresholds or paid requests modified.

## Next collection and experiment
Collect at least a week prospectively and extend to 10 eligible sessions where feasible, with at least five later untouched sessions for held-out evaluation. Predefine same-signal opposing-context versus baseline comparisons by symbol, setup, regime and fixed ET window, independent cluster/day counts, after-modeled-cost P/L, drawdown, coverage, delay and opportunity cost; include unavailable context as a separate cohort and retain negative results. Keep context experiments shadow-only and don't promote a rule on three partial sessions. Group correlated/shared detectors analytically, not by deleting ledger history. No time filter or entry-policy change.

## Verification and limits
Base d078b0d385cdef9002e9fdd9fab0d408818a40b2. Ten targeted local unittest cases passed on fetched modules, including normal research pending/fill/exit, same-time book and wrong contract rejection, invalid setup and provisional path. Frozen before/after normal path outcomes unchanged aside from audit metadata; compilation passed. Full suite, actual disposable PostgreSQL integration and live archive/UI acceptance were not performed. Draft only; no deployment. Rollback before merge: close draft; after a separately verified merge, revert only this change.
