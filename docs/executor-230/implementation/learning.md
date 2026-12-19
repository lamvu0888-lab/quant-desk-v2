# Executor diagnostics in Quant Desk research

Executor 2.3.0 supports an explicit offline handoff to the existing Execution Lab research store. Use it to diagnose delays or repeated failures. It neither changes strategy rankings nor trains a model on demo events.

## Import a report

Save a diagnostic export in Executor. In a local Quant Desk checkout with the project dependencies, use the project's Python environment and substitute the path to the saved file.

```powershell
.\.executor\Scripts\python.exe -m execution_lab.executor_learning .\reads.json
.\.executor\Scripts\python.exe -m execution_lab.executor_learning .\reads.json --journal .\executor-research.sqlite3
```

The first command prints aggregate results without creating a database. The second writes the report to a dedicated local SQLite file. Choose a fresh filename on a local disk. The importer rejects a database with a different application ID, denies symlinks at the requested file path, sets the DSN explicitly to an empty string and ignores the production journal environment. No browser data is uploaded. Delete that dedicated file and the exported JSON separately to remove both copies.

The accepted format is `qd-workflow-1` version `2.3.0`. The input is limited to 2 MB and 5,000 rows. Every row is checked before opening the output. Only fixed classifications, duplicate counts, outcome flags and bounded Unix millisecond timestamps are accepted. Never include IDs, raw labels, account details, quotes, order terms, page content, URLs, secrets or free text. Null optional values indicate missing information.

## How Quant Desk reads the results

The importer reuses `research_journal.Journal`, `backtest_lab.store.migrate/save/fetch` and `execution_lab.research.distribution`. Snapshots use the existing `qd_lab_v1` table under a separate kind, `executor_workflow_v1`. Grouping uses Eastern date, demo or paper source and platform. Unclaimed paper arrivals have their own unassigned group. Only summaries are stored. Reimporting the same aggregate snapshot in a different row order is idempotent. When exports overlap, compare one snapshot at a time. Never add their totals because the export intentionally omits signal IDs.

A local research consumer can read that kind directly from a dedicated journal.

```python
from backtest_lab.store import fetch
from execution_lab.executor_learning import KIND
from research_journal import Journal

journal = Journal(path="executor-research.sqlite3", dsn="", initialize=False)
for item in fetch(journal, KIND, symbol="PAPER/VANQUISH", limit=10):
    print(item["day"], item["body"]["recommendation"])
```

The CLI recommends review based on evidence such as repeated selector failures, changed layouts, expiry, price discrepancies, duplicate deliveries and slow search or transport intervals. One second at P95 is a diagnostic prompt for search or gateway review only. Recommendations are local, deterministic and advisory. No automated rule, selector or permission change follows. Test any proposed revision separately before explicitly adopting it.

Each latency distribution counts only observed nonnegative timestamp pairs. Its statistics use the existing nearest-rank P95 convention. Missing endpoints give no sample. Negative intervals are counted separately for clock or event-order review. The match denominator includes first matches and mismatches. The failure denominator requires an explicit failure flag. Selector recovery uses recovered rows plus unresolved selector failures, counting each once. A zero denominator yields an unknown rate. Site observation time cannot establish exchange freshness, and a confirmed timestamp requires independent, authorized evidence.

## What the earlier delay can establish

The original approximately 7.3-second cohort and its exact timing endpoints are unavailable in these diagnostics. There are no comparable post-update signed-in observations in this review. The [December 17 ledger chronology](../../reviews/2026-12-17.md) contains 12 filled paper entries with times displayed to whole seconds. Subtracting those displayed times gives approximately 7.83 seconds on average from queue to paper fill, a 7.5-second median and a 5–13 second range. The mean splits into about 2.75 seconds waiting for the first check and 5.08 seconds from first check to fill. These pre-update events cannot establish the new extension's performance.

- [Paper entry](../../../paper_engine.py) computes `entry_latency_ms` from the originating alert to the paper fill. [Mirror projection](../../../execution_lab/feed.py) creates its entry signal at that fill. Only paper entries with both timestamps contribute to `paper_origin_to_open`. Exit signals use a different clock and are excluded from that metric.
- [Gateway](../../../execution_lab/gateway.py) reads the paper journal, then waits one second before reading again. The observed delay also depends on query time and scheduling. The gateway stamps `_sent` before committing the log and sending state, so gateway-to-arrival includes persistence and transport. The current evidence cannot separate those components.
- The browser's arrival, workflow start, search, quote observation and match provide downstream intervals. A completed paper entry can precede every one of them. Missing ticket preparation, verification or confirmation remains unmeasured. No result is treated as a broker fill.

## Verification

Run `python -m pytest -q tests/test_executor_learning.py` in the same checkout. The local tests use synthetic timestamps and disposable journals. They cover aggregation, isolation from production settings, malformed exports, clock reversals, missing fields, duplicate imports, redacted errors and incompatible output files. A production model ingestion or live trading session is outside this local import path.
