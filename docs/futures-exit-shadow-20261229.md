# Futures exit shadow v1 — frozen December 29, 2026

**Research only. No deployment, execution changes, live imports, settings changes, or new entries.**
Reference worker: 470c451166148012274ddc93a616d97ac2d3942a. The isolated module is based on current main for auditability and uses that reference's saved ledger schema. It does not reconcile or change diverged release branches. Run only after the CME/CMES trade date has closed and its archive is complete, outside the market data/execution path. No production writes, API calls or database connections.

## Fixed hypotheses (not optimized thresholds)

- **Trend structure**: aligned entry trend/expansion; after 1R favorable executable quote movement, use two completed minute swing bars with one tick buffer. Tighten only. Apply trail only on later observation.
- **Volatility structure**: same, except buffer max(one tick, 20% mean range of 10 contiguous completed minutes). Never widen initial stop.
- **Range protect**: entry range regime, after 0.75R favorable movement, study exiting after a 50% giveback.
- **Stagnation**: at/after 15 minutes, observed peak below 0.5R and current excursion no more than 0.1R. Especially sensitive to quote sampling.
- **Trend extension**: only actual incumbent 30-minute time exits, fresh aligned trend/expansion at decision and at least 0.5R unrealized gross; maintain original stop and target for up to 60 minutes from fill, bounded by existing five-minute session cutoff. No extension after stop, target or session cutoff.
- **Regime reversal**: later fresh opposing direction plus independently verified opposing footprint and explicit structure break. Direction alone, GEX, or sampled quote imbalance is insufficient.

Each variant is one counterfactual per already filled closed trade, not a new strategy book or simulated order sequence. Original stop/target override discretionary exit candidates. Early candidates require a later fresh quote strictly after trigger receipt and before actual incumbent exit. Original execution may close before the next archived sample. No alternative price is invented or interpolated. Extension uses real time exit as comparison anchor and only observes later quotes.

## Inputs and execution

Export read-only saved observations from the approved journal; keep raw private exports outside Git. Verify futures_lab/sessions.py CMES bounds for trade date and immutable worker/schema identity. Call:

    from research.futures_exit_shadow import report
    result = report(root, cme_trade_date, opened_utc, closed_utc,
                    saved_session_payload, saved_books,
                    bars=individually_received_bars,
                    contexts=individually_received_contexts,
                    as_of=verified_after_close_timestamp)

- Session payload is actual futures_lab_session_v1 with baseline trades and parity trades, mode PAPER_ONLY / real_trading false, independent positions and pending. Never import replay results. Reject unresolved/contradictory fill identity, impossible clocks, incorrect tick/stop/target/cost math, non-Schwab fills or wrong contracts.
- Saved books are futures_book_v1 payloads. Require exact quarterly contract, verified Schwab source, in-session receipt/exchange timestamps, <=5s quote age, <=4 ticks spread, tick alignment and sufficient size both sides. Conflicting book timestamps excluded. No fallback to another symbol/venue. An archived worker-validated book is not proof a hypothetical order would fill.
- Adapter accepts same-instrument immutable parity decisions with regime-selector.1 and verified native classification observed by decision. Baseline may be attributed contemporaneous same-instrument context; not evidence baseline used it. Never substitute later aggregate labels.
- Optional individual bars: contract, source, bar_at, observed_at, open, high, low, close. Exact-contract completed minute observations actually received at/before evaluation, not reconstructed receipts from final session bars.
- Optional contexts: contract, source="verified_worker_context", at, observed_at, bar_at, regime, direction; only from genuine saved and validated contemporaneous evidence. Reversal additionally needs structure_break, flow_direction, flow_at, flow_quality="verified_footprint" from actually classified footprint evidence. Do not mint fields from final summaries, sampled CVD, or cash proxies. Missing remains missing.
- Costs follow reference worker: MES $5/point, MNQ $2/point, quarter-point tick, 1 micro, $1.25 each side, $150 modeled entry-risk cap (includes one tick reserve). Side-specific bid/ask exit; extra adverse tick sensitivity separately reported. No changes to $300 per independent book daily guard. Independent books overlap.

## Interpretation and prospective report

Saved book archive interval is typically ~15s; worker can check at 250ms. Every alternative is a **sampled estimate**, even if successive saved receipts are within five seconds; the first qualifying fast book and intervening stop/target crossings may be missing. No observed trigger is not proof of no trigger. Uncovered data and unresolved positions are not zero P/L. Final saved bar history does not prove availability at each prior decision. Never infer an option or futures fill from cash moves.

Report paired actual vs sampled estimates and adverse-one-tick sensitivity separately by symbol, independent book, strategy, exit policy, regime and session. Include coverage and missing/invalid counts, actual exit reason, distinct signal-time count and independent session count. Matched coverage is a selected subgroup, not a portfolio-level result; show denominator and selection. Profit factor is undefined with no loss. No pooling overlapping books or promotion from retrospective estimates. Freeze discovery through Dec 29; evaluate later completed sessions prospectively, including negative results, independent-session stability, drawdown, concentration (remove best day/signal), and fee/tick sensitivity. Fresh path and held-out validation plus separate approval are required before protective-stop or active exit changes.

Run offline tests: python -m unittest discover -s tests -p test_futures_exit_shadow.py -v. No dashboard, worker, database or broker client needed.

## Initial discovery smoke (not an optimization result)
Two actual time-exit trades, selected as the earliest recorded time exit per ticker for the Dec 29 CME trade date, were checked against 238 MES and 264 MNQ archived book observations in their next 61 minutes and 34/23 saved selector decisions. Actual ledger price/cost math passed. The stagnation alternative produced the following sampled estimates:

| Root / baseline strategy | Actual net | Sampled stagnation net | Delta | Max receipt gap |
|---|---:|---:|---:|---:|
| MES VWAP reclaim/rejection | +$12.50 | -$8.75 | -$21.25 | 17.396s |
| MNQ Market structure breakout | -$19.00 | -$3.50 | +$15.50 | 16.416s |

This tiny mixed result is specifically not a recommendation for early timed exits. Neither trade had an aligned entry trend, so extension was inapplicable. Reversal lacked individual footprint/structure evidence. MNQ range protection had no observed trigger. The observed archive gaps preclude a verified counterfactual fill. Raw trade and quote exports were not committed. Local focused tests: 16 passed.
