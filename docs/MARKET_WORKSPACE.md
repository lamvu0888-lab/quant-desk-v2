# Market Overview

The first screen combines **Price & large orders**, **0DTE gamma**, key levels, volume delta and session changes. The layout uses a wide chart with smaller panels alongside it on desktop. On phones, the chart runs across the screen and the other panels sit in two columns. Scroll for the full tables and expanded studies. Each study can be collapsed independently. Switch symbols with the sidebar or the ticker field. Times are Eastern. Use **Preview** to explore with synthetic data.

## Read the chart

- The default chart is **5m**. Use **1m**, **3m**, **5m**, **15m**, **1h** or **1D** in the chart header. Intraday candles require completed minutes. Daily bars use daily history and leave intraday orders in the table.
- Open **Price chart filters** below the board to customize price style, levels, VWAP, indicators and large orders. EMA 9 and EMA 21 are off by default. Chart settings have no effect on the EMA strategy. Cash SPX has no native share volume. Open **Volume delta** for proxy analysis.
- Tap or hover over candles to inspect prices. Use **+** or **−** to zoom, drag to pan and press **Home** to reset. **Follow latest** returns to the most recent candle. **Legend** controls visible series. The corner icon expands the chart. **Escape** restores the panels and clears the selection.
- Five-minute flow appears in **Session changes**. Open **Options flow** below the board for cumulative flow and momentum.

## Read trade bubbles

- Large option prints appear on the intraday price chart by default. Each bubble marks the print time in ET and its underlying price. **C** means call and **P** means put. Larger bubbles indicate higher premiums. A filled bubble means buy, a hollow bubble means sell and gray indicates an unverified side. Green marks call buys or put sells. Red marks put buys or call sells.
- Tap or hover over a bubble for strike, expiration, premium, size, price and available bid/ask. Tapping selects the matching row in the trade table. Tap again or clear the gold label to unpin.
- **Bubbles** turns the overlay on or off. The arrow beside it opens the legend and quick filters for both the chart and the table. **Auto** prioritizes the largest premiums and your selection to keep the chart legible. A count of **9/53** means nine shown out of 53 matched in the visible chart. **All** draws every matched bubble, including overlaps. Zoom in or use the table to inspect overlapping trades.
- A bubble requires a completed minute and a complete displayed interval. When the print lacks a recorded underlying price, the tooltip identifies an estimate from the immediately preceding completed minute. A missing prior minute leaves that print unplotted. The table retains the original trade information.

## Read the compact panels

- **0DTE gamma** shows the same-day net GEX model around spot for the displayed session. When only a later model is available, the panel shows its date and actual DTE with **0DTE unavailable**. With no verified expiry the panel stays empty. Gold marks its flip and white marks the underlying when those values fall in the plotted range. Tap a bar for its net exposure and strike. **Key levels** and the **Gamma ladder** follow the expiration scope shown on the board, which can differ from the nearest expiry.
- **Volume delta** shows estimated cumulative signed share volume from completed candle directions on SPY and QQQ. For SPX the panel identifies the chosen comparison symbol. ES and MES data depend on the selected provider and available evidence. A gap breaks the line. The last value and time belong to the comparison series.
- **Session changes** measures percentage changes from the regular open and from five and fifteen minutes earlier using completed closes. Lookback windows with missing minutes stay blank. The flow row is the latest completed five-minute net premium. Recent changes between observations appear here and in full below the board.

## Connect levels and trades

Select a key level or strike to draw a horizontal line. **Near spot** scrolls to the closest available strike. Switch the ladder between call and put exposures or net exposure. Gamma is a model expressed in dollars per 1% underlying move.

The large-trade table uses the last 250 matching prints at most. It respects the workspace expiration. Set **Large order markers**, **Minimum premium ($)** and **Show contracts** under **Price chart filters**. These control the table even when daily bars are selected. Use **Calls** or **Puts** for a quick filter on those rows, or sort by time or premium. **Premium mix** covers gross premium in the whole loaded sample, including buys and sells. It measures a different quantity from the signed five-minute net premium.

Select a trade to see its details and mark its time. The gold price pin requires an underlying price recorded with that print. If only an estimated underlying price is available, the pin marks time only. No pin is drawn without a matching interval. A dash under **Side** means the source did not verify the transaction side. Select the same row or the gold label under the chart to clear it.

## Evidence and limits

The setup line summarizes the current dashboard decision. Open it for the score and context. **Data sources** shows panel status, coverage and timestamps. The time of a large trade can precede the receipt of a fresh tape by many minutes. Delayed sources get a separate warning. Unavailable figures stay blank. After close, the last available completed bar can supply the labeled regular-session reference.

Zoom, chart selection and quick filters run locally. Interval changes use the Streamlit timeframe control to rebuild the chart. The **Price chart filters** section starts collapsed. **Gamma & levels** shows the expiry details and dealer levels. No chart control sends trading instructions or changes strategy rules.

## Verification and rollback

Run the following from the repository root with the app dependencies installed. The optional browser check needs Playwright and Chromium in the test environment. Set `CHROMIUM_PATH` to use an existing browser executable.

```sh
python -m pytest -q tests/test_workspace_data.py tests/test_market_board.py tests/test_overview_viewport.py
PYTHONPATH=. python tests/market_board_browser.py
```

Revert the price and gamma layout commit to restore the separate detailed charts. No service configuration, database migration or worker changes are required.
