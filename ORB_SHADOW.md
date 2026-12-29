# Cash-open ORB shadow

This module records research observations only. It leaves the shared 22-bar evaluator, parity gates, option selection, orders, pending entries, alerts and risk settings unchanged. Enable the diagnostic hooks with QD_ORB_SHADOW=1 on a worker containing this change. Unset it to disable. Cash requires history permission and an active scan. Futures require a verified feed and a cash open. Missing scans are not backfilled into the live journal. Each symbol and minute has one deterministic observation key in qd25_observation under orb_shadow_v1. This is signal evidence only, not a position ledger.

## Timing and hypotheses

Minute 1 ends at 09:31 New York. Each variant evaluates full, consecutive, closed one-minute bars starting at the regular cash open through minute 75. Opening highs and lows are frozen after 5, 15 or 30 bars. Require a fresh close across the boundary with directional candle body. Legacy22 is a timing control for the 15-minute rule, not the full production stack. Earliest decisions are 09:36, 09:46 and 10:01 versus 09:52 for the control.

The other variants use the 15-minute range independently.

- Retest requires the very next candle to touch the broken edge and close outside in the breakout direction.
- Failed requires the next candle to reverse back inside. Trade in the reversal direction.
- VWAP requires the close on the breakout side of the session volume-weighted typical price.
- Volume requires 1.5 times the previous ten-bar mean.
- CVD requires the last three signed one-minute deltas to sum in the breakout direction. No unsigned substitutions.
- GEX tests negative modeled exposure as an expansion hypothesis. Use SPX for MES and QQQ for MNQ, never transfer cash levels. Require a recorded reading available by the close, no older than 90 seconds. A separate archive-only 180-second sensitivity measures slower coverage.

## Reproduction

Replace DAY in both orb_bars.sql and orb_gamma.sql with a verified ISO session date and run read-only. Supply JSON keyed by date with rows and gamma arrays containing the respective query results. Use only authorized archives. Check for conflicting revisions before running. The cash archive is label-only and may contain corrections. Webull is preferred for ETFs, Schwab for SPX. Futures timestamps label closes and cash timestamps label opens.

Run python orb_shadow.py input.json in an empty output directory using the script path. The script writes summary.csv and trades.csv. Reject incomplete 105-minute windows and report exclusions. Compare observed journal signals separately from historical opportunities. No data is different from no trigger. Covered minutes count eligible evaluations, including non-breakouts. Simultaneous variants are independent experiments. Do not total them as portfolio returns.

Enter on the next bar open with one tick adverse each way. Use 0.01 underlying points for cash and 0.25 for micros plus $2.50 round trip per micro. Skip gaps through the stop. Stop beyond the last two bars by 20% of up to ten prior ranges, at least a tick. Target 1.8 initial risk rounded outward. Stop first on ambiguous bars, gap stops at open, timeout after 30 bars. One position per symbol and variant at a time. Net R divides modeled result by entry-to-stop distance. Profit factor uses positive R divided by absolute negative R and is undefined without losses. Drawdown uses cumulative realized R. Cash results exclude option prices, Greeks, spreads and premium stops. No broker or actual option fill inference.

Run python -m unittest discover -s tests -p test_orb_shadow.py for isolated checks.
