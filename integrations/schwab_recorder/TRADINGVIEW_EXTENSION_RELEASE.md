# TradingView extension

## 0.3.0 · December 5, 2026

See START_HERE.md for portable setup and RECORDER_VALIDATION.md for architecture, tests and rollout boundaries.

## 0.2.5

The last visible ES CVD sample shows its signed contract count. Hovering near a recorded sample displays its value and Eastern timestamp. Panning updates the label to the visible history.

## 0.2.4

The Plan button in the floating chart header handles preview, questions and responses. One-tab sharing captures a single chart frame and ends automatically. Level labels now use translucent pale backgrounds, dark lettering and the existing rank colors. The ES CVD strip includes a three-completed-minute change when consecutive data is available.

## 0.2.3

- Chart-aligned estimated ES CVD strip, with independent visibility per chart.
- Optional chart image questions through the local recorder and OpenAI Responses API. Preview and send from the toolbar.
- Signed ranked GEX labels, relative magnitude bars and current-basis SPX to ES mapping.
- Size-colored Schwab liquidity bands and recorded ES top-of-book quotes and observed last trades.
- See `tradingview_extension/README.md` for setup and feed coverage.

## 0.2.2

Added an explicitly estimated ES CVD proxy to SPX/SPXW/XSP/SPY chart panels, with counted buy/sell contracts, unclassified volume, recording start, stale status and a small time series. It uses the existing Schwab connection's LEVELONE_FUTURES /ES stream. It is independent of share DOM and heatmap selection.

The estimator signs only observed last-trade size against a preceding fresh quote. It excludes missing and ambiguous volume, seeds from a baseline and resets after gaps, restarts, 09:30 ET, contract rolls and volume resets. No exact trade-tape claim, historical backfill or futures-price projection onto the SPX price axis. A futures subscription denial/timeout is isolated from working stock DOM.

Validation: synthetic buy/sell classification, missed volume, quote-only updates, same-time duplicates, invalid/stale/delayed updates, session and contract resets, websocket subscription, local HTTP endpoint, panel sparkline/stale status/ticker isolation, plus existing controls and heatmap regressions. Live Schwab futures entitlement and delivery require the user's account; these have not been verified here.

## 0.2.1

Schwab connection failures now report the HTTP status and a safe next action in the panel and recorder console. A single `--check` command validates OAuth and streamer preferences without opening a local server or modifying recorded liquidity. HTTP 401 refreshes the access token once; access denials, provider outages and rate limits receive separate guidance and retry delays.

Fixed an OAuth error adapter mismatch that previously hid missing-token, rejected-grant and token-store failures behind a generic error. Authorization and refresh still use the existing encrypted token store.

Validation: mocked HTTP 200/401/403/429/503, malformed preferences, network failure, OAuth failures, retry timing, console diagnostic isolation, loopback transport, liquidity history, option-flow normalization and chart control regression checks. A live Schwab account and actual depth permissions are required to verify streaming on the user's PC.

## 0.2.0

Fixed premium drafts being reset during market updates and added $25,000 step controls. Chart controls and panel placement are isolated by browser tab and ticker, with session storage surviving page reloads and worker restarts.

The DOM layer uses a local Schwab stream recorder. It renders size-colored liquidity bands, projects active levels to the right, and ends them on observed size changes, removals, price reaches and data gaps. The panel shows the source book, freshness and CVD availability.

The focused update includes the extension and Schwab recorder files for the existing Quant Desk folder. Installation instructions are in SCHWAB_DOM_SETUP.md.

## 0.1.9

Added optional grouping of provider-tagged spread and complex legs. Possible standard verticals receive green or red directional colors with filled debit and hollow credit markers. Hover cards show all loaded legs, gross premium and inferred net debit or credit. The group toggle uses the existing cached flow response.

Validation covered all four vertical structures, ambiguous sides, complex groups, sample boundaries, grouping through the extension worker, hover details and switching back to individual legs. Package linkage remains inferred from the available print fields.

## 0.1.8

Added per-endpoint caching, persistent browser request budgeting and provider daily quota headers. The browser allocates 8,000 attempted calls per UTC day by default and preserves a 1,000-call account reserve. HTTP 429 responses pause requests across endpoints. The options tape continues at 10 seconds during its weekday market window and slows to one minute outside it. Source timestamps remain visible for cached data.

## 0.1.7

Added a saved bubble opacity slider that starts at 65%. Tradytics options and price levels refresh every 10 seconds on visible chart tabs.

## 0.1.6

Shrank the option bubbles and capped their combined opacity at 32% so overlapping prints leave candles visible. Print text appears in the hover and tap details. The chart panel shows the running version and saves the Bubbles toggle across reloads.

## 0.1.5

Faded bubble fills to 16% opacity, outlines to 50%, and labels to 55%. Bought prints retain a tinted fill and sold prints retain a hollow center. Hover cards keep full contrast.

## 0.1.4

The chart panel now saves minimum print premium, DTE window or exact expiration date, and heatmap mode. Both Tradytics options endpoints receive the selected expiration scope. The option markers follow the user's four trade styles. Hover for contract details, or click a cluster and use the arrows to inspect overlapping prints.

Webull depth draws observed bids in blue and offers in amber. The local recorder stores quote-time samples and handles entitlement errors, stale books and rate limits. An independent purple layer shows executed options premium. The collapsed panel displays the current heatmap status.

The integration check replayed six SPY responses from Webull, each with ten bid and ten ask levels, through the recorder, HTTP endpoint, extension worker and canvas. UI checks exercised hover, overlap navigation, changing filters during a pending fetch, and chart time alignment with a controlled intraday chart. Live installation on an individual Windows browser requires its own local credentials.

## 0.1.3

Level labels sit at the right in high contrast badges. Bubbles use matching intraday bars and underlying prices, with solid, hollow and dotted rings for side. The Heat button toggles the Tradytics executed premium heatmap.

## 0.1.2

The overlay reads the rendered price labels before falling back to pixel recognition. Large options prints appear as premium sized call and put bubbles, positioned vertically at the underlying price and ordered newest first from the right edge.

## 0.1.1

Fixed price-scale parsing for SPX and other prices with thousands separators. The extension now follows the visible chart symbol and lets you drag the panel by its header; its position is saved. Click ⌖ to reset its position. Chart lines remain hidden if a validated price mapping is unavailable.

Added a Manifest V3 Chrome/Edge extension for Tradytics dealer walls, gamma flip, nearby GEX strikes, dark-pool price levels and large executed options prints. The live panel refreshes every 30 seconds. The chart overlay redraws automatically on new data and price-scale changes, using only prints with an underlying spot value.

The user sets the TradingView symbol manually. Chart lines are overlaid on the page, not native TradingView drawings. They pause when the visible tick scale cannot be verified. The panel never transmits a Tradytics API key to TradingView and no broker order paths are connected.

Validation: `node tradingview_extension/test.mjs` and `node --check` on all JavaScript files. Browser loading, live price-axis alignment and Tradytics entitlement require the user's Chrome/Edge profile and API key.
