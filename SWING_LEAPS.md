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
On the main app, open Live → Swing & LEAPS and select a saved scan session.
This public, read-only view shows Quant Desk's derived shortlist and catalyst
categories, not the underlying provider feeds, signals, headlines, or quotes.
It never starts an on-demand provider request and does not require an access code.
A separate Paper entry decisions table
shows the latest recorded change for each shortlisted ticker and comparison
book, including waiting states, blocked rules and simulated fills. Entries
stay marked Entered even after closing. This is not the full screener universe or
a replay of every poll. Sessions predating this journal do not have reconstructed
decisions. The standalone Paper Trading page still shows simulated results only.

## Private deployment

1. Deploy one tested revision to Streamlit and to the existing Paper worker.
   The public main app shows saved summaries only. The standalone Paper app's
   existing results toggle remains unchanged by the main workspace.
2. On the Paper worker set `QD_SWING_ENABLED=true`. Use the same existing
   shared PostgreSQL journal; no new service or database is needed. The worker
   uses the current Tradytics key and existing entitlement: `scanner`, `market`,
   `options` and `signals` scopes; the latter two are used for research
   enrichment. Actual entitlement and response availability must be verified.
   Exact live option bid/ask comes via the existing Webull/Schwab market-data
   route; no brokerage order credentials are added. If the exact contract or quotes fail validation,
   the decision is a skip, not a share entry.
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
- New entries are long calls only: Swing research looks 21–60 calendar days
  out, and LEAPS looks 365–850 days out. An exact broker bid/ask must pass
  freshness and the 15% spread limit. Debit spreads remain research-only.
  Stock prices determine triggers and exits but no new share trades are opened.
  Historical share records are retained and labeled, not converted.
- Each independent rule book has $20,000 of combined open Swing and LEAPS
  option debit including entry fees, and up to five positions per horizon.
  The intraday book is unchanged. The optional AI review recommends a per-ticker
  full-loss budget. It can constrain a call to less than the available debit,
  never override the cap or deterministic gates. If no valid recommendation
  exists, the conservative per-position fallback is $1,000 including the
  entry fee. Recommendations use existing close and conditional morning
  slots and never cause a new call on each poll.
- Options exit on executable bids after a completed 15-minute invalidation or
  target, or 10 (Swing)/63 (LEAPS) exchange sessions. Missing option quotes are
  not filled synthetically; losing the entire debit is possible.

## Verification

`STREAMLIT_BROWSER_GATHER_USAGE_STATS=false` before testing. Run
`python -m pytest -q tests/test_swing_leaps.py tests/test_paper_abc_scheduler.py
tests/test_paper_dashboard.py tests/test_openai_intelligence.py`.
Fixtures stub providers and AI, cover two workspaces, dual cohorts, delayed
and stale inputs, scheduled review deduplication, simulated fills and exits.
Live entitlements, the first live scan, and first long-dated quote still need
a private deployment smoke test.
