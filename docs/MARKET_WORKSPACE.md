# Market Overview

The first screen combines price, options flow, near-expiry gamma, key levels, volume delta and session changes. The layout uses a wide chart with smaller panels alongside it on desktop. On phones, the chart runs across the screen and the other panels sit in two columns. Scroll for the full tables and expanded studies. Each study can be collapsed independently. Switch symbols with the sidebar or the ticker field. Times are Eastern. Use **Preview** to explore with synthetic data.

## Read the chart

- Choose **1m**, **3m**, **5m** or **15m**. Each candle requires every completed minute in the interval, starting from the regular open. Missing minutes leave gaps. The legend toggles blue EMA 9, gold EMA 21 and violet VWAP. The EMAs restart after gaps and seed with the first full window of closes.
- Session VWAP requires consecutive minute data with volume and a VWAP for each positive-volume minute. Cash SPX has no native share volume. The chart leaves those studies unavailable for SPX. Open **Volume delta** for the separate proxy analysis.
- Hover, tap or use the left and right arrows on the chart to inspect a candle. Use **+** or **−** to zoom, drag to pan and press **Home** to reset. The corner icon expands the chart. **Escape** restores the panels and clears the selection.
- Switch **Options flow** between individual five-minute intervals and a cumulative sum. Only observed completed intervals contribute. The header total covers those intervals, including any outside the zoomed window. The price range covers available completed minutes.

## Read trade bubbles

- Large option prints appear on the main EMA 9/21 chart by default. Each bubble marks the print time in ET and its underlying price. **C** means call and **P** means put. Larger bubbles indicate higher premiums. A filled bubble means buy, a hollow bubble means sell and gray indicates an unverified side. Green marks call buys or put sells. Red marks put buys or call sells.
- Tap or hover over a bubble for strike, expiration, premium, size, price and available bid/ask. Tapping selects the matching row in the trade table. Tap again or clear the gold label to unpin.
- **Bubbles** turns the overlay on or off. The arrow beside it opens the legend and quick filters for both the chart and the table. **Auto** prioritizes the largest premiums and your selection to keep the chart legible. A count of **9/53** means nine shown out of 53 matched in the visible chart. **All** draws every matched bubble, including overlaps. Zoom in or use the table to inspect overlapping trades.
- A bubble requires a completed minute and a complete displayed interval. When the print lacks a recorded underlying price, a dashed gold rim and the tooltip identify an estimate from the immediately preceding completed minute. A missing prior minute leaves that print unplotted. The table keeps its original time-only selection in either case.

## Read the compact panels

- **Gamma by strike** shows nearby net GEX for the nearest valid expiry, starting with 0DTE. Gold marks its flip and white marks the underlying when those values fall in the plotted range. Tap a bar for its net exposure and strike. **Key levels** and the **Gamma ladder** follow the expiration scope shown on the board, which can differ from the nearest expiry.
- **Volume delta** shows estimated cumulative signed share volume from completed candle directions on SPY and QQQ. For SPX the panel identifies the chosen comparison symbol. ES and MES data depend on the selected provider and available evidence. A gap breaks the line. The last value and time belong to the comparison series.
- **Session changes** measures percentage changes from the regular open and from five and fifteen minutes earlier using completed closes. Lookback windows with missing minutes stay blank. The flow row is the latest completed five-minute net premium. Recent changes between observations appear here and in full below the board.

## Connect levels and trades

Select a key level or strike to draw a horizontal line. **Near spot** scrolls to the closest available strike. Switch the ladder between call and put exposures or net exposure. Gamma is a model expressed in dollars per 1% underlying move.

The large-trade table uses the last 250 matching prints at most. It respects the workspace expiration. Set **Large order markers**, **Minimum premium ($)** and **Show contracts** under **Advanced chart & filters** → **Price chart filters**. These apply to the intraday board even when the advanced chart shows daily bars. Use **Calls** or **Puts** for a quick filter on those rows, or sort by time or premium. **Premium mix** covers gross premium in the whole loaded sample, including buys and sells. It measures a different quantity from the signed five-minute net premium.

Select a trade to see its details and mark its time. The gold price pin requires an underlying price recorded with that print. Otherwise only the time is pinned. A dash under **Side** means the source did not verify the transaction side. Select the same row or the gold label under the chart to clear it.

## Evidence and limits

The setup line summarizes the current dashboard decision. Open it for the score and context. **Data sources** shows panel status, coverage and timestamps. The time of a large trade can precede the receipt of a fresh tape by many minutes. Delayed sources get a separate warning. Unavailable figures stay blank. After close, the last available completed bar can supply the labeled regular-session reference.

Board controls run locally. They never send a trading instruction, change strategy rules or request new data. The optional **Advanced chart & filters** section starts collapsed. **Gamma & levels**, **Options flow**, **Volume delta** and **Session changes** retain the underlying studies.

## Verification and rollback

Run the following from the repository root with the app dependencies installed. The optional browser check needs Playwright and Chromium in the test environment. Set `CHROMIUM_PATH` to use an existing browser executable.

```sh
python -m pytest -q tests/test_workspace_data.py tests/test_market_board.py tests/test_overview_viewport.py
PYTHONPATH=. python tests/market_board_browser.py
```

Revert the bubble overlay commit to restore the separate detailed chart. Revert the entire Market Overview change to restore the tabbed page. No service configuration, database migration or worker changes are required.
