# Schwab streaming diagnostics

For a new computer, existing installation, schedule, backups and recovery, follow START_HERE.md.

## Diagnose a connection failure

Close the older recorder. Copy this update over the existing files beside your private `.env`. Reload the extension in Chrome/Edge and refresh TradingView; the panel should show **v0.3.0**. In Command Prompt opened in the same folder, run:

```bat
.\START_SCHWAB_HEATMAP.cmd --check
```

This checks the existing OAuth token and GET userPreference once, prints no secrets or account identifiers, and exits without opening port 8766 or changing liquidity history. Token refresh can update the shared encrypted authorization record. PASS confirms streaming connection details only; it does not prove depth entitlement or live book delivery.

| Result | Next action |
| --- | --- |
| HTTP 401 after refresh / AUTH REQUIRED | Run `.\START_SCHWAB_HEATMAP.cmd --authorize`, complete Schwab consent using the registered callback, then repeat `--check`. |
| HTTP 403 | Access was denied. In the Schwab Developer Portal, check the app matching your configured client ID: verify its production product approval, including Accounts and Trading Production for the trader preferences endpoint, and account consent. If approval or consent changes, authorize again. If denied access persists, ask Schwab API support to check userPreference/streaming access for that app. Do not assume quote access grants this endpoint. |
| HTTP 200, missing/invalid connection information | The response lacks usable streamerInfo. Verify account consent and streaming access with Schwab, then authorize again. |
| HTTP 429 | Wait for the reported cooldown; do not keep restarting the recorder. |
| HTTP 5xx | Temporary provider failure; the recorder retries automatically. |
| Network/TLS | Check this PC's internet connection, system clock and proxy/certificate configuration. |
| TOKEN STORE / stored authorization mismatch | Check the existing token-store settings locally. After changing the app secret, authorize again; do not delete the shared token database. |

After the check passes, run `START_SCHWAB_HEATMAP.cmd` normally and keep its console open. The extension will display book subscription errors separately from preferences failures. Updates do not grant provider permissions.

If any credentials were exposed in a screenshot, rotate the affected keys and database password, update all local/cloud services that use them, and reauthorize Schwab after replacing its app secret. Share only the printed diagnostic, never `.env`, tokens, database URLs or the browser's OAuth redirect URL.

## Streaming access

The app must return streaming connection information through Schwab's userPreference endpoint and authorize the book services. The panel reports declined subscriptions and connection problems. A current price entitlement alone may provide a different service level from a depth entitlement. Check the actual book response.

Auto mode subscribes to **NYSE_BOOK** and **NASDAQ_BOOK**, selecting one received source per ticker. The panel identifies the selected source. These are venue book feeds with their available levels and permissions.

Optional local settings

```env
SCHWAB_DOM_SYMBOLS=SPY,QQQ
SCHWAB_BOOK_SERVICE=auto
```

Set the book service to `NYSE_BOOK` or `NASDAQ_BOOK` to choose it explicitly. Restart after changes. The configured core symbols record while the console runs. Stock/ETF symbols opened in other DOM tabs subscribe automatically, up to ten additional symbols. Inactive extra subscriptions expire after 90 seconds.

## Band behavior

The recorder tracks source-time book snapshots and the latest reported trade price. The recorder retains committed intervals across restarts. Liquidity bands extend into the right chart margin while the book is fresh. Size changes, removals and price reaches end the corresponding interval. A disconnect or subscription gap ends active intervals at their last observation. A later quote begins a new interval.

The colored future portion is a projection of displayed liquidity. An exchange can remove an order before price reaches it. Last-price updates can also skip intervening trades. The recorder retains the observations it receives and records price reaches without claiming executed size.

SPX can also show the recorded ES best bid/ask projection when synchronized basis samples exist. A stock/ETF book is displayed on its own ticker's chart. Full order-book history from before the recorder started requires a historical depth source.

[Schwab streaming field documentation](https://schwab-py.readthedocs.io/en/stable/streaming.html#futures-quotes) · [CME ES product overview](https://www.cmegroup.com/markets/equities/sp/e-mini-sandp500.html)

[Schwab Trader API](https://developer.schwab.com/products/trader-api--individual) · [Streaming client source and protocol implementation](https://github.com/alexgolec/schwab-py/blob/main/schwab/streaming.py)

## Chart reader setup

See **Ask about chart** in `tradingview_extension/README.md` for the OpenAI key, extension ID and preview steps.
