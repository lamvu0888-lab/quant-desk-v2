# Optional Tradytics research

The paper worker never imports the MCP adapter. The A/B/C display uses local data and a background database reader. It cannot request a plan, append commentary to a model prompt, change a score or authorize an entry. The existing manual plan button has its own controls.

## Private dashboard

Keep the feature off on a public dashboard. Confirm permission for every viewer before enabling it on a private server. A namespace partitions cache rows within a trusted installation. Database credentials and viewer authorization provide access control.

1. Use the separate, initialized collector cache with the same server-side `TRADYTICS_CACHE_NAMESPACE` and exactly one of `TRADYTICS_CACHE_DSN` or `TRADYTICS_CACHE_PATH`. A dashboard using only advisory reads needs read permission for the cache rows. Never enter secrets into a browser field.
2. After approval, opt in to the collector's advisory reads for the market digest, a sample of 20 movers, and the AI Fund. The relevant vendor scopes are market and fund. Set `TRADYTICS_RESEARCH_ENABLED=1` on the private dashboard. Neither credentials nor new model calls are required by the panel itself.
3. In a regular session, open Trade Plan, then Strategy details and history, A/B/C and Tradytics. The first render schedules a local cache lookup. A later rerun shows available notes. This page polls the private cache at most once per minute, with one read in flight per process. Unavailable data leaves the normal plan visible.
4. To roll back, unset the dashboard opt-in and stop the optional advisory collection. No ledger changes, plan rewrites or model budget changes are necessary.

Timestamps display in Eastern time. Commentary is separate from the last validated plan. An older digest retrieved after a decision cannot change that decision. The display requires same-day, timezone-aware receipt and story timestamps, with story age up to 40 minutes. Only two recent headlines appear from the company sample. The AI Fund's exposure has no publication clock in the documented book response, so it is labeled accordingly and expires 65 minutes after receipt. Open position mentions count open positions by ticker membership when opening timestamps are available. Multi-leg positions can hedge other holdings. The display does not attribute a company catalyst or a fund position to SPX, SPY or QQQ.

During consecutive observed one-minute bars the panel tracks changes in regime, setup status, gamma sign, range breaks, flow acceleration and delta divergence. A stable value requires two distinct matching source observations. Missing data stays unknown. A repeated timestamp cannot confirm a change. Gaps and changes in ticker, session, source, expiry or publication reset comparisons. This browser-session comparison can miss events while the panel is closed. The signed gamma comparison describes modeled exposure, with no directional recommendation.

## Standalone MCP inspection

This optional command runs outside the dashboards and workers. It needs an authorized private environment with the Python MCP SDK (tested with `mcp==1.29.0`) and an existing Tradytics OAuth access token provided through the secret environment variable `TRADYTICS_MCP_ACCESS_TOKEN`. It does not initiate a login, refresh credentials, or use the REST API key. Use only the required market, fund or options scope. Never pass a token on the command line.

Run offline checks first.

```sh
python -m pytest -q tests/test_tradytics_advisory.py
python tradytics_advisory_mcp.py --help
```

Only after approval for an online check, use `python tradytics_advisory_mcp.py list --online` to see locally allowed views that appear in the authorized discovery response. Replace `list` with one of the following to inspect a single view.

| View | Read tool | Returned preview |
|---|---|---|
| market | get_insights | Timestamp, title and summary |
| movers | get_insights | Up to 20 company headlines |
| fund | get_ai_fund | Net and gross delta and up to 10 position titles |
| spx-gamma | get_dealer_positioning | SPX gamma with DTE 0, snapshot times and selected levels |

Each command opens a session at [Tradytics MCP](https://tradytics.com/docs/mcp). It lists up to five pages and makes at most one data tool call. Underlying reads count toward the shared vendor quota. The standalone command bypasses the REST collector's local accounting, so avoid scheduling it. No feedback, account tools, free-form prompts or arbitrary arguments are supported. The capture is a bounded preview and cannot establish complete market depth. Discovery and tool durations are separate elapsed times in milliseconds. Compare matching views and payload sizes before drawing conclusions about latency.

The offline suite uses an isolated SQLite cache, simulated sessions and a mock HTTP transport for the optional SDK. It cannot establish actual permissions, live response shape, latency, or signal quality. The SDK handshake test is skipped when its optional dependency is absent.

Vendor references include the [tool catalog](https://tradytics.com/docs/mcp-tools), [digest](https://tradytics.com/docs/insights/insights-market), [movers](https://tradytics.com/docs/insights/insights-movers), and [fund book](https://tradytics.com/docs/fund/fund).
