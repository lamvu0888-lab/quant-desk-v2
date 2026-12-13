# Volume profile and market structure

This is a fourth, independent research study for SPY, QQQ and SPX. It observes the same regular session as Original, Early and Key Level Intelligence (KLI). It cannot submit candidates, reserve contracts, send alerts, create positions or change another strategy's score. It uses existing observations and cached data. The dashboard overlays do not enable or disable recording.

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

## Session review

Open the paper dashboard, choose the session and ticker and expand **Session decisions and volume-profile research → Volume profile & market structure · Shadow only**. Compare the signal with the same scan's three recorded decisions. Absence of a comparable stage leaves the match incomplete. A missing same-side flag is a research observation.

The monitor needs its existing paper grant and current watchlist. It captures research after the existing strategies run, including when none has a setup. The data lives only inside immutable paper scan events. The latest status omits the cache sample. Earlier sessions cannot be reconstructed from a bounded status view. The study rejects preview data, wrong symbols, stale grants and mismatched cash clocks. It never initiates a provider request.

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

Run `python -m pytest -q tests/test_profile*.py tests/test_market_board.py tests/test_paper_session_evidence.py` and the offline browser checks in [Market Overview](MARKET_WORKSPACE.md). The fixtures use a temporary journal, simulated caches and local preview data. Verify scan grants, no reservations, frozen inputs, exact book identity, costs and missing evidence before interpreting results.

Turn off the six chart layers to reset the display. To remove the study completely, revert the feature commit on a review branch and follow the normal deployment approval process. No schema migration or production settings change is required. Existing scan records remain readable and no history needs to be deleted.
