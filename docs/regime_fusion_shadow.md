# Regime Fusion Shadow v1 — frozen research protocol

**Safety:** standalone read-only analyzer. No imports from the worker, journal,
broker, order router or services. No new data requests, orders, reservation,
paper candidates, positions, policy changes, or automatic promotion. Only
hypotheses, never implied fills. Existing worker remains unchanged. Base:
accepted worker commit 7011e46969fd6b00c76204725b9f9c14cd46e989
(PR #120); do not deploy main or this branch just to run the analyzer.

## Decision rules / provenance

Evaluate existing same-symbol, same-session, same completed bar/contract
observations at their recorded receipt time. Use the enhanced futures
book's persisted regime-selector context and pending decision only; do not
use later fills or revised context. Do not join distinct decision timestamps
backwards. A 85-second freshness ceiling mirrors the existing completed-minute
futures context check; stale/future/incomplete context is unverified.
No additional candle required. Group by compatible market behavior:

- Trend/expansion: continuation and retest, or breakout clusters.
  EMA variants share one MA axis, VWAP one VWAP axis, retest one price axis.
  Breakout/structure/chart shape/provisional price breaks share one price
  axis; volume expansion or volume-profile evidence is a separate proxy.
- Compression: watch for breakout; no prediction from compression alone.
- Range: reversal and mean-reversion candidates. Failed break, sweep, bounce
  and range reversal share a price-reversal axis; VWAP, genuine evaluated
  profile, dealer and signed-volume rules have separate axes.
- Two different eligible axes in one compatible cluster, same direction;
  opposing directions or tied clusters abstain. No stacking same signal
  family and no arbitrary selection of one equal-score cluster. First
  qualifying observation per symbol / session / completed bar / futures
  contract has stable ID; later snapshots are marked duplicate, not new trades.
  An independent futures book may already block a direction because it has a
  position; this hypothesis deliberately uses only recorded pending decisions.
- Separate native and with-cash labels. Explicit opposing cash coverage in
  the source selector is distinguished from mixed/neutral/missing/out-of-session.
  No cash API calls; no guessed cash evidence. Cash does not add a vote.
- Axes are **not statistically independent**; weights and thresholds are
  exploratory frozen research choices, not validated trading rules.

Futures adapter: `futures_lab_session_v1` archived payload.parity.decisions.
Only versioned same-time selector records are eligible. Missing selector
coverage is unknown, not no signal. For options use `paper_scan_event` stages,
family refs, queued_at, and phases; only confirmed directional queued refs can
contribute. Original/Early/KLI using the same setup share an axis. A/B/C
planning alone contributes no vote. Historical scan events don't always retain
a directional regime: require a separately verified same-symbol/same-bar
regime snapshot. If absent, report unverified, including profile/rotation
families lacking stage evidence. No attempt to infer direction from the
strategy or volatility label.

## Running (offline, no credentials)

```
python -m research.regime_fusion_shadow local_observations.jsonl --journal-export
```

Input rows use {kind,symbol,scope,origin,id,payload}, optional context with
verified regime/direction/symbol/bar/at when independently stored and joined
causally. Or omit --journal-export for explicit normalized batches. The caller
must maintain the source identity and verified context semantics. Retain outputs
locally, not in production ledger. Do not count the same hypothesis repeatedly
across exports; use stable hypothesis_id. No claim of active hosted shadow
collector: scheduling/wiring is a separate verified deployment step.

For prospective review, compare against individual baseline books and enhanced
books, one fusion hypothesis per symbol/bar, and include rejected/no-trigger/
missing evidence coverage. Freeze rules before forward sessions. Use exact
contract and subsequent contemporaneous bid/ask, size, route, costs and risk
checks or mark outcome unverified; no underlying target-touch-as-option-fill.
Any paper outcome comparison needs a validated independent simulation path.
Compare net expectancy, fees, drawdown, false positives, coverage, missed
winning signals and timing by regime/session; cluster statistics by independent
session and signal, not all overlapping strategy trades. Keep fixed ET bins
and separate RTH/overnight. At least a week collecting data is a starting
point, not proof; require enough independent sessions/regimes, prospective
holdout and stable results under doubled costs. Do not promote automatically.

## Timing

The analyzer runs off-path; no new delay in the incumbent worker. Each batch
returns immediately, or waits/abstains without an extra bar requirement.
input_wait_seconds measures observed earliest eligible input to batch decision,
not an execution latency. Local synthetic large-batch benchmark (36 named
votes, 20,000 evaluations) median 66.74 microseconds, p95 187.43 microseconds,
p99 888.26 microseconds; not hosted or end-to-end market latency. No live
quote/receipt/fill latency has been measured. Production collector wiring,
full suite, DB/UI safety checks, exact ancestry and safe maintenance window
remain prerequisites for hosted release.

## Rollback

No production change. Delete/ignore the isolated research branch or stop
the off-path analyzer. Never revert incumbent worker/gateway.
