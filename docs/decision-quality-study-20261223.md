# Decision-quality research — Dec 23, 2026

Offline, attribution-only, paper research. No application imports, production routes,
new strategy entries, settings or orders. This draft does not change the live worker.
Inputs must be immutable saved worker records, never replay/synthetic fills passed off as paper.
The discovery cutoff is fixed at Dec 23, 2026; no post-cutoff observations were available.

## Frozen exploratory rules and retrospective findings

- MNQ enhanced book only: Range reversal in Range; Compression expansion, Market
  structure breakout and Volume expansion breakout in Expansion outside cash hours,
  or Trend/Expansion during cash hours with aligned saved SPX/SPY/QQQ direction.
  Neutral, mixed, opposed and missing cash context are not interchangeable.
  Unknown regime/context and strategies outside the hypothesis remain unverified
  (not evidence to disable them). MES remains unverified. Use decision signal time,
  not fill time, for selector attribution. Supply actual `market_session.rth_bounds`
  (converted to aware ISO timestamps) for each CME trade date; don't assume a
  regular close on shortened sessions. For Dec 21–23 the regular XNYS session was
  09:30–16:00 ET (NYSE published calendar: https://www.nyse.com/trade/hours-calendars).
  Saved directional labels do not independently prove quote/context freshness.
- Discovery archive: read-only `qd25_observation`, kind `futures_lab_session_v1`,
  MNQ, scope Dec 21–23, payload.parity.trades. 696 closed records, 388 distinct
  symbol/trade-date/signal-time/direction opportunities, net +1691.50, 297 wins,
  399 losses, profit factor 1.0991. Selected 165 records, 107 opportunities,
  +3292.00, 92 wins, 73 losses, PF 2.0694. Excluded 173 (-1705.50); unverified
  358 (+105.00). Selected daily P/L +1439.50, +1745.50, +107.00 vs baseline
  +1008.00, +1685.50, -1002.00. This is a discovery subset of observed P/L,
  NOT a replay of changed execution, risk, capital or exit behavior; no guarantee.
  Books and simultaneous strategy signals overlap and are not a single portfolio.
- Options: actual 47 closed trades (46 distinct opportunities), Dec 14–23,
  17 wins, 30 losses, net +74.90. Plan-entry extension relative to structural
  risk was not discriminating (46 not extended, one invalid plan). A separate
  five-minute directional impulse relative to median preceding 10 minute ranges
  was observable on only 23 trades: 6 extended (1 win, -502.80), 17 not extended
  (7 wins, -198.10), 24 missing (+775.80). The 3-range label is exploratory,
  not a production gate. Missing coverage is not a losing or neutral signal.
- Range-only profit protection: arm after +20%, retain half observed peak gain,
  price a hypothetical earlier exit at a subsequent fresh sized exact-contract bid,
  not at triggering bid, modeled $0.65 per contract per side and stored multiplier.
  Never widen the 30% safety stop. 11 actual Range trades total -240.30;
  5 illustrative alternative exits netted exactly zero aggregate improvement,
  offsetting gains and losses. 2,893 trade-linked observations in the option
  history had incomplete venue/receipt attribution. No new executable fill is
  established. No universal trailing or wider-stop recommendation.
- Reservation timing: classify a qualifying book arriving after expiry as late
  evidence; do not reuse it to fill an expired reservation. Any actual re-rank
  would need a fresh setup, risk check and reservation, quote, size and venue.
  Dec 17 QQQ archived timing example ~415 ms beyond expiry is a diagnostic, not
  a missed fill. This module only audits, it does not retry orders.

## Running the study

From repo root: `python -m unittest discover -s tests -p test_decision_quality_study.py`.
Standard library only. Use `normalize_futures(symbol, session, payload,
cash_bounds=(open_iso, close_iso))` on verified saved session records;
separate books and symbols before `evaluate_trial`. Only specify
cash_session_closed for a calendar-verified noncash date. Use normalize_option
with a verified actual CLOSED body. Call prior_move_features with completed
contiguous minute bars and receipt timestamps known at the cutoff. Audit tape
with strict defaults; historical illustrative mode is diagnostic only, never
credit a simulated exit as an actual fill. Do not import private archives into
the repository. Tests use synthetic fixtures solely for correctness.

Forward review: 10 later eligible sessions and 30 distinct opportunities are
minimum research-review floors, not statistical proof. Check complete quote,
receipt, fees/slippage/size, source, regime and actual session book coverage;
separate missing context; compare after-cost net, profit factor, adverse
excursion, drawdown, exposure, opportunity cost, and leave-one-session-out.
Retain negative results. No promotion even if metrics pass, no backfill.
Report prospective native vs with-cash cohorts separately. No model promotion
or entry/exit/risk/time filter changes without separate authorization and
proper worker integration review.

## Release isolation

This is research code, not live integration; no normal-paper-path recovery or
new executable fill claimed. PR #117 regime attribution and PR #118 exit learning
remain separate. Accepted worker C c007468759c58be3478bad16adbcac5ab37dbb34 and
disabled gateway pin 612766ac2c2e18b94da23497a6b4d79df7725c14 must not be
overwritten by this branch or raw PR117. Full relevant suite, disposable DB,
affected UI, current exposure, safe calendar window, reviewed C-compatible
ancestry and cross-project observation compatibility are prerequisites for any
future runtime integration. Neither this draft nor its synthetic tests release
an active strategy. Rollback for this draft: close it; no production state changed.
