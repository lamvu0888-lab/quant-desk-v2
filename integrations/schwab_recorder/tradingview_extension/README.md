# Quant Desk for TradingView 0.3.0

Start with **START_HERE.md** in the folder above this one. It covers a clean installation on another computer, updating the working computer, recovery and unattended startup. The CVD strip supports independently selected sources, sessions, numeric endpoint labels, historical dates, height, vertical zoom and opacity.

## Ask about chart

1. On the TradingView chart, click **Plan** in the draggable Quant Desk header. It also works while the main settings are collapsed.
2. If already paired, reuse your existing recorder configuration. For first-time setup, expand **OpenAI setup** in Plan. Put the displayed ID in `OPENAI_EXTENSION_ID` and your API key in `OPENAI_API_KEY` in the private recorder `.env`. Restart the recorder.
3. Choose **Preview chart** and select **This tab** in the browser picker. The capture ends after a single cropped frame. The panel stays out of the preview, while candles, axes and visible overlays remain in it.
4. Review the image, edit the question and click **Ask ChatGPT**. The answer appears inside Plan. Each send uses your OpenAI API account. Ticker changes clear the preview and previous answer. `OPENAI_CHART_MODEL` can override the default `gpt-4.1-mini`.

## Confirming a level with the ES CVD strip

Use a single intraday SPX, SPXW, SPY, XSP or ES1! chart with the Schwab recorder running. Expand the panel and enable **Show ES CVD on chart**. The blue strip below the candles plots estimated cumulative buy-side minus sell-side ES contracts. A rising line means more observed contracts lifted offers than hit bids over that interval. A falling line means the reverse.

The last visible point carries its signed value in ES contracts. Hover over a recorded point in the strip to see its value and Eastern time. The headline gives the latest reading. **3m Δ** compares the latest completed minute with the observation three minutes earlier, using four consecutive minute-end samples. It excludes the open minute and stays blank when samples are missing. It is a current reading even if you pan back. Use the line aligned with the candles for historical comparisons.

- **Bullish reclaim.** Use the 5-minute chart for a level such as VWAP or a GEX strike. On a 3-minute chart, look for a close back above it. Compare CVD at the early test, reclaim and retest. A higher CVD low during a higher price low and renewed buying on the next push support the reclaim. A close back below the level weakens that interpretation.
- **Bearish rejection.** At resistance, look for price to fail above the level and close back below. A lower CVD high on the retest, then a falling line through the price swing low, supports the rejection. A price reclaim with renewed buying weakens it.
- **Disagreement.** If CVD rises while price repeatedly stalls at a wall, buyers may be meeting resting sellers. Wait to see whether price holds above the wall or loses the retest. The divergence alone cannot establish absorption or a reversal.
- **Partial and stale data.** Only classifiable observed Schwab ES trades contribute. Unclassified volume, a short line, resets and missing samples reduce how much can be inferred. A fresh sample below zero can still confirm a bullish push. For example, −420 to −110 is a +310 change. Compare slopes over the same time interval and recorder session.

## GEX and ES depth

A label such as **#1 GEX −1.25B · 7,350.00** shows magnitude and strike separately. Rank is by absolute net gamma exposure among eligible strikes within 3% of spot for the selected expiry scope. The bar under each label shows size relative to #1. Values use the exposure feed’s units.

On an unadjusted ES1! or matching front-contract intraday chart, the extension uses fresh paired Schwab ES and SPX last prices. It adds the current futures-minus-cash difference to the SPX level and rounds to the nearest ES tick. These are current mapped levels. The panel lists the original cash strikes. Mapping pauses when either quote is over 45 seconds old or the pair differs by over 10 seconds. Cash market closures may pause mapping.

The Schwab ES layer records the displayed best bid and ask and their sizes over time. ES circles represent observed last trades, sized by contracts. Hover for time, price, size and inferred side. Stock/ETF charts use the selected equity book. A full futures depth ladder requires a source that supplies additional levels.

## Independent chart controls

Each browser tab has separate settings for each ticker. SPY in two different windows can use different minimum premiums and expiries. Switching a tab to QQQ and back restores its SPY profile. Profiles survive page reloads and extension service-worker restarts. Closing a tab, restarting the browser or reloading the extension creates a new profile. The popup supplies defaults for new profiles.

The Tradytics API key, browser daily request allowance and its usage count are shared across this browser profile.

| Control | Behavior |
| --- | --- |
| Minimum print premium | Type a whole-dollar amount, with commas if desired. Enter or leaving the field saves it. Refreshing market data preserves an unfinished edit. Escape restores the saved amount. |
| − and + beside the amount | Change it by $25,000. Minimum is $25,000. |
| Expiry window | Same-day, an inclusive DTE window, All DTE, or an exact expiry date. Applies to option prints and dealer levels. |
| Bubble opacity | Set the combined bubble layer from 10% to 100%. |
| Heat opacity | Set the DOM band's visibility from 10% to 100%. |
| Complex trades | Group possible spreads or inspect their legs separately. |
| Header buttons | Show or hide bubbles, cycle the heat layer, refresh, reset position and collapse or expand the panel. |
| Panel header | Drag to move the panel. Its placement is saved with this tab/ticker profile. |

The chart checks for updates every 10 seconds while visible. The flow API refreshes every 10 seconds in the weekday 09:30–16:15 Eastern window, and every minute outside it. SPX same-day gamma checks every 30 seconds in that window and every five minutes outside it. Other dealer data uses a five-minute cache, and dark-pool levels a two-minute cache. The local DOM view updates about once per second from the Schwab stream.

## Liquidity bands

Schwab supplies current NYSE and NASDAQ book snapshots. Violet, blue, cyan and gold indicate increasing displayed size. Recorded bands follow actual source timestamps and quantities. A lighter extension to the chart's right edge projects a currently observed resting level.

A change in size changes the band. A level removed from a full book snapshot ends its band. An observed Level One trade price reaching or crossing the level ends that band, and a later resting quote starts a new one. A price touch describes the observed price event. Executed quantity and the reason for a quote removal remain unverified.

Disconnected or stale books stop projecting. A reconnect begins new intervals, keeping the gap visible. History starts when the recorder receives snapshots and persists locally across restarts. The feed supplies current snapshots, so earlier historical depth requires a recording made at that time.

The panel identifies the book service it is using. In auto mode it selects one received book per ticker and keeps the two venues distinct. Coverage and timing depend on Schwab's streaming authorization. A long or busy view can reach the 20,000-interval display limit, in which case the panel asks you to zoom in.

Cash SPX has no share order book. Use its Tradytics options flow heat layer, or select SPY to see the SPY book on SPY's own price scale. The supported primary layout has one intraday price pane and a readable linear price axis.

## CVD

This connection supplies book snapshots and Level One quote changes. It reports **CVD unavailable** because it has no complete executed trade stream with buyer/seller classification. Quote removals and changes in displayed size stay in the liquidity display.

## Options bubbles

| Print side | Marker |
| --- | --- |
| Call bought | Filled green |
| Put sold | Hollow green |
| Put bought | Filled red |
| Call sold | Hollow red |
| Unclear side or unmatched tagged complex leg | Dotted gray |

Hover or tap for trade time in Eastern, underlying price, contract, size, strike, expiry and available quotes. Click to pin the card. Arrows inspect overlapping prints. Escape or Close dismisses it.

Possible spreads match provider-tagged legs by exact timestamp, contract count and option root within the loaded sample. A possible call debit or put credit is green, and a possible put debit or call credit is red. Filled indicates inferred debit, hollow inferred credit. All inferred packages have dashed borders. Hover shows each leg, gross traded premium and the inferred net amount. Package linkage and opening/closing intent remain unverified.

The API sample contains up to 1,000 recent prints at the $25,000 provider threshold. Display filtering follows grouping, using gross traded premium. Smaller or omitted companion legs can affect classification.

## Tradytics request allowance

The popup's browser daily request budget starts at 8,000 attempted calls. The panel displays browser usage and the account's daily balance when exposed in response headers. Other dashboards, workers, keys and MCP connections share the account quota.

The extension shares identical requests across its tabs, honors Retry-After and pauses at the local budget or its observed 1,000-call account reserve. Cached source timestamps remain visible. Usage resets at 00:00 UTC. Grouping spreads adds no calls per refresh.

## Validation

Controlled tests cover premium editing during refresh, step buttons, independent tab/ticker profiles, source parsing, liquidity size changes, removals, touches, reconnect gaps, loopback access and stream login/subscription messages. Live Schwab entitlements and installation in the owner's Windows Chrome/Edge profile require local verification.
