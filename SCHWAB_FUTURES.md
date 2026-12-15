# SPX futures CVD

The SPX index has no executed share volume. During cash regular hours, a configured Schwab feed can request ES and MES together with its existing market-data credentials. On Market Overview, open **Price & large orders → Volume comparison** to select a proxy. The **Volume delta** panel shows the selected series. Movement Intelligence, the shared Trade Plan and qualified notification payload receive the same shadow reading. The desk continues to qualify trades using its existing tested inputs.

## What the provider supplies

The CVD panel uses the Market Data Production quotes endpoint, with symbols /ES and /MES and the quote and reference field groups. The worker warms these quotes between full scans. The existing in-process cache limits this endpoint to a combined request every three seconds while active. A display running in a different process may poll independently. The adapter requires a real-time FUTURE, a concrete active quarterly contract, recent exchange trade time, last size, cumulative volume and last price. Missing entitlements, delayed quotes, closed sessions or inadequate sampling leave the estimate unavailable.

The paper worker also uses its existing authorized Schwab futures stream. Level One updates can combine many executions. The stream does not establish the aggressor side of each trade. Actual availability for this brokerage account requires authorized market-hour observation. [Schwab Market Data Production](https://developer.schwab.com/products/trader-api--individual/details/specifications/Market%20Data%20Production) · [Schwab client streaming fields](https://schwab-py.readthedocs.io/en/latest/streaming.html)

## Worker fallback and diagnostics

The paper worker first checks the Webull ES/MES return. When unavailable, two completed Schwab chart bars for the same active contract can establish the return. Each bar must have positive volume and must be received by the scan cutoff. The latest trade must be in the current minute and at most 12 seconds old. An eligible sampled futures return remains the final fallback. All of these returns are comparison data only. Cash price, triggers, levels and fills still require a verified cash source.

For estimated CVD, the worker prefers qualified Level One samples and falls back to the pinned REST snapshot. It never combines the two transports. A Level One update needs a current trade time, a volume counter and a valid last size in that update to sign a print. Unclassified increments still count in the coverage denominator. Chart bar volume alone cannot establish the trade side. The public app uses its own REST feed for the live chart and shows the worker's separate data sources and times in **Paper worker status**. No extra socket opens.

An explicit Webull futures HTTP 403 pauses automatic retries for that root and session for 15 minutes. Cash, options and Schwab continue independently. The worker records the failed endpoint when known. The daily report separates the after-close Webull probe from counts of Schwab peer-price, sampled CVD and profile observations recorded during that session. The probe cannot establish whether a footprint subscription exists when footprint is disabled.

## How the estimate works

- Sample the latest trade size once when its exchange timestamp and the cumulative-volume counter advance. Sign it using the previous uncrossed bid/ask, both observed before the trade and at most five seconds old. When that test is inconclusive, use a change from the previous sampled trade price. Leave an unchanged ambiguous price unclassified.
- Conflation hides intervening trades. Only the last captured size contributes signed contracts. The denominator for coverage is the change in total contract volume across observed within-minute intervals. Gaps crossing a minute boundary cannot be allocated. Coverage describes those measured intervals, not the fraction of the entire exchange tape.
- Require at least three classified samples, two percent classified coverage, observations within twelve seconds of each end of the minute, fresh exchange timestamps and a matching completed SPX minute. These research thresholds are engineering defaults. Gaps, contract changes, active-session changes, counter resets and missing entitlement reset the affected leg. ES can warm up independently of MES.
- The ES and MES pressure values divide each leg's classified signed volume by its own classified volume. Combine the two ratios equally for the research baseline only when contract months and closed minutes match. Add the per-minute ratios across contiguous matched observations for composite CVD. ES is the primary reading; MES gives a second view. Per-leg signed contracts, velocity, acceleration, recent direction persistence, sampled price/flow divergence, and possible absorption/reversal remain separately labeled. This is a heuristic description of measured data.
- The $50 ES and $5 MES multipliers enter each leg's separate classified notional diagnostic. A raw contract sum would give the micro contract the wrong economic weight. CME's customary lead month can change before the nearest contract expires. Use the actual provider-reported active contract, and reset continuity at a roll. [CME contract multipliers](https://www.cmegroup.com/markets/equities/sp-500-and-nasdaq-100-futures.html) · [CME roll dates](https://www.cmegroup.com/trading/equity-index/rolldates.html)
- Quote-based trade classification has known timestamp and inside-spread ambiguities. This implementation uses explicit side inference and exposes coverage. It cannot reconstruct unobserved aggressor flow. [Lee and Ready, Inferring Trade Direction from Intraday Data](https://doi.org/10.1111/j.1540-6261.1991.tb02683.x)

## Validation

With live V3 recording enabled, the daily research report compares the same eligible SPX decision timestamps and subsequent price-barrier outcomes for ES, MES, composite and the existing Webull footprint method. It separately counts availability, common origins, directional calls and correct calls. Duplicate option scopes should be evaluated separately in research; overlapping scans do not represent independent trades. The measurements begin with detector build 3.0-shadow.3. A fresh installation has no validated weights, accuracy or economic edge. The observed Webull footprint continues to be the separate input for existing trade qualification and paper fills.

## SPX paper volume profile fallback

All four SPX profile setups look for synchronized Webull ES or MES bars first.
The active paper worker also warms a read-only Schwab stream during the cash
session while SPX has both monitoring and paper permission. It requests only
/ES and /MES Level One and chart data. It uses the existing Schwab credentials
and does not require the desktop extension. No Streamlit tab opens a socket.

If Webull has no qualified window, the worker tries these sources in order.

1. Completed Schwab one-minute chart bars with a current Level One trade and
   a verified real-time contract that was active before the first bar.
2. Observed Level One cumulative-volume increments within each minute.
3. Samples from the combined Schwab REST quote cache also used by the CVD panel.

The worker requires ten consecutive completed minutes on one leg and one
contract. Each sampled minute needs at least six distinct trade timestamps
and positive observed volume. Increments spanning a minute boundary are
excluded. Sampling can miss price extremes. All price-level allocations from
minute bars are estimates. CVD direction is never inferred from unsigned
volume to approve these entries.

A roll, delayed feed, time reversal, counter reset, restart or gap over
12 seconds in trade observations requires fresh coverage. The last two
minutes test the earlier frozen levels. The strategy uses the futures minus
SPX basis at the freeze. Partial windows cannot replace full historical
sessions. Trade Plan shows the worker's source, coverage or reason for
waiting. Overview has its own cache and may warm separately.

## Operational checks

- Look for the Level One subscription acknowledgement in the paper worker log.
  Then check Trade Plan for a qualified window and the actual ES or MES month.
  A successful login alone does not verify market data access.
- A reported duplicate login or session conflict pauses this stream for the
  rest of the session. Other disconnects use a bounded retry delay. If the
  desktop extension loses access, set `QD_SCHWAB_FUTURES_STREAM=false` on
  the paper worker and restart it. This retains Webull and REST fallback.
  Streaming defaults to enabled for an authorized, configured paper worker.
- No real orders or account activity subscriptions are involved.
