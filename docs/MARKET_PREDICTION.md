# Market prediction and regime intelligence

Open **Labs → AI learning → Market prediction** and select a private JSON report. The report shows its source, generation time and historical cutoff. A snapshot does not update itself. A missing file, missing history or unavailable feature carries no directional vote. All estimates are for research. No output authorizes an order or changes a strategy, alert, risk limit, ABC plan, executor or paper position.

## Runtime and resource boundaries

The only terminal change adds a review choice and a lazy return inside the Learning branch. Opening Market Overview performs no new processing. The viewer imports standard-library modules only, accepts a report up to 512 KiB and reads it in memory. It has no refresh loop, feed, journal handle, fitting code or remote file fetch. Streamlit uploads pass through the host, so only use the viewer on a trusted instance. Do not commit reports.

Run the one-shot worker in a separate process, preferably on an offline workstation or NAS with archived inputs. No new hosted process, dependency, queue, job, credential or storage allocation is configured. The worker pins common math thread pools to one. For resource isolation do not run training on the dashboard or paper host. The local file is atomically replaced. Choose a dedicated output file outside the checkout.

From the repo root, use one of the following input modes.

```bash
python -m qd_intel --orb /private/orb.csv --out /private/review.json
python -m qd_intel --sqlite /private/journal.sqlite3 --days 2025-01-02 2025-01-03 --symbols SPY QQQ MES MNQ --out /private/review.json
python -m qd_intel --replay /private/sessions.json --out /private/review.json
python -m qd_intel --postgres --days 2025-01-02 --symbols MES --out /private/review.json
```

SQLite opens in query-only read mode for up to 45 dates. Use a consistent local copy. PostgreSQL is explicit, uses MONITOR_JOURNAL_DSN with read-only transactions, a 1.8 second statement timeout, a 200 ms lock timeout and a single session date. The existing research schedule must allow reads before each symbol. Each query filters by the indexed symbol, kind and scope. Per-kind caps reject overflow. The remote one-day reader provides diagnostics only and cannot train the multi-session model by itself. There are no remote writes. A manual remote read still consumes database resources. The feature does not launch any remote read on its own.

### Sources and data limitations

- SPX, SPY and QQQ use archived v3_scan price observations. Webull or Schwab, explicit preview false, validated completed bar, original receipt and processing clocks, one provider per day. Conflicting closes stop a run. The first saved observation of each minute supplies the context. Modeled GEX needs matching saved context and at most two minutes of age. Tradytics-derived fields stay out of the opening 30 minutes and GEX changes require a common scope.
- MES and MNQ use the existing futures_lab_session_v1 one-contract paper archive with verified session, mode, version, contract and normalized tick-aligned bars. The clock covers the US cash window, including early closes. This archive lacks individual bar receipt times. Treat forecasts as bar-close replay, with no live latency assumptions. Verified futures_book_v1 quotes give sampled book pressure. Historical P/L uses the existing fee calculation and requires a matching recorded result. Positions outside the common cash window are excluded.
- ORB CSV input uses day, symbol, variant, minute, side, entry, stop, target, reason and R. Gap outcomes are excluded. Overlapping variants are separate experiments. R measures reported risk multiples. It cannot establish option fills or net option returns. Every symbol and strategy needs at least 40 rows across 12 dates before the first exploratory test. The last four dates are scored one at a time using earlier dates only. The model uses time, direction, fractional stop distance and reward/risk. It compares a binary profit forecast against the prior win rate and combines conditional mean gains and losses into expected value in the input unit. Profit factor uses positive outcomes divided by absolute negative outcomes. Drawdown uses cumulative outcomes in entry order. Missing PF means no losing observations.
- A local replay is a JSON list of up to 250 symbol-days, up to 64 MB. Each row contains symbol, day (ISO date), bars (ordered t in UTC epoch seconds at completed minute end, high, low and close), and optional inputs. The CLI determines cash boundaries with the exchange calendar. This is caller-supplied unverified data. Do not use revised, incomplete or simulated records as evidence of live skill. Session bars never cross a gap for a return feature or target.

## Model guide

| Question | Calculation | Reading the result |
|---|---|---|
| Is the market changing? | A seven-state Gaussian hidden Markov filter on log returns standardized with trailing history, plus the existing Bayesian change detector | Filtered state and next-step weights use fixed transition and emission assumptions. Distribution and recovery are statistical labels. Change mass is the probability of a short run under the detector. |
| How large could moves be? | Rolling realized volatility, intraday HAR using 5/15/60-minute variance, jump adjustment with bipower variation, variance-targeted GARCH, GJR and EGARCH | Basis points over 15 minutes, excluding overnight gaps. EGARCH uses a log-variance path approximation. At the close the value describes the prevailing regime only. Failed fits are omitted. |
| What is the direction? | Historical rolling forecasts at 5, 15, 30, 60 minutes and session close | The range band is ±0.35 times trailing one-minute standard deviation times square root of horizon, with a 0.1 bp volatility floor. Five-minute origin spacing. Model inputs are eight returns, cumulative momentum, short and medium volatility, drawdown, distance to local mean and time remaining. |
| How well did the forecasts work? | Time-ordered training, two subsequent temperature-selection sessions, then one held-out day, rolling through the final three sessions | Minimum 12 eligible dates, 120 training windows, ten observations per class, five test observations. Multiclass Brier is the mean sum of three squared errors, lower is better. Compare with training frequencies. Intervals overlap and are not independent. |
| How asymmetric is risk? | Smooth quantile regression at 10/50/90 percentiles for the last test example, plus empirical quantiles and frequency of a 1% low within each horizon by volatility tercile | Central coverage measures empirical interval coverage. Downside precision, recall and false alarms use a fixed 10% research threshold per window. The close and short horizons have different event frequencies. |
| Is stress widespread? | Correlation-adjusted stress across five components, normalized breadth, credit, crowding and risk appetite composites | A high score describes current conditions. It cannot be interpreted as a probability. Individual related indices are not separate votes. |
| Are hedges likely to matter? | Signed hedge dollars divided by comparable liquidity, plus a separate shock scenario from modeled dealer gamma per 1% | Requires matching depth horizon, notional basis and direction. Unknown dealer positions remain estimates. |
| Is selling becoming exhausted? | Reclaimed prior lows, direction over three bars, bounce from recent low and available signed flow change | Research clues only. A bounce alone cannot establish a lasting recovery. |
| Is the opening informative? | Prior cash close to first 30 minutes versus last 30 minutes, common contract and consecutive exchange dates | Historical correlation shown from ten eligible pairs. No opening signal uses future closing returns. |
| Is there a longer-term risk? | Trend proxy scaled by annualized volatility, momentum reversal watch, six-factor macro vulnerability, external recession probit, non-overlapping forward decline windows | Declines of 5%, 10% and 20% from the origin close over 20, 60 and 252 sessions respectively. The experimental logit needs 80 non-overlapping windows and 12 observations of each class. Low sample counts suppress it. |

The live shadow feature stream and the replay models have separate inputs. Supplemental diagnostics below are explanatory and are not silently included in the price-only classifier. The default ensemble has one member. Add optional challengers in a separate research environment with their own packages using `--optional isolation xgboost lightgbm lstm transformer`. Isolation uses scikit-learn, the tree backends use their respective packages, and the small sequence networks use PyTorch on CPU. Missing optional backends are reported when invoked. These are research challengers only. Test them separately before relying on any results.

### Timestamped supplements

Each inputs element has kind, source, at, received and data. Both clocks are ISO timestamps with offset and must satisfy at ≤ received ≤ cutoff. Use original release vintages and timestamp each group with its latest available constituent. No network fetch is performed. The archive computes supplements at the last eligible bar. The forward stream uses the processing cutoff. Use one group per factor set, with explicit data lineage.

| Kind | Maximum age | Data |
|---|---|---|
| macro | 100 days | low_unemployment, cape, core_inflation, inverted_curve, ism, private_deficit as historical risk percentiles in [0,1]. Optional curve_spread, probit_intercept, probit_slope from the same fit. Economic surprises use actual, consensus and positive surprise_sd. |
| daily | 4 days | prices as consecutive adjusted daily closes through the cutoff. Optional 5-column stress_history of aligned stress percentiles in [0,1] with ≥20 rows. Crowding takes concentration, turnover, relative_valuation, factor_correlation. Risk appetite takes cyclicals, small_caps, credit_appetite, equity_appetite, fx_appetite. Credit takes high_yield, investment_grade, excess_premium. Composite inputs are fractions in [0,1]. |
| intraday | 120 seconds | advancers, above_vwap and up_volume fractions. Optional vix1d, vix9d, vix, vix3m. Variance premium requires implied_var and forecast_var in identical squared units and horizons. For hedge ratios supply matched true, liquidity_usd and either hedge_usd or gex_usd_1pct with shock_pct in percentage points. |
| chain | 60 seconds | European style, expiry as ISO timestamp, spot, discount factor and calls as increasing [strike, clean call price] pairs. At least five strikes. The vertical-spread slope estimates the risk-neutral terminal CDF without tail extrapolation. Reject nonconvex prices. American ETF quotes need separate treatment. |
| events | 5 seconds | sequenced true and quotes as [epoch seconds, bid, ask, bid size, ask size, optional aggressor]. Aggressor is +1 buy, -1 sell, 0 non-trade. Only a trustworthy event feed qualifies. Optional depth rows are [epoch seconds, sequence, level 1–5, side +1 bid or -1 ask, add/cancel/trade, size]. |

Order-flow imbalance uses changes at best bid and ask and distinguishes observed events from periodic quotes. Hawkes intensity uses fixed exponential decay 2 per second and branching prior 0.4 with a trailing baseline, not a fitted order-arrival model. Daily regime and crowding formulas are transparent proxies. No proprietary bank coefficients are supplied. The local diagnostic text does not call a language model or share market records.

## Forward shadow checks

After a qualifying historical run, the worker includes frozen numeric logistic coefficients, normalization and temperature per symbol and horizon. No pickle or executable model is loaded. To consume an existing independent stream copy, run:

```bash
python -m qd_intel.forward /private/review.json < /private/current-minute-stream
```

Supply one JSON object per line with symbol, source, completed true, received (ISO with offset), bar with end (ISO), high, low and close, optional inputs, and exact quarterly contract for futures. The observed receipt and processing time must be within 60 seconds of the completed minute. The consumer rejects replayed old minutes. It resets on gaps, day, source and contract changes. After 31 consecutive bars the filter is available. Frozen forecasts are emitted only on five-minute boundaries, for horizons still within the session, and only after the training date. The consumer emits JSON to stdout. It does not subscribe to a feed, hold a broker connection, or install a background service. Never put its pipe inline with market ingestion. Use a bounded, disposable independent copy.

## Verification and rollback

Run `python -m pytest -q tests/test_qd_intel.py` and `PYTHONPATH=. OPENBLAS_NUM_THREADS=1 python tests/benchmark_qd_intel.py`. Test data is synthetic. Compare actual market-open navigation, chart render, quote age, signal delay and paper worker p95 against a matched baseline before enabling any producer. Preserve a frozen prospective holdout. Measure session-level uncertainty, false alerts per day, lead time, missed trades and net outcomes after observed spreads, commissions, slippage and delay. Do not promote a model from in-sample results. Disable the external process or revert this branch to remove the review option. No database migration or rollback is required.
