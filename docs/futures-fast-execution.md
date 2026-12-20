# MES/MNQ fast pending paper execution

## Behavior

The elected Render paper-worker process owns both the existing 15-second completed-bar/strategy cadence and a separate 250 ms pending-entry check. No broker order placement is implemented. MES and MNQ continue as independent paper strategy books. Options SPX/SPY/QQQ, Vanquish, Topstep and active strategy/risk/exit rules are unchanged. Existing stop/target exits remain on the 15-second scan cadence; the legacy scan also remains a safe fallback for exact paper entries.

The fast timer never sends four REST requests per second. A single-flight batched Schwab read-only `/quotes` request starts at most once per second, only while durable pending signals exist and entry time remains. No overlapping requests, no idle polling, no catch-up request burst. Slow network requests do not block the timer. Existing Schwab client's authentication and HTTP 429 cooldown remain in force. This is not a guarantee of 250 ms fresh quotes; provider timestamps, API RTT, cooldown, the quote-fetch cadence and DB delays may limit execution. A subsequent streaming-quote improvement would require verifying the provider's contract-specific two-sided price/size and timestamp semantics.

Per-symbol short commit locks serialize scan/fill writes; slow collection occurs outside locks and merges only scan-owned fields into the latest committed ledger. The existing process advisory lock is required before entry and save. On restart, the fast loop waits for a successful saved scan; quote timestamp must be strictly later than signal observation and all existing exact-active-contract, two-sided quote age/size/spread, price/risk, pending expiry (65 seconds), and session/cutoff gates apply. A stale or blocked completed-bar feed cannot authorize a fast fill. No journal writes on an idle timer or synthetic benchmarks to the production journal.

The paper entry record retains `filled_at` (actual quote timestamp), adds `paper_decided_at`, `signal_to_decision_ms`, `execution_path`, and `execution_quote_observed_at`. The Paper Entry Latency expander reports actual per-path decision times for new open and closed fills in the latest snapshot, excluding prior records without recorded decisions. These are not exchange/broker acknowledgement times or dashboard refresh timings. The 15-second Streamlit UI refresh is unchanged.

Rollback switch: `QD_FUTURES_FAST_EXECUTION=0` restores the original single 15-second scheduled future cycle. It does not change the paper-only permissions. Default is enabled for the same existing `QD_FUTURES_LAB`-authorized paper worker. For deployment verify active worker logs, the one elected owner, provider errors/cooldown and live saved decision timing on MES and MNQ before judging production performance.

## Offline reproducible benchmark

Run from the repo root `python -m scripts.benchmark_futures_pending`. Eight matched trials per path, alternating MES/MNQ. Signal was already durably pending; eight synthetic quote availability delays 50–1700 ms, simulated 80 ms request RTT. Uses real monotonic time, disposable SQLite journals, original 15s entry retry and actual fast loop. No live requests or external orders.

Run 2026-12-20 (seconds):

| Metric | Before | After |
| --- | ---: | ---: |
| Median decision | 15.081 | 1.252 |
| Maximum decision | 15.082 | 2.255 |
| Median persisted outcome observed | 15.086 | 1.266 |
| Successful trials | 8/8 | 8/8 |

Median reduction 91.7%. Timings are offline local synthetic workload, **not Schwab live latency**. Actual production comparison requires collecting fresh paper-only decisions in the open session. Rolling worker handoff test requires an independently configured disposable PostgreSQL DSN.

Regression: 141 passed, one skipped (dedicated PostgreSQL integration test); standalone futures checks run separately. The suite checks invalid/delayed/stale/contract/spread/size data, risk and expiry, deduplication, scan overlap, actual independent scheduling, bounded quote requests and idle behavior.

## Pre-deployment production baseline (read-only, 2026-12-20)

The saved worker decision ledger was queried without mutations. Matched one recorded pending and one filled decision per symbol/session/strategy/signal ID, measured actual decision timestamps (not feed time). Only uniquely matched, nonnegative pairs from PAPER_ONLY/real_trading=false were included.

| Symbol | Filled pairs | Distinct trade dates | Median | P95 | Worst |
| --- | ---: | ---: | ---: | ---: | ---: |
| MES | 161 | 1 | 16.0951 s | 62.9598 s | 64.1597 s |
| MNQ | 145 | 1 | 16.4030 s | 62.7978 s | 64.1950 s |

These are prior saved production decisions, not a controlled live experiment. At inspection, both latest December 18 books were closed, with no open or pending positions, and confirmed paper-only/real-trading-false. New post-deploy live fills are required to establish actual speedup; the offline before/after figures are separate.
