# Confirmation Quality program — December 29 discovery cutoff

Owner instruction: production paper only; critical reliability/evidence first,
new strategy and exit hypotheses shadow only. No real execution, permissions,
thresholds, policy, gateway, external alerts, provider calls, costs, or dormant
strategy activation. Preserve accepted worker b82f2dfe and #129 ORB rollout.
Main 07dfc95f and deployed worker diverge; do not deploy main for this work.

## Release 1 (this PR): immutable evidence and offline cohort lab

At the end of the normal scan, after all reservation and wakeup calls, project
the already-read shared decision snapshot (bounded numerical/enumerated
values, validated cash source clocks, regime, EMA, VWAP, movement, GEX value,
scope, model/receipt time, version when present, options flow with opening
exclusion, CVD quality, available frozen profile/peer). No I/O, provider call,
history recalculation or added DB transaction. Persist on the existing
paper_scan_event only: latest dashboard status remains unchanged. Attach exact
candidate refs including independent Rotation records, not a ticker/time fuzzy
join. Common context does not establish actual strategy use. Capture malformed,
missing, late or unverified context as unknown; retain existing risk controls.
No artificial historical fills or records. Capture may be unavailable on old
scans, older entry bars, non-paper grants or mismatched clocks. No analytics in
entry/management loop. To reverse, revert only the task-owned commit and use
previous verified worker exact commit; no schema migration.

Local export-only research/confirmation_cohorts.py labels frozen existing
candidates for individual regime/location/flow/footprint/peer hypotheses. It
requires an exact candidate reference, same symbol/session/closed minute,
as-of scan before reservation; historical incomplete data stays unavailable.
Existing recorded closed net P/L only, no estimate of a missed executable
fill or new execution. Compare discovery through Dec 29 with prospective
observations after it separately; no production calls. Rule parameters
(0.5R extension and 1.35R remaining room) are frozen research cutoffs, not
active settings. These are individual exploratory cohorts, not joint validated
entry rules. Preserve no-trigger, unverified, skipped, open and closed
distinctions. Run after close with an authorized local JSONL export of
{trade,event} exact pairs: python -m research.confirmation_cohorts pairs.jsonl.
The collector does not automatically invoke the evaluator.

## Program backlog and current baselines (do not enable/publish orders)

- #127 quote latency live; benchmark fresh normal worker per stage p50/p95,
  same exact bid/ask size and valid post-reservation book. 79/114 historical
  skips involved expired quotes; no claim of missed profit. No unverified
  changes to active execution now.
- #121 existing frozen Regime Fusion shadow, merged on another branch, not
  asserted present on deployed worker; use exact historical shadow evaluator
  and compatibility review, not a second production book. Extend adapter
  with exact joined evidence, shared setup axes and actual queue timestamp.
  Collapse failed breakout / sweep duplicates, track concurrent-book overlap.
- #117 / #120 existing native vs with-cash futures selector attribution; keep
  original and enhanced paper decisions unchanged. Study MNQ range reversal,
  failed/sweep, VWAP reclaim, compression then separately MES weak cohorts.
- Stratify by market regime AND migration/early release, continuation,
  exhaustion. Compare completed 1m/3m trigger with completed 5m context;
  no lookahead from an incomplete higher-timeframe candle. Separate measured
  footprint from sampled/estimated CVD; missing optional input never vetoes
  baseline. GEX positive is not bullish and ES/NQ movement does not prove
  actual dealer hedging.
- Shadow specificity: trend/EMA/MTF require structural pullback and early
  continuation; VWAP reclaim needs acceptance and retest; mean/value/range
  reversal requires stable frozen VAH/VAL boundary and failed acceptance;
  breakout/retest/ORB/structure/volume/compression needs frozen boundary,
  completed expansion and follow-through; low-volume acceleration needs
  actual supported profile, next opposing level; sweep needs reclaim and
  change of structure; gap reversal needs cash gap rejection; gamma wall
  needs stable same-scope wall and reaction; relative strength needs persistent
  aligned own-symbol structure plus peer return, not simply SPY/QQQ spread;
  power-hour requires time window and unobstructed target; KLI needs verified
  key level/reaction; Chart Matches need earlier same-symbol independent
  context; Early needs completed 1m plus 3m/5m. ABC, Movement, warnings,
  Swing/LEAPS remain separately labeled, no dormant activation. Many family-
  specific confirmations need new verified inputs and are NOT implemented by
  the simple cohort labels in this PR.
- Existing decision-quality and range-trail exit study #119, #120, #118:
  keep baseline structural and premium exits; compare protective, stagnation,
  regime transition, volatility-adjusted variants only with later qualifying
  exact book, size, spread, cost and risk. No counterfactual P/L from cash,
  no widened premium stop, no fabricated fills. Retrospective MFE/MAE isn't
  proof of executability.
- Existing #125/#128 dashboard learning + heavy research deferral: build
  compact archived coverage/confirmation and cohort display only after
  verifying this archive deployed. Do not duplicate current dashboard
  research or do any historical analytics during active market.
- Before promotion: at least 10–20 new sessions AND adequate independent
  signal clusters, frozen hypotheses, held-out costs, confidence intervals/
  day/block resampling, drawdown/expectancy/PF, missing-data coverage,
  comparison without best day, delay and negative results. No guarantee of
  profit. Approval/release must validate exact worker ancestry, tests,
  isolated DB/UI and current positions/reservations/calendar; maintain
  gateway/pins/order locks and one ledger owner.

## Evidence and performance

Analysis sample 56 closed options (+$170.20 PF 1.04, excluding best -$1218.50)
and 7,214 overlapping futures closes, seven baseline/six enhanced sessions.
High scores were not calibrated outcomes. Only 4/56 option plans had numeric
GEX directly, and 3 had explicit flow confirmation. 26 ahead/37 behind
live/main divergence at inspection. This PR adds a narrow capture and
separately runnable shadow cohort tool, not all backlog strategy detectors.

Local 10 pure standard-library tests + compilation passed. Synthetic CPU
benchmark (20,000 single-scan calls) p50 28us / p95 57us / p99 759us on this
executor; not production latency or database evidence. Actual SQLite and
disposable PostgreSQL integration, normal paper path, full tests and browser
smoke requested by CI, not yet verified. No live release while market open.
