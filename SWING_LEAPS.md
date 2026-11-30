# Swing & LEAPS | Preview and rollout

This is a research and simulation workspace, not a broker execution strategy.
It does not change the existing intraday Paper ledger, A/B/C jobs, baseline
risk limits, Discord service or journal DSN. No real orders can be submitted.
The optional background lane lives in the existing Render Paper worker.

## Try it before enabling the worker

In Quant Desk choose Workspace -> Swing & LEAPS and Workspace mode -> Preview.
The standalone Paper Trading app (entry point: paper_dashboard.py) shows the
experiment section in demo mode. The main dashboard no longer duplicates the
Paper Trading navigation. Both previews are available without provider keys. Preview does not write results.


## Read the results
On the main app, `QD_SWING_SAVED_RESEARCH=true` enables the owner-code prompt
without changing app sharing. Generate a random 32-byte access code with a
password manager and store only its lowercase SHA-256 hex digest as
`QD_SWING_OWNER_SHA256` in host secrets. The server checks the code before it
queries any research records, unlocks only that browser session, and expires
access after eight hours. Rotating the digest also invalidates existing access
on the next rerun. In Live → Swing & LEAPS, unlock and choose a saved scan
session. This view never starts an on-demand provider request.
A separate Paper entry decisions table
shows the latest recorded change for each shortlisted ticker and comparison
book, including waiting states, blocked rules and simulated fills. Entries
stay marked Entered even after closing. This is not the full screener universe or
a replay of every poll. Sessions predating this journal do not have reconstructed
decisions. The standalone Paper Trading page still shows simulated results only.

## Private deployment

1. Deploy one tested revision to Streamlit and to the existing Paper worker.
   On Streamlit, only set `QD_SWING_PRIVATE_UI=true` in an owner-only/private
   app whose access is verified. This is a feature toggle, not authentication.
   Do not enable it on a public or shared app: on-demand search can consume your
   quota and the results can include private paper activity and licensed data.
2. On the Paper worker set `QD_SWING_ENABLED=true`. Use the same existing
   shared PostgreSQL journal; no new service or database is needed. The worker
   uses the current Tradytics key and existing entitlement: `scanner`, `market`,
   `options` and `signals` scopes; the latter two are used for research
   enrichment. Actual entitlement and response availability must be verified.
   Exact live option bid/ask comes via the existing Webull/Schwab market-data
   route; no brokerage order credentials are added. If quotes fail validation,
   the simulation keeps the shares baseline but skips the option leg.
3. Keep AI off on the first live smoke test. If approved data-use terms and
   existing OpenAI budget/credentials allow it, set `QD_SWING_AI_ENABLED=true`
   in that worker. Uses the existing OpenAI routine model and V3 spend caps;
   durable claims allow at most one closing shortlist and one conditional
   post-open update per trading day across tickers, with no automatic retry of
   an attempted model operation. News bodies/URLs are not sent to OpenAI.
4. Check Render for "Swing & LEAPS scanner enabled; separate simulation only."
   The new workspace should show the last verified completed screener date.
   The worker retries if the completed Tradytics scan has not published yet.
   An after-hours start can bootstrap a prior session. The paper section
   reports persisted entries only after actual rules have been met.
5. Roll back by setting `QD_SWING_ENABLED=false` and `QD_SWING_AI_ENABLED=false`
   in Render, and `QD_SWING_PRIVATE_UI=false` in Streamlit, then restart services
   as required. Leave the experiment and existing ledger history intact.

## Rules and limits in this version

- Per completed session, ranks up to 500 liquid stock/ETF/ADR screener rows,
  not a fixed ticker list. Users can inspect another covered ticker on demand.
  We use the provider's screener scan date, price, technicals, 5-day flow,
  popularity/liquidity and signal patterns. Compare with SPY and the available
  liquid sector cohort; do not treat flow, headline sentiment or the score as
  a win probability. LEAPS require a positive longer-term screen, weekly trend
  and limited fundamentals; reported valuation is context, not a price target.
- The scan starts 15 minutes after the exchange close, respecting half-days.
  During the next regular session, the worker checks recent completed 15-minute
  candles about every five minutes. Requires two consecutive closes above a
  frozen trigger, acceptable extension and next-bar open, known earnings
  calendar coverage for equities and no earnings through the next session.
  Missing/stale/ineligible input skips rather than forcing an entry.
- One test track adds a veto for high-impact post-scan news available by the
  trigger; same price/earnings gates apply to both cohorts. News classification
  is a headline keyword heuristic, not verification of materiality. Separate
  books compare returns, not recommendations; the initial signal is long-only.
- Shares are a bar-based approximation with 5 bps per side. LEAPS can add one
  exactly matched, current two-sided broker option quote with a maximum 15%
  bid/ask spread and configurable debit ceiling (default $1,000; hard ceiling
  $5,000). Matched shares may fill at a different time from the option, which
  is disclosed in the saved timestamps. LEAPS debit spreads are comparison-only
  in this revision, not simulated execution. Up to five open positions per
  horizon/rule track. Trades exit on completed 15-minute invalidation/target
  or 10 (Swing)/63 (LEAPS) exchange sessions. Gaps, missing quotes and corporate
  actions can change real fills; returns are experiments, not forward promises.
- AI reviews explain Watch/Wait/Pass at the shortlist level. The morning review
  is conditional on >=2% opening gap or a high-impact news category. The AI
  result cannot place, approve, or veto any simulated fill.

## Verification

`STREAMLIT_BROWSER_GATHER_USAGE_STATS=false` before testing. Run
`python -m pytest -q tests/test_swing_leaps.py tests/test_paper_abc_scheduler.py
tests/test_paper_dashboard.py tests/test_openai_intelligence.py`.
Fixtures stub providers and AI, cover two workspaces, dual cohorts, delayed
and stale inputs, scheduled review deduplication, simulated fills and exits.
Live entitlements, the first live scan, and first long-dated quote still need
a private deployment smoke test.
