# Daily paper learning and rejected setup replay

The standalone Paper worker saves `paper_learning_review` after the regular-session close plus 15 minutes, including sessions with no fills. It catches up the latest three cash sessions at startup after verifying the shared watchlist. Paper permission authorizes review of saved paper decisions. History and ML permissions separately authorize prospective research recording and model evaluation.

The December 7 repair enables `history` and `ml` for the existing SPY, SPX and QQQ paper watchlist. The Paper worker's Render service must also set `QD_V3_ML=true` for the existing training diagnostics. Its forward shadow evaluator retains its existing local default. Optional paid feedback remains controlled independently by `QD_V3_OPENAI` and the ticker AI permission.

## What is saved

- `paper_cash_history`: complete historical regular-session cash bars, identified by ticker, session and original price provider. These bars are label-only inputs and never reconstruct missing historical features or revise a recorded entry decision.
- `paper_learning_review`: frozen setup geometry, the original score and blockers, target-before-stop outcomes, ambiguous and uncovered intervals, overlapping opportunity windows, feed health and explicit learning permissions.
- `paper_learning_health`: saved report status, including historical backfill failures that will be retried.
- `paper_futures_health`: a read-only after-close ES/MES check using the deployed decoder. Price availability and footprint permission are reported independently.
- Existing `v3_report`, `v3_training` and `v3_forward_shadow` records: prospective movement outcomes and chronological model diagnostics. Insufficient samples are reported as collecting observations, never as a trained or improved strategy.

Find the price replay in Paper Trading → Daily learning and Trade Plan → Movement Intelligence → Rejected setup replay. Exact menu nesting can depend on the selected ticker and detail view.

Outside regular hours, the KLI detail panel shows completed-session cash levels and the last valid cash-bar close, with the original provider, recorded minute count and next exchange opening. This read-only view can use historical bars when the live quote and freshness checks are intentionally unavailable. Same-session gamma and a complete closing premium window are timestamped as recorded context. No score, entry geometry, executable contract or new AI event is generated from that reference view. Existing live entry checks remain in the engine.

## Interpretation

The replay uses each recorded provider's own historical cash bars. It does not substitute ES prices for SPX, splice provider paths, invent missing footprint observations, or infer an option fill from a favorable underlying move. Touches inside the partial decision minute or in a bar spanning both barriers stay ambiguous. Setup evaluations overlap and are not independent trades. Option profitability is unverified without contemporaneous executable option quotes.

Historical prices cannot recover unrecorded intraday ML features. Model training and forward validation therefore need new prospectively recorded sessions; existing minimum sample requirements remain in force. No model or replay result promotes itself to entry rules, position sizing or risk limits.

## SPX data repair

Footprint requests and confirmation are disabled by default because this deployment has no footprint subscription. `QD_FOOTPRINT_ENABLED=true` is an explicit opt-in for a future entitled feed. This applies to stock and futures footprint, profile requests, the Early path and KLI. Missing footprint earns no evidence points. The Early path still requires three aligned premium bins, completed price structure, accelerating momentum, the existing score minimum, reward/risk and executable options. KLI uses its existing completed-price and flow confirmations; its opening exception can use completed price confirmation without footprint while retaining the existing score, momentum, participation, option and risk checks. These decisions carry a distinct no-footprint rule version.

Schwab's current integration exposes quotes and candles, with sampled futures CVD explicitly estimated. It does not supply the Webull footprint product. No Schwab estimate is relabeled as observed footprint. The thinkorswim Bookmap interface is separate from this API integration. Price requests remain independent of the optional footprint product.

Webull futures bars omit delay metadata in their documented response. When that field is missing, the decoder now requires an explicit zero-delay snapshot for the same exact futures contract with a current provider timestamp. Delayed or unverified snapshots fail closed. Futures prices remain available when the separate footprint subscription is denied. Observed footprint CVD stays unavailable in that case; sampled Schwab estimates retain their existing research-only role.

The cash-pair reader also waits through its existing bounded retry window for a pending latest-minute refresh instead of immediately accepting a lagging cache. It retains the existing strategy freshness gates and fallback behavior when the refresh cannot complete.

Futures contract discovery, bars, snapshots and footprint reads use the existing bounded background pacing, so consecutive calls respect the shared 1.05-second gap. Brief pacing pauses no longer make a multi-request futures refresh fail automatically. After-close probes retry transient failures instead of permanently caching them.

The KLI review stores undefined precision/recall as missing values rather than adding them as Counter counts. Failed post-close stages release only their own unfinished lease for retry. The repaired report stage uses a new lease namespace to recover sessions left blocked by the earlier crash; saved report IDs still prevent duplicate results.

Broker references: [Webull futures bars](https://developer.webull.com/apis/docs/reference/futures-historical-bars/), [futures snapshots](https://developer.webull.com/apis/docs/reference/futures-snapshot/) and [market data permissions FAQ](https://developer.webull.com/apis/docs/market-data-api/faq/).
