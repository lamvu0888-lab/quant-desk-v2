# Market Overview

The first screen combines **Price & large orders**, **0DTE gamma**, key levels, volume delta and session changes. The layout uses a wide chart with smaller panels alongside it on desktop. On phones, the chart runs across the screen and the other panels sit in two columns. Scroll for the tables and **Data sources**. Open **Trade Plan** or **Movement Intelligence** from the sidebar. Switch symbols with the sidebar or the ticker field. Times are Eastern. Use **Preview** to explore with synthetic data.

## Read the chart

- The default chart is **5m**. Use **1m**, **3m**, **5m**, **15m**, **1h** or **1D** in the chart header. Intraday candles require completed minutes. Daily bars use daily history and leave intraday orders in the table.
- Tap **Price & large orders** or its arrow to open **Price chart filters**. Set the chart style, levels, VWAP, indicators and order filters, then select **Apply**. Closing the menu discards unsaved edits. **Reset defaults** lets you review the defaults before applying them. Expand **Chart sources & download** for data notes and a candle CSV. EMA 9 and EMA 21 are off by default. Chart settings have no effect on the EMA strategy. Cash SPX has no native share volume. Use **Volume comparison** in the same menu to choose the SPX proxy.
- Tap or hover over candles to inspect prices. Use **+** or **−** to zoom, drag to pan and press **Home** to reset. **Follow latest** returns to the most recent candle. **Legend** controls visible series. The corner icon expands the chart. **Escape** restores the panels and clears the selection.
- Five-minute flow appears in **Session changes**. Open **Research tools → Flow & Bubbles** in the sidebar for cumulative flow and momentum.

Open **Price & large orders ▾ → Volume profile & structure** for the six optional [volume profile and structure overlays](PROFILE_STRUCTURE.md). Apply the changes and tap the readout below the chart for levels, volume quality and confirmed swings. These layers start off and do not affect trading decisions.

## Read trade bubbles

- Large option prints appear on the intraday price chart by default. Each bubble marks the print time in ET and its underlying price. **C** means call and **P** means put. Larger bubbles indicate higher premiums. A filled bubble means buy, a hollow bubble means sell and gray indicates an unverified side. Green marks call buys or put sells. Red marks put buys or call sells.
- Tap or hover over a bubble for strike, expiration, premium, size, price and available bid/ask. Tapping selects the matching row in the trade table. Tap again or clear the gold label to unpin.
- **Bubbles** turns the overlay on or off. The arrow beside it opens the legend and quick filters for both the chart and the table. **Auto** prioritizes the largest premiums and your selection to keep the chart legible. A count of **9/53** means nine shown out of 53 matched in the visible chart. **All** draws every matched bubble, including overlaps. Zoom in or use the table to inspect overlapping trades.
- A bubble requires a completed minute and a complete displayed interval. When the print lacks a recorded underlying price, the tooltip identifies an estimate from the immediately preceding completed minute. A missing prior minute leaves that print unplotted. The table retains the original trade information.

## Read the compact panels

- **0DTE gamma** shows the same-day net GEX model around spot for the displayed session. When only a later model is available, the panel shows its date and actual DTE with **0DTE unavailable**. With no verified expiry the panel stays empty. Gold marks its flip and white marks the underlying when those values fall in the plotted range. Tap a bar for its net exposure and strike. **Key levels** and the **Gamma ladder** follow the expiration scope shown on the board, which can differ from the nearest expiry.
- **Volume delta** shows estimated cumulative signed share volume from completed candle directions on SPY and QQQ. For SPX the panel identifies the chosen comparison symbol. ES and MES data depend on the selected provider and available evidence. A gap breaks the line. The last value and time belong to the comparison series.
- **Session changes** measures percentage changes from the regular open and from five and fifteen minutes earlier using completed closes. Lookback windows with missing minutes stay blank. The flow row is the latest completed five-minute net premium. Recent changes between observations appear here.

## Connect levels and trades

Select a key level or strike to draw a horizontal line. **Near spot** scrolls to the closest available strike. Switch the ladder between call and put exposures or net exposure. Gamma is a model expressed in dollars per 1% underlying move.

## Smart Money Flow

The default panel reuses the current ticker's large prints. Choose **Top 10 + 3** to combine SPX, QQQ and SPY with ten S&P 500 companies. The list uses [SPY holdings](https://stockanalysis.com/etf/spy/holdings/) from December 11, 2026, grouped by company. Alphabet appears once as GOOGL. This is a fixed list in `focus_universe.py`. Changing the displayed ticker does not grant worker permissions.

- Open the footer for coverage by symbol, premium filters, the common expiration scope and ET cutoff. To see contracts across different expirations, use **All DTE**. A stock may have no contracts for the chart's selected expiration.
- Set **Large order markers**, **Minimum premium ($)** and **Show contracts** under **Price chart filters**. Each ticker keeps its own premium floor. The quick **Calls** and **Puts** controls also filter the totals. Sort by time or premium.
- Green estimates bullish pressure from call buying or put selling. Red estimates bearish pressure from put buying or call selling. A trade may hedge another position. Gray marks uncertain or conflicting evidence and complex trades. A star flags a reported sweep or block worth at least twice the ticker's minimum. Repeat counts include the current print and earlier matching contracts in the same direction.
- [Tradytics aggregated orders](https://tradytics.com/docs/options-flow/options-flow) show **Mid** for the contract midpoint. Their premium is an estimate based on that midpoint. Individual fill prices are unavailable. For an aggregate, the provider's checked buy or sell side must agree with the signed aggression score. Absolute scores of two or three receive the aggressive label. With an execution price, a checked buy at the ask or sell at the bid is required. An incomplete or inconsistent quote cannot fall back to the aggregate rule. The display never supplies a paper fill.
- The 5, 15 and 30 minute totals use up to 250 matching regular-session prints per symbol through the current time or the session close, whichever comes first. Tapes over two minutes behind that cutoff are excluded. The list displays up to 250 additional prints across other symbols combined. **Premium mix** and chart bubbles always refer to the chart ticker. The signed flow in **Session changes** is calculated separately.
- Select a trade to open its ticker and mark its time on the intraday chart. A gold price pin requires an underlying price recorded with that print. A missing underlying price leaves a time marker. A missing interval or daily chart cannot show the intraday pin. Clear a selection by tapping its row again or the gold label. A print that drops out of the new chart's sample cannot be substituted with a similar trade.

In Live mode the combined view uses the existing dashboard feed cache. It starts up to two additional tape reads per second per viewer and rotates through tickers, normally at most once per minute per peer during the session or every five minutes after hours for the same filters. Leaving the panel on the current ticker avoids extra reads. Preview uses synthetic data. The panel never places an order, sends an alert or authorizes a paper entry.

## Evidence and limits

The setup line summarizes the current dashboard decision. Open it for the score and context. **Data sources** shows panel status, coverage and timestamps. The time of a large trade can precede the receipt of a fresh tape by many minutes. Delayed sources get a separate warning. Unavailable figures stay blank. After close, the last available completed bar can supply the labeled regular-session reference.

Zoom, chart selection and quick filters run locally. The chart header has one interval selector. Changing the interval or applying filters rebuilds the chart. The filter menu starts closed. No chart control sends trading instructions or changes strategy rules.

## Verification and rollback

Run the following from the repository root with the app dependencies installed. The optional browser check needs Playwright and Chromium in the test environment. Set `CHROMIUM_PATH` to use an existing browser executable.

```sh
python -m pytest -q tests/test_smart_flow.py tests/test_workspace_data.py tests/test_market_board.py tests/test_overview_viewport.py
PYTHONPATH=. python tests/market_board_browser.py
```

To roll back the combined release, redeploy the previous dashboard and paper worker revisions together. No database migration or new credentials are required.
