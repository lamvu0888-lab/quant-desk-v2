# Quant Desk Backtest Lab

Use **Workspace → Backtest Lab**. The research job reads completed sessions, uses one verified broker per day and writes only to the additive qd_lab_v1 table. A research record cannot create a trade, send an alert or promote a strategy. Existing scans, reviews and paper fills remain unchanged.

## How to read results

- **Forward paper** reports recorded, closed trades under the rules that applied at the time. Net dollars come from the sum of recorded fill P/L. Historical fills are never rewritten using today's risk settings.
- **Native cash** reuses rotation.evaluate on contiguous minute prefixes. Spot is the completed close. The study anchors one minute later, isolates a 15-minute observation window per strategy and keeps the automatic selection flag. Close-only spot, different polling, revised history and missing execution checks make this a directional proxy. A bar that hits both barriers is unscored unless its open resolves the order. Excursions exclude unknown movements within the exit bar. Each ticker has its own point scale.
- **Profile quote replay** uses the existing profile_review and profile_option_replay recorded books, historical fixed structural stop and time or target exit. It is a separate shadow policy. The independent option simulator uses the 30% trigger as well.
- The 3m and 5m boundary comparisons measure waiting from the same 1m signal. Opening range timing separately recomputes confirmations on compatible OHLCV days. Archived probes of flow and gamma are retrospective proxies. Use observed availability clocks for a strict point-in-time test.
- Historical ETF weights can support bar volume. SPX has no share volume. Missing futures context, unknown timestamps and unpriced option paths are not synthesized. No footprint subscription is needed.
- First premarket level contacts use the prior and touch closes. A cross is a break. A close back on the original side is a hold from above or rejection from below. The first later touch tests the retest. Only an explicit matching trigger and target from the published plan can generate a target label. Touch labels are independent of trade confirmation.
- Sharpe and Sortino are unannualized active-session P/L ratios. Inactive sessions are excluded. The leaderboard describes a sample and does not rank equivalent live returns. Overlapping books are correlated.

## Daily job and vendor boundary

The Render paper worker runs a separate single-thread task after the exchange close plus 30 minutes, during hours 16–23 or 00–08 ET. Startup catches up the latest completed session and up to 15 archived days. Weekly and monthly reviews are period-to-date through each session. PostgreSQL retains old versions. The Streamlit view reads recent results on interaction with a three-minute cache. There is no forced page refresh.

Only documented GET routes are used. There is no automatic submission. Each latest-session pass makes at most 24 requests with a 1.5 second interval and stops on HTTP 401/429 or a reported reserve of 75/minute or 10,000/day. There is no bulk download. Failed passes back off to the next session. Use the audit record for actual status and headers. Limits missing from headers remain unverified.

The daily queue covers eight rotation hypotheses for three symbols. Copy one prompt into the official backtester and preserve its QD marker. The next pass checks up to 200 recent items and inspects up to four unexamined details. It imports identifiable runs with stats by content hash. Conversation text is discarded. A matching identifier is not proof of rule parity. Returned code is inert. Only the private operator can inspect raw output. Set QD_LAB_OPERATOR privately in Streamlit secrets for that panel, or use the CLI on a trusted machine with the existing MONITOR_JOURNAL_DSN.

    python -m backtest_lab.operator inventory
    python -m backtest_lab.operator prompt --symbol SPX --day 2026-12-16
    python -m backtest_lab.operator runs
    python -m backtest_lab.operator import --input detail.json
    python -m backtest_lab.operator report --kind month
    python -m backtest_lab.operator compare --input normalized.json

Compare accepts an object with vendor, native and paper arrays. Each trade needs symbol, strategy, version, timezone-aware entry, signed side and contract. Missing identifiers and date-only entries stay unmatched. Inspect rule definitions, fills, timestamps and fees before accepting any parity claim.

## Optional mounted storage

Install duckdb separately in the research environment. Set QD_RESEARCH_ROOT to a mounted research folder outside any temporary recorder cleanup tree. The worker does not assume a mount or copy raw account information. Archive files are append-only, deduplicated and partitioned by kind, instrument and session. No expiration job touches them.

    python -m backtest_lab.operator archive --kind quote --symbol SPY --day 2026-12-16 --input tape.jsonl
    python -m backtest_lab.operator option-run --day 2026-12-16 --input experiment.json

Each JSONL observation needs symbol, source, session, time and received with UTC offsets. For candles time means the completed close. Quote records require contract, bid, ask, bid_size, ask_size and evidence equal to Real quotes. Interleave underlying observations with underlying and price to test structural exits. Only use verified feeds. Do not mark models as quotes. The experiment object supplies asof, intent and candidates. Intent fields are symbol, signal, side, stop, target and hold minutes. Each candidate needs OCC contract, selected_at, type, expiry, strike and the original rank. Save Greeks, spread and moneyness when known. The simulator never infers a settlement fill. It declines expired series and marks unresolved paths missing. Review exchange fees before interpreting net figures.

## Validation and rollback

Use a disposable database with QUANT_DESK_TEST_PG_DSN for the migration test. Run python -m pytest -q. The optional archive tests require duckdb. Keep final holdout data separate from parameter selection. The offline walk-forward helper reserves the final 20 active days, uses at least 40 development days and 20-day test folds. It requires 60 samples over 20 sessions for bootstrap intervals and adjusts tails for tested variants. It cannot grant promotion. Live adaptation requires independent validation, adequate out-of-sample evidence, shadow results, forward paper review and explicit approval.

Set QD_BACKTEST_LAB=0 on the paper worker and redeploy to pause research alone. Revert the Backtest Lab merge commit on main for a complete code rollback. Leave qd_lab_v1 intact. Recheck the paper heartbeat and both dashboards. Do not roll the database back.

## Matched research and independent controls

Daily research records the effect of excluding the best paper result, dominant rejection and missing-price reasons, and paired changes versus the one-minute baseline. Comparisons keep only the same symbol, day, strategy and signal for which both paths exist. Delayed entry checks can condition on subsequent availability. Treat results as descriptive. The two-sided bootstrap uses sessions as clusters and adjusts across alternatives within the study. A blank interval means insufficient support.

The indicator study uses intraday warmup and the existing EMA and range primitives. It evaluates contiguous finished buckets only. All variants are directional hypotheses with a common next-close anchor and fixed 15-minute endpoint, independent of live eligibility. The 9/21 study needs consecutive qualifying 3m closes, while the 8/10 study needs a test of the fast line and continuation through the prior candle. Trend combinations require aligned EMA readings. The opening range uses the first 15 minutes and rolling structure uses the prior 15 minutes. Volume breakout needs 1.5 times the recent average. VWAP requires actual weights and average prices. See backtest_lab/studies.py for the precise versioned definitions.

Dealer observations compare 0DTE and all-expiry levels separately. Each 15-minute observation starts after both the request clock and a one-minute model publication buffer. Never interpret dealer positioning as a measured inventory. Four sparse probes do not replace a continuous tape.

The private option-run input can include strategy, version, regime, partition, frozen_through and parity_verified in intent. Use partition "oos" only on independently validated data after the frozen training boundary. These declarations require human verification. Never label a final holdout, exploratory path or vendor approximation as verified. Only primary rank-one real-quote baseline outcomes qualify for the research watchlist. Conflicting revisions or unfilled primary candidates disqualify a cohort. A candidate needs matching later forward evidence from the same strategy, instrument, regime and version. There is no broker action path.

The one-time route audit uses the unused portion of the same 24-request ceiling for flow, net flow, exposure profile, changes and history. It saves only response shape and status. The daily sync still reads the current completed session only. Weekly and monthly summaries use stored studies.
