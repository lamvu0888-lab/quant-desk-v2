# Quant Desk 3.0.0-rc3

[Volume profile and market structure](docs/PROFILE_STRUCTURE.md) describes the optional intraday overlays and four independent options paper books plus shadow replay for SPY, QQQ and SPX/SPXW.

[Market Overview](docs/MARKET_WORKSPACE.md) puts Price & large orders and 0DTE gamma alongside key levels, volume delta and session changes. A later gamma expiry is labeled with its actual date and days to expiry. Select a level or trade to mark it on the chart. Trade Plan compares listed options for SPY, QQQ and SPX, explains a selection or why the comparison failed, and can open the exact series in Options Contract Intelligence. Read the [Windows installation and rollback guide](V3_GUIDE.md) and [RC3 research and limitations](V3_INTEGRATED_RESEARCH.md).

- **Range reversals** watch for a confirmed bounce at support or rejection at resistance after a sideways hour. Trade Plan shows the range, midpoint, evidence and reasons to wait. Confirmed entries use the existing Discord worker. [Read the entry rules](learn_workflows.md#range-reversals)
- **EMA 9/21 trend alerts** use two consecutive completed 3-minute closes. They run on current price candles and include a pullback cue in Discord. Trade Plan uses EMA 9/21 for 5-minute bias and 3-minute and 1-minute timing, along with its flow and risk checks.
- **Auto** tries an authorized Schwab feed first for cash SPX, then Webull. SPY and QQQ use Webull first, then Schwab. Data Health shows the selected provider and timestamps. [Connect a Schwab app](SCHWAB_SPX_SETUP.md)
- **Price & large orders** shows completed candles and large option prints. The 5m chart opens by default. Tap the arrow beside the chart title to edit order filters, overlays, optional EMA 9/21 and chart style. Choose **Apply** to update the chart and table. Tap a bubble for trade details. Use the arrow next to **Bubbles** to adjust density or filter calls and puts. For SPX, the chart filters include **Volume comparison** for the volume delta panel. Choose SPY, ES, MES or Off.

- The main price chart shows a gold marker for a qualifying quote. Its footer shows the source and timestamp. The Movement Intelligence header shows the selected quote, clock and source. On supported Webull symbols the regular-session dashboard targets a two-second quote poll by default. An existing `QUOTE_REFRESH_SECONDS` setting overrides the default. The shared budget and provider cooldowns still apply.
- **Movement Intelligence** combines the V3 lifecycle, seven evidence checks, price levels and the current Trade Plan decision. Open the chart below the checks to compare completed candles and recorded movement states.
- **Options Contract Intelligence** combines a listed contract and a target time with an ask-based pricing scenario. Inspect the assumptions and any missing inputs before interpreting a modeled return.
- [Install and review V3](V3_GUIDE.md) · [Validation and limitations](V3_ACCEPTANCE.md)

Quant Desk can use Schwab for SPX, Webull for index, stock, ETF and option quotes, and Tradytics for index references, options flow and modeled dealer exposure. Open any covered ticker in the command bar. The quick buttons open SPY, SPX and QQQ. The dashboard and Discord worker run in analysis and paper mode.

- [Read the earlier Movement Detector rules](V2_6_RELEASE.md)
- [Deploy to your existing GitHub, Streamlit and Render services](V2_5_DEPLOYMENT.md)
- [Read the decision rules, model assumptions and limitations](V2_5_METHODS.md)
- [See what changed](CHANGELOG.md) and [review verification](VALIDATION.md).

## Tradytics reliability preview

See the [integration guide](docs/TRADYTICS_INTEGRATION.md) for broker and flow evidence, optional shared caching, the historical movement comparison, opt-in research tools and rollback.

## Start on Windows

1. Extract the full ZIP to a new folder. Install Python 3.12 if needed.
2. Double-click **START_QUANT_DASHBOARD.cmd**. It creates a local environment, installs dependencies on first run, and starts the dashboard at **http://localhost:8501**.
3. Open the newly created `.env` next to the launcher and set your existing `TRADYTICS_API_KEY`, `WEBULL_APP_KEY` and `WEBULL_APP_SECRET`. Save it and restart the launcher. Enable the Tradytics scopes for the feeds you use.

The first launch opens the labeled Preview workspace when no keys are configured. Preview includes illustrative values for each page so you can learn the controls. Select **Live** to use your configured feed. The application runs locally and keeps the key in its server process.

On Mac or Linux, run `bash start_dashboard.sh`. Python 3.11+ is required. The dashboard listens on localhost. Stop an older dashboard if port 8501 is occupied.

## Update your existing Streamlit app

Use the V3 review branch and PowerShell steps in the [installation guide](V3_GUIDE.md). The Streamlit entry point is `terminal.py`. Render runs `python discord_monitor.py --interval 30` as a background worker.

## Workspace

| Workspace | What to look for |
| --- | --- |
| Market Overview | Current direction, entry timing, nearby levels, price, options flow and CVD. |
| Movement Intelligence | Movement lifecycle, supporting and conflicting evidence, triggers, invalidation and synchronized charts. |
| Trade Plan | Entry qualification, blockers, targets, protection, active setups and alert journal. |
| Options Contract Intelligence | Choose a listed strike and expiration, set a target and compare premiums and Greeks under the same scenario. |
| Dealer Positioning | Review modeled exposure by strike and expiration, scenarios and sensitive levels. |
| Monte Carlo | Explore fill, target and stop odds, price paths and modeled P&L. |
| AI Learning | Compare recorded V2 and V3 detection, outcome coverage and research candidates. |
| Data Health | Check provider status, timestamps, entitlements and delays. |
| Learn | Read chart guides and day-trade, swing-trade and LEAPS workflows. |

**Research tools** in the sidebar opens Flow & Bubbles, Money Map, IV Decision Center, Dark Pool, Signals, Scanner, TradingView and the dealer heat map. The existing Paper Trading Dashboard continues to use its own Streamlit entry point.

Click **?** beside a title for a quick explanation. Click outside or press Esc to close it. **Learn** has examples. Preview downloads carry a demo label.

## Exact DTE

Options Contract Intelligence selects from its own list of available expirations. On the other workspaces the sidebar offers **All DTE**, **Nearest listed**, **0 DTE**, **Listed expiration** and **Enter exact DTE**. Nearest listed uses 0 DTE when listed and otherwise uses the next listed date. It is the default for a new browser session with both feeds configured. DTE means calendar days from the displayed session. Historical flow and tape use the selected session as their date reference.

The tape, option chain and exposure model query the exact date. Tradytics uses a maximum DTE filter for the aggregate timeline. The maximum DTE total already covers one expiration when the current listing verifies it as the first date. For other exact values above zero, Quant Desk subtracts adjacent DTE totals for matching completed intervals. The chart skips intervals that cannot be matched. Market-wide leader and sector tiles, scanner rankings, and daily exposure history use the provider's all-DTE datasets.

## TradingView levels

1. Choose a ticker and expiry. Open **Research tools → TradingView** in the sidebar.
2. Select your layers and click **Generate level snapshot**.
3. Copy the code into **Pine Editor** on the same ticker in TradingView, then save it and choose **Add to chart**.

The lines extend forward from the export time. Generate a new snapshot after levels change. Pine uses the values embedded by Quant Desk, so the exported script contains level values and no API credentials. SPX has no dark-pool share levels. Open SPY or another ETF to export its own levels.

## Reading the setup and CVD

Footprint is disabled by default (`QD_FOOTPRINT_ENABLED=false`). Quant Desk skips stock and futures footprint requests and does not require that product for Early or KLI confirmation. Price structure, available premium flow, momentum, the existing score minimum, executable option quotes and risk checks still apply. Missing footprint earns no evidence points. Schwab's sampled CVD remains labeled as an estimate. Enable footprint only when an appropriate data entitlement is available.

The price regime measures recent five-minute price swings. It can read Compressing, Normal or Expanding. The Entry Command Center checks the five-minute EMA 9/21 trend and signed options flow, then uses completed one- and three-minute candles for timing. A pullback looks for a test of the EMA area followed by a close back through EMA 9 in the trend direction. Trend setups need two agreeing completed 5m price checks. Range reversals use a completed 3m edge rejection and later 1m follow-through. Both need two aligned 5m premium intervals and sufficient room to the target. The itemized 100-point rule score requires **at least MIN_ENTRY_SCORE points (default 60)** for an entry; it is not a win probability and does not override required data, flow, option-quote, risk or scenario checks. Ten points are available for synchronized ES/MES observed footprint direction on SPX; otherwise they are unearned. For non-index stocks/ETFs, estimated share CVD earns at most five points. Nearby modeled dealer walls and an expiry-matched expected-move boundary each earn up to five points when there is room. For reversals, the modeled gamma, vanna and charm response to a further edge test can contribute five points. Expanding volatility combined with negative modeled GEX blocks a reversal. The Monte Carlo page reports scenario probabilities separately.

SPX has no native share CVD. The underlying evidence engine uses Webull ES footprint buy-minus-sell contracts for an optional ten-minute proxy, with MES as backup, when the selected contract and ten matching completed minutes report explicit zero delay. The futures feed is asynchronous and refreshed about once per minute to respect API budgets. If footprint access is unavailable or stale, it shows unavailable and awards no CVD points; SPY's estimated share CVD can still be inspected as a separate comparison. Futures prices never substitute for SPX prices. Futures CME market data and Order Flow Non-display permissions are separately required by Webull OpenAPI; desktop subscriptions are independent.

Open **Trade Plan → Evidence and entry conditions** for the evidence and the reason a setup is waiting. **Monte Carlo → Validation** includes paper outcomes and setup replay. Strategy Lab and History & Replay are hidden from the workspace navigation.

Share CVD estimates signed volume from completed one-minute OHLCV bars. It adds volume from up minutes and subtracts volume from down minutes, then resets at the regular-session open. Flat minutes use the change from the previous close or the last known direction. Index charts can show a separately labeled SPY proxy. The optional contract-volume view counts classified buys minus sells in the loaded options tape. Share CVD, contract-volume delta and directional net premium have different units.

## Data sources and scope

The Tradytics client uses the current public REST endpoints and API key query parameter. Keep `TRADYTICS_AUTH_MODE=query` for the current quickstart. The optional `bearer` setting supports an account setup that specifies header authentication. Your key controls which scopes the terminal can access. Requests stay on the documented host. Failures appear in Data Health without credential details.

- **Supported symbols.** For SPX, Schwab requests `$SPX` and Webull requests the `US_INDEX` snapshot and completed 1-minute bars. Other index prices use the Tradytics index endpoint. SPX share volume and VWAP remain blank. Option, volatility, dark-pool and signal coverage varies by ticker and session.
- **Net flow.** The session chart uses the provider aggregate. The tape loads up to 500 recent matching records and polls by ID between periodic refreshes. Bubble ranks and review points apply to the loaded sample. The flow feed documents a $25K coverage floor. Market scope in the net premium chart is the provider's single-stock universe.
- **Dark pool.** This page uses share-trade notional and excludes exchange venue rows from the tape. The Options Flow page handles option sweeps and blocks.
- **Exposure.** Tradytics reports a dealer model about every five minutes. Use the reported unit and expiry scope. The chart may focus near spot while the total still covers the full selected scope.
- **Signal results.** Pattern performance uses the Tradytics entry and mark convention. Set Settled only to review completed contracts. The summary covers the provider's patterns across tickers.

The Dark Pool page uses [aggregated block flow](https://tradytics.com/docs/darkpool/darkpool-flow) for completed five-minute intervals. A prior individual print cannot be recovered from a bucket. The workspace requests each panel on its own schedule and labels the observation time. The app keeps the latest successful snapshot through a transient failure and marks it cached. The shared client respects retry timing and a local request budget. Use **Feed controls** to pause or refresh.

## Webull and Tradytics together

Set **Feed controls → Price and candle source → Auto**. For SPX with Schwab configured, the dashboard and worker look for a usable cash index quote and completed candles from the same provider, checking Schwab first, then Webull. A Tradytics index reference alone cannot support candle-based checks. Webull remains the first choice for supported stocks and ETFs. The worker uses `MONITOR_PRICE_SOURCE=Auto`. Select a specific provider to inspect its data. Webull uses its official SDK batch bars method and checks market timestamps. For SPX, its 1-minute response must explicitly report zero delay. Data Health shows any rejected request. [Webull market data permissions](https://developer.webull.com/apis/docs/market-data-api/overview/) and [stock snapshots reference](https://developer.webull.com/apis/docs/reference/snapshot/).

Choose an exact expiry to see Webull bid, ask, spread, quote age and Greeks. The Webull view samples up to 20 near-spot contracts and requests PM-settled SPXW contracts for SPX. **Trade Plan** ranks verified Webull or Schwab series across available expirations when contract selection is enabled. The paper worker requires a later qualifying broker book before filling. The live contract browser uses Webull or Schwab for a listed expiration. **IV Decision Center** uses a same-strike call and put to estimate exact-expiry ATM IV when both quotes are fresh. The Tradytics surface supplies the 30-day benchmark and rank.

**Dealer Positioning → Compare sources** displays a bounded Webull model when enough fresh calls and puts span spot. The Tradytics model and Webull sample keep their own scope and units. Use **Data Health** to compare quote ages and test your account's SPXW access.

## References

- [Tradytics quickstart](https://tradytics.com/docs/quickstart)
- [Tradytics API reference](https://tradytics.com/docs)
- [Tradytics rate limits](https://tradytics.com/docs/rate-limits)
- [Dealer exposure schema](https://tradytics.com/docs/options-positioning/options-exposure)
- [Signal performance schema](https://tradytics.com/docs/signals/signals-performance)
- [TradingView Pine lines and boxes](https://www.tradingview.com/pine-script-docs/visuals/lines-and-boxes/)
- [TradingView cumulative volume delta](https://www.tradingview.com/support/solutions/43000725058-cumulative-volume-delta/)

## Discord monitoring

Open **Feed controls → Discord ticker monitoring** to edit the watchlist. The default is SPY and SPX. The worker checks the feed cache every two seconds during the session and re-evaluates when completed price or flow changes. Provider refresh and network timing determine alert latency. The scan interval remains configurable. The worker uses the nearest listed expiry for its default market context and compares additional verified expirations for ranked contract selection.

**Move watch** uses completed price candles. A 1-minute move needs at least 0.10%, and a 3-minute move needs at least 0.18%. Both must break the recent range and exceed a threshold based on recent candle ranges. Rolling 5 and 10 minute moves can also qualify at 0.25% and 0.35%. The cooldown is 15 minutes per ticker. Confirmed setups use synchronized price and 5m flow. Reversals require a fresh exact-expiry option bid and ask and use the existing ten-minute ticker/setup cooldown. Discord sends short move, entry and paper exit messages. Feed issues appear in Data Health. See the [deployment guide](V2_5_DEPLOYMENT.md) for worker environment variables and the read-only check.
