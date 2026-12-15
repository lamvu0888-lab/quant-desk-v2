# Volume profile and market structure

The standalone worker evaluates four setups for SPY, QQQ and SPX. Each setup has its own options paper book. Original, Early and Key Level Intelligence (KLI) keep their existing account and rules. A passive replay still records the same underlying signals and cached quotes for comparison. The chart controls affect only the display.

## Using the chart

Open **Market overview → Price & large orders ▾ → Volume profile & structure**. Select the desired layers and choose **Apply**. All six start off. Intraday charts offer a right-edge volume histogram, current and previous value levels, thin-volume zones, confirmed breaks or changes of character, and failed breaks. The readout below the chart opens exact levels, high-volume nodes, low-volume zones, source quality and recent one-minute confirmations in ET. The chart remains usable without a futures subscription.

The point of control (POC) is the highest-volume bin. The value area grows from it to cover at least 70% of measured volume. VAH and VAL are the top and bottom bin centers of that area. P· marks prior levels. A local peak of at least half the POC volume is a high-volume node. A nonzero local trough at most one quarter of that volume is a low-volume node. These are research definitions. Trades at individual prices require complete reconciled prints. Otherwise the estimate spreads each completed minute's volume evenly from its low to its high. Every profile uses a single method. Display bins use whole ticks in 1, 2 or 5 multiples of powers of ten, targeting up to about 48 intervals. Binning affects the levels and outcomes.

SPY and QQQ use their own volume. SPX requires a synchronized listed ES or MES contract. The study subtracts the futures minus cash closing difference from native profile prices. It freezes this difference before the two reaction bars, identifies the contract and reports the timestamp. A missing proxy leaves volume unavailable. Cash structure can still be shown. A prior summary requires the matching previous exchange session, instrument and source. Legacy summaries preserve the original calculation and have no reconstructed histogram.

The chart shows the latest distribution across the displayed session. It cannot reconstruct what an earlier distribution looked like. The worker tests earlier frozen levels instead. POC migration compares two distributions five minutes apart on the same grid and basis, ending two minutes before the latest close. Confirmations are located on the visible candle containing the actual confirming minute. A swing requires two completed bars on each side. A break of structure (BOS) follows a close through a confirmed pivot. A change of character (CHoCH) is a break against the previous break direction. A sweep denotes a failed price break. Actual stop orders are unobserved.

## Frozen setup rules

The worker waits for two complete, consecutive 5m and 3m bars aligned to the regular open. The earliest possible trigger is 09:40 ET. Gaps reset structure. A complete prior session and the developing session through two minutes before the trigger are tested separately. A simultaneous match on both profiles retains both labels, with prior levels taking precedence.

| Setup | Closed-bar evidence | First target |
| --- | --- | --- |
| Value area reversal | Price crosses an edge, returns inside, holds the extreme and confirms through the reclaim bar | POC |
| Breakout retest | A close outside value followed by a retest that closes back on the breakout side | Next profile level |
| Low-volume acceleration | An impulse through a low-volume node that clears the preceding three minutes | Next profile level |
| Liquidity sweep reversal | A failed break of a swing or prior regular-session extreme followed by a confirmed reversal | POC |

Each setup works in both directions. The study uses structural invalidation with the existing volatility buffer. Reversals need a 3m approach and remaining room to POC. Continuations need 3m momentum aligned with the trigger and cannot oppose the 5m trend. If no profile level lies ahead, continuation targets are marked risk projections of 1.5R and 2R. R is the distance from the underlying signal price to its stop. TP2 is informational.

Two rising or falling sets of five-minute highs and lows give the trend. Mixed structure is a range. A large last range versus the preceding median marks high volatility. Two narrow ranges mark compression, requiring an impulse. Repeated crossings near the POC mark chop, where the study skips entries. Optional aligned ten-minute CVD and completed five-minute net premium are recorded as supportive, opposing, neutral or unavailable. Share-volume estimates and observed footprints remain labeled separately. The nearest nonzero modeled gamma strike in the direction of travel is context only. None of these optional observations vetoes a signal.

## Paper execution

The standalone worker enables these books by default. They require the current authenticated monitor and paper grants, a current ledger heartbeat and a verified regular-session scan. Only a fresh confirmation from this scan can enter. The paper worker excludes demo inputs, old research records and offline replay. Neither a Discord message nor an AI call is needed.

1. The worker freezes the reaction level, actual trigger, invalidation, buffered stop and TP1. Price must still hold the trigger and invalidation. Both the confirming close and current cash quote must leave at least 1.35R to TP1. SPX uses synchronized ES or MES for volume and its own cash prices for execution.
2. These setups previously had binary confirmations. Their paper score is a rule checklist, not a win probability. A valid frozen profile reaction earns 25 points, the required closed-bar structure earns 25 and sufficient remaining room earns 20. Aligned 5m trend, supportive flow and supportive CVD each add 10. A missing or opposing optional feed adds zero and keeps its own label. The configured entry minimum still applies. A score alone cannot open a position.
3. The existing paper ranker checks regular, standard ATM or adjacent OTM calls or puts at Webull and Schwab. It verifies the contract, quote and receipt times, spread, size, fees, stressed stop and option reward/risk. Each reservation specifies one contract and a maximum ask. The earliest qualifying scan gets the reservation. Repeated scans of the same minute cannot reserve twice. Each setup has its own ten-minute ticker cooldown.
4. A fill requires newer cash and an executable quote for the reserved series before the rank expires. The ask cannot exceed the reserved limit. Both sides need size. A different verified broker may provide that same contract. The paper ledger records the actual venue. The three main strategies and each profile book can hold the same ticker independently. Never combine these separate experiments as one portfolio.
5. The paper worker manages one contract with a structural stop, invalidation, protective trailing logic, early exits, full exit at TP1 and the existing 15-minute holding window measured from the next minute boundary. The ranker requires room for the planned hold before the close. The exit needs a newer, sized bid. Missing quotes can leave exits unresolved. Each profile book can open one contract per signal and hold up to two contracts across tickers. Its separate limits are $10,000 in open debit including entry fees and a $5,000 daily loss halt. A halt blocks entries and triggers exits at verified bids.

Use **Paper strategy** to select a book, then **Open positions** or **Trade history** for its reservations, skips, fills and exits. **Daily learning** compares the four books for the chosen session. Fees apply on each side. Win rate and closed P/L exclude open, skipped, pending and unpriced outcomes. **Session decisions and volume-profile research** links each strategy to the saved scan, rank attempts and matching ledger reservation. Earlier dates have no retroactive paper trades. A quiet session can have zero fills.

## Shadow replay

Open the paper dashboard, choose the session and ticker and expand **Session decisions and volume-profile research → Volume profile & market structure · Shadow replay**. Compare the signal with the same scan's three recorded decisions. Absence of a comparable stage leaves the match incomplete. A missing same-side flag is a research observation.

The monitor needs its existing paper grant and current watchlist. It captures research after the existing strategies run, including when none has a setup. The replay inputs live inside immutable paper scan events. The latest status omits the cache sample. Earlier sessions cannot be reconstructed from a bounded status view. The passive study rejects preview data, wrong symbols, stale grants and mismatched cash clocks. It never initiates a provider request. The separate paper execution path can request fresh quotes through the standard broker readers.

- The review counts one signal per ticker, completed minute, setup and direction. It never replaces that signal with a later, more favorable quote. Different hypotheses can overlap.
- The worker keeps at most six nearby strikes per side and venue for the selected expiration, within three ETF points or fifteen SPX points. This includes potential follow-up books even on scans without new setups. An absent quote or a contract moving beyond this range can leave an outcome unknown.
- An illustrative one-contract entry requires a timely, two-sided, standard Webull or Schwab contract with sizes, verified delay, clock alignment and the existing spread checks. The decision selects ATM or the adjacent OTM strike. The replay uses the existing 1.35R research floor at decision and entry, then requires a later cash quote and fresh book for that same contract and venue at or below the observed ask limit within the paper entry window.
- The first target or structural stop is evaluated from completed underlying candles. The time horizon ends 15 minutes after the rounded-up decision minute, capped at 30 seconds before the regular close. An exit requires a new bid after the exit trigger. Gaps, ambiguous same-bar hits and missing evidence leave pricing unverified. The simulation crosses the spread and deducts the paper fee plus a one-cent-per-share stress on each side.
- Only priced observations contribute to win percentage, mean net, total net and closed-result drawdown. These are sample statistics. Overlapping opportunities, different quantities and incomplete quote coverage prevent interpreting them as an account return or direct ranking against the paper ledger. The three existing strategies use their actual linked reservations and realized results.

## Offline replay

Run from the repository root with one file per instrument. Supply timezone-aware minute **starts** in timestamp or time_utc, plus open, high, low, close, volume and optional symbol and received_at. For SPX include the exact matching futures file and quarterly contract. Without receipt times, the CLI assumes availability at minute close.

```sh
python -m research.profile_replay SPY.csv --symbol SPY
python -m research.profile_replay QQQ.csv --symbol QQQ
python -m research.profile_replay SPX.csv --symbol SPX --futures ESZ26.csv --contract ESZ26
```

The CLI takes the first signal per non-overlapping 15-minute window by default. It scores subsequent underlying candles in a separate pass, marks incomplete coverage and never estimates options profit. This sampling rule differs from the per-signal dashboard study. It makes no journal writes.

## Verification and rollback

Run `python -m pytest -q tests/test_profile*.py tests/test_market_board.py tests/test_paper_session_evidence.py` and the offline browser checks in [Market Overview](MARKET_WORKSPACE.md). The fixtures use a temporary journal, simulated caches and local preview data. These tests cover concurrent setups, coexistence with Original, no reservations from replay, missing or stale data, exact post-reservation books, stops, targets, time exits, permission changes and dashboard isolation.

Set `QD_PROFILE_PAPER_ENTRIES=false` on the standalone paper worker to pause reservations and reject pending entries. Existing positions continue to receive protective management. Shadow replay and the chart layers continue independently. Restore the default to resume new paper reservations. A rollback must retain readers for the new strategy names. Keep the ledger-aware build until there are no open or pending positions and roll back the producer first. Older builds cannot safely process a session containing the new books. Preserve journal history and use the usual separate deployment approval.
