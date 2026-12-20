# MES/MNQ time-of-day evidence

## Navigation

- Public Paper Trading → MES or MNQ → **Performance by Time**.
- Quant Desk → Labs → AI learning → Review → **Time-of-Day Learning** (Live mode reads the saved journal; it does not start a worker).
- Select MES, MNQ or Both and an ending CME trade date. Last 5/20 sessions include missing scheduled dates; All available history covers the first through last saved scope for the selected symbols.

## Semantics and source contract

Only `futures_lab_session_v1` worker paper snapshots and `futures_book_v1` stored quote evidence are read. Replay, options, synthetic backtests and current market quotes are not admitted. Connections for the new Learning panel use PostgreSQL read-only transactions or SQLite URI read-only mode. No journal initialization, scanning, backfill or strategy/risk change belongs to this feature.

One common calculation uses actual `filled_at` converted from a timezone-aware instant to America/New_York, fixed clock-aligned [start,end) 60/30-minute windows, and the existing CMES calendar for ending trade dates and break/holiday/early-close/DST rules. A Sunday evening fill belongs to Monday's session. The full closed net result belongs to the entry bin, even if the exit is on a different calendar date. A separate table groups actual ET exit calendar dates. Current open marks are separate and may be unavailable.

Worker engines inspected: `f7f655c5f6521e8095b8f062868ced713387a38d` (cash-session `futures-paper.1`) and `d1442fc1de2400c9fdae7e6269323872bf87673e` (Globex `futures-paper.1-globex.1`). Both record one contract, $5/point MES, $2/point MNQ, .25 point tick, $1.25 per side, exact observed Schwab bid/ask (spread embedded, no additional replay slippage). Net is audited against saved prices and fees in cents; unsupported models, invalid contract/provenance/quantity/timestamps, conflicting fills, or inconsistent P/L are withheld, not reconstructed. Older records may lack a saved signal ID; a derived audit identifier is labeled as such. Exact duplicate saved fills are removed within symbol/session/strategy/signal/fill; different strategy books and their overlapping fills remain independent. The reconciliation explains differences from raw ledger sums.

## Coverage and evidence

A verified window requires an observed closed reconciled snapshot and saved authoritative completed-bar and quote evidence for each scheduled minute. A missing or malformed quote, incomplete snapshot, or cash-only evidence cannot prove full Globex coverage. A valid observed closed trade still contributes its known P/L in a Partial window, but missing or partial windows without verified closes are not zero. Unscheduled minutes are not opportunities. The worker may not persist every observed quote; historical coverage may remain Partial indefinitely. This feature deliberately does not change capture. Rankings omit windows with no audited closed trades; ties follow fixed clock order.

Research compares observed outcomes by symbol, strategy and fixed 30-minute window. Session and distinct recorded signal-time counts, concentration in positive contributions by day/signal/trade, worst observed session, and sensitivity to removal of the biggest winning unit are descriptive. Shared signal times are clustered across independent strategies within the symbol and session. Missing signal times block signal-removal evidence. Display thresholds of 30 closed trades, 10 distinct ending sessions, and 10 distinct signal times mean evidence remains insufficient below these counts; crossing a threshold is not validation. Chronological separation uses the first 70% of scheduled dates for development and last 30% held out, requiring at least 10/5 distinct observed trade sessions and 30/10 trades per symbol respectively. Development ranks windows; the held-out result evaluates those same fixed windows. Multiple testing, incomplete observation and shared trades still require existing project validation review. No time filter or model promotion is automatic.

## Verification

Run `python -m pytest -q tests/test_futures_time_performance.py` with project requirements. Fixture tests cover both app routes and saved-journal contract, not live production evidence. Production reconciliation/coverage and deployment must be independently verified before merge. No trading order or change in worker behavior is part of the feature.
