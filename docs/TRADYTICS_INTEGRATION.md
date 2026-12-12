# Tradytics reliability and research preview

This branch starts at `c43629f` (paper strategy-only release, PR #59). Production rollout, new vendor reads and retention are separate decisions. No migration to the paper ledger, new AI call, strategy book, entry threshold or real-money route is required.

## What changes on installation

| Priority | Function | Boundary |
|---|---|---|
| P0 | Remove the retired stock quote, bar, option-chain and individual dark-print routes. Keep broker data, explicit unavailable states and completed five-minute dark-flow aggregates. | An aggregate cannot identify a print. An index reference cannot price an option. |
| P0 | Check dealer and netflow scope, provenance, completed bins, model time, receipt time and the decision cutoff. Reserve separate queue space for current flow. | Missing, delayed and opposing evidence remain distinct. An opening diagnostic cannot authorize entry. |
| P0 | Preserve eligible as-of GET READY evidence during cache replacement. Retain near-money rejection counts and append paper reservation, first checked book, first qualifying book and terminal events. | A ready quote never substitutes for a new fill quote. Bounded samples disclose omitted records. Existing history is unchanged. |
| P1 | Optional shared cache, priority scheduling, SPX strike observations, parity checks and exports. | Disabled until configured. Data belongs to one authorized account. |
| P2 | [Offline five-minute movement replay](TRADYTICS_SHADOW.md) and separate REST versus stream measurement. | No alert, model promotion or trading input. |
| P3 | [Advisory views and restricted MCP inspection](../TRADYTICS_ADVISORY.md) and [TradingView preview](../tradingview_extension/README.md). | Optional. Cached headlines and the vendor fund book are context only. |

The standalone worker still selects from eligible broker contracts and checks a post-reservation book. See [paper evidence](../PAPER_TRADING_SETUP.md). The opening comparison explains which gates remain if flow is absent, without synthesizing confidence or bypassing opposing flow. Target-room AI, A/B/C comparison entries and the shared model budget keep their prior state.

## Private setup after approval

1. Use one dedicated PostgreSQL database via `TRADYTICS_CACHE_DSN`, or a private local SQLite file via `TRADYTICS_CACHE_PATH`. Set exactly one. Supply `TRADYTICS_CACHE_NAMESPACE` as an opaque 8 to 128 character identifier. Use one namespace per key and change it on key rotation. Keep the trading journal and cache separate. The namespace is not an access control. Restrict database and UI access to authorized viewers.
2. On that database only, `python tradytics_collector.py init` creates `qd_td_budget`, `qd_td_cache`, `qd_td_samples` and the history index. Use runtime environment variables. Never put credentials in arguments, exports, browser code or Git.
3. Give the private collector its existing `TRADYTICS_API_KEY`. Set `TRADYTICS_SHARE_REQUESTS=1` only on approved dashboard and worker processes using the same key, namespace and writable cache. Direct mode remains the default. A shared lookup failure cannot start an unaccounted network fallback. The client retains local limits. Unshared clients, MCP and streaming have separate accounting.
4. Optional dashboard research requires `TRADYTICS_RESEARCH_ENABLED=1` and the initialized cache. View-only access needs only reads. Dashboard panels do not issue research network requests. Do not expose private data through a public dashboard.
5. Optional TradingView cache mode uses `python tradytics_bridge.py` on the browser computer with read-only cache access. Set a separate random `TRADYTICS_BRIDGE_TOKEN` with at least 32 non-whitespace ASCII characters. The bridge binds to 127.0.0.1 on port 8767. It cannot request a refresh. Keep the existing Schwab recorder. An optional `QD_VERIFIED_QUOTE_FILE` must satisfy the [quote format](../tradingview_extension/README.md). Unpriced prints use a time-only lane.

### Online checks require authorization

The following commands describe independent options. None runs during application startup. Run the probe first and stop on unexpected scope, cost, timing or schema. Do not schedule a stream or MCP command by default.

| Command following `python tradytics_collector.py` | Purpose |
|---|---|
| `probe --online` | Up to eight reads for stream and file catalogs, SPX fast strikes and standard gamma, SPY dark flow, market digest, movers and fund. Inspect status, fields, count, wall time, HTTP time, receipt and remaining quota. Distinguish shared hits from new requests. |
| `collect --online --once` | Run one due pass inside the regular session. |
| `collect --online --compare --advisory` | Run the schedule with paired standard SPX gamma and optional advisory views. Omit either flag to remove that group. |
| `stream --online` | Independently observe the SPX dealer stream during the current session. Only explicitly identified same-day strike frames can enter the comparison. Record unmatched frames as such. Reconnect with the last observed sequence. Verify actual permissions and replay support before relying on it. |

The scheduler uses the exchange calendar including holidays and early closes. These are **scheduled lookups** in a 390-minute regular session, calculated by stepping through the actual schedule in 30-second increments.

| Data | Lookups |
|---|---:|
| SPX, SPY and QQQ one-minute and five-minute flow timelines | 1,404 |
| SPX fast gamma every 30 seconds | 780 |
| ETF gamma and dark levels every five minutes | 312 |
| Three bounded flow samples every 30 seconds | 2,340 |
| Base total | 4,836 |
| Optional SPX comparison | 780 |
| Optional market, movers and fund views | 46 |
| All REST schedule options | 5,662 |

That is 11.3% of a 50,000-call planning allowance before reuse. It is not a subscription guarantee. Cache hits, delayed polls and cooldowns can reduce network reads. Other clients, probes, extra pages, retries and account activity can add usage. Check actual response headers and vendor terms. The shared limiter preserves minute capacity for new timelines and uses the existing daily reserve. There is no new paid model invocation. Additional storage, compute and vendor entitlement costs depend on the account.

## Evidence and replay

For approved exports, set one of `QD_REPLAY_DSN` or `QD_REPLAY_PATH` to a read-only journal and provide read access to the separate collector cache. Choose a new private directory outside the checkout on an approved disk or mounted archive. The export refuses open sessions and existing destination directories.

```sh
python tradytics_collector.py export --day 2026-12-11 --directory /private/review-20261211
python tradytics_shadow.py /private/review-20261211/scans.jsonl --gamma /private/review-20261211/gamma.jsonl --details
```

The export reads saved V3 observations and cash history, plus independently collected gamma samples. The manifest includes SHA-256 hashes, row counts, response statuses, HTTP p50/p95/p99 and comparable REST run counts. It does not export a complete broker tape. Never infer a missing book from a cash candle. Keep all files private and apply an approved retention period. There is no automatic archive purge. The explicit `purge --retain-days N` command affects only the named cache's old samples and inactive entries and requires separate retention approval.

### December 8–11, 2026 retrospective

The replay used 4,174 stored scans and 20 cash archives. There were 3,823 eligible observations. Overlapping five-minute cash windows are dependent.

| Warning rule | Correct / warnings | Precision | Recall |
|---|---:|---:|---:|
| Saved ignition or expansion | 220 / 560 | 39.3% | 8.4% |
| Add pressure with aligned flow acceleration | 340 / 882 | 38.5% | 12.9% |

Of 322 extra warnings, 120 touched the predicted side first, 112 the opposite side and 90 neither side. Among 11 paired hits, four warnings came earlier and seven later. Three independently observed five-minute moves of at least 20 basis points had no baseline warning in their five minutes. QQQ rose 21.01 bp at 9:50 a.m. ET on December 9. QQQ fell 25.86 bp at 11:40 a.m. ET and SPX fell 20.44 bp at 1:10 p.m. ET on December 10. Only the first had an aligned pressure warning, nine seconds before the end of the window.

There were no matched fast gamma, stream or CVD records to establish their incremental value. The sample does not establish executable option fills, improved profitability or a consistent timing advantage. Do not promote the extra warnings. Freeze each comparison before collecting new sessions. Track data quality across at least 20 complete sessions and extend for sparse strategies. Compare by session, instrument, family, regime and time using an untouched holdout. Verify exact contracts, venue, spread, sizes, eligibility, post-reservation ask, exit bid, fees and slippage before computing net option results.

## Verification and rollback

Run `python -m pytest -q` in an isolated test environment. Use only temporary databases for `QUANT_DESK_TEST_PG_DSN` and `SCHWAB_TEST_PG_DSN`. The optional MCP transport test needs its SDK. Run all four offline Node suites in the extension folder. Synthetic successful fills verify the existing paper path for SPX KLI, SPY Original and QQQ Early when Webull lacks size and Schwab has a qualifying book for the same contract. The wide-spread case ends skipped. No test establishes a real historical fill.

For rollback stop the optional collector, stream and bridge. Disable sharing and research flags and restore the previous extension folder. Retain the archive and existing journal. If the core changes require reversal, restore the prior approved revision under a separate deployment approval and verify paper worker handoff, open positions and grants. The earlier release still contains retired vendor routes.

Provider references include [fast strikes](https://tradytics.com/docs/options-positioning/options-exposure-0dte), [streaming](https://tradytics.com/docs/streaming), [dark flow](https://tradytics.com/docs/darkpool/darkpool-flow) and [MCP](https://tradytics.com/docs/mcp).
