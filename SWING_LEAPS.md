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

- The automatic watchlist uses the same [13 symbols as Smart Money Flow](docs/MARKET_WORKSPACE.md#smart-money-flow).
  The ten companies are AAPL, MSFT, NVDA, GOOGL, AMZN, AVGO, META, LLY, BRK.B and TSLA.
  SPY and QQQ can qualify for Swing. LEAPS requires company fundamentals.
  Cash SPX appears in flow and coverage only. The 500-row reference sample still
  provides sector context. Only eligible watchlist names can make the top five
  in each horizon. Missing screener rows are checked by exact ticker.
- **Watchlist coverage** shows saved blockers by symbol. Older scans retain
  their original names. Only the overlap can produce new entries. Previously
  opened positions remain under exit management. Legacy share simulations
  stay separate from option results and do not consume option slots.
- Tradytics supplies screen, signals, news, earnings and optional listing dates.
  LEAPS weekly trend uses at least 20 completed prior weeks of Schwab daily
  history, including the actual final session of a holiday week. Missing weekly
  inputs are flagged separately from a failed trend.
- The scan starts 15 minutes after the exchange close, respecting half-days.
  During the next regular session, the worker checks recent completed 15-minute
  candles about every five minutes from 9:45 to 11:30 a.m. ET for entries.
  Each 15-minute candle needs continuous regular-session minutes from a single
  source, first Schwab then eligible Webull history. The setup requires two consecutive closes above a
  frozen trigger, acceptable extension and next-bar open, known earnings
  calendar coverage for equities and no earnings through the next session.
  Missing/stale/ineligible input skips rather than forcing an entry.
- One test track adds a veto for high-impact post-scan news available by the
  trigger; same price/earnings gates apply to both cohorts. News classification
  is a headline keyword heuristic, not verification of materiality. Separate
  books compare returns, not recommendations; the initial signal is long-only.
- New entries are long calls only: Swing research looks 21–60 calendar days
  out, and LEAPS looks 365–850 days out. Each horizon samples up to the first
  three verified expirations in range. Research uses Schwab with Webull fallback.
  It requires a verified chain and quotes less than 120 seconds old at the
  close or at the intraday research time. The worker checks calendar days to
  expiration again on the entry date and uses any remaining eligible alternatives
  in rank order. If discovery failed or all valid choices have aged out, a
  confirmed setup can retry discovery once per worker session with the same
  frozen levels. A successful empty search does not trigger a retry.
- The separate execution book requires the exact contract, a quote after the
  entry bar closes, a valid receipt time, displayed size on both sides, a maximum
  quote age of 30 seconds and a spread of at most 15% of ask. The Swing thread
  can wait up to three seconds for an outstanding Schwab book via cache-only
  reads. The simulator pays the ask and takes the bid on exit with a $0.65 fee
  each way. Debit spreads remain research-only.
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
- A $5,000 daily loss halts new paper entries in the affected rule book for
  the rest of that ET session, including after a restart. The worker checks
  realized option losses and net P/L including open positions at fresh bids.
  Overnight positions use their last verified bid mark from an earlier session
  as the baseline. A position without an earlier mark uses its original cost.
  Missing current bids pause new entries. The spread and fees of a new fill
  must fit inside the remaining daily loss capacity. Exit checks continue.
  Quotes can move between checks, so losses can exceed the halt threshold.
- Options exit on executable bids after a completed 15-minute invalidation or
  target, or 10 (Swing)/63 (LEAPS) exchange sessions. The worker checks the
  final candle after the regular or early close and can recover that check
  before the next open. A closing signal stays pending until a regular-session
  check finds a fresh executable bid. The entire debit can be lost.

## Verification

`STREAMLIT_BROWSER_GATHER_USAGE_STATS=false` before testing. Run
`python -m pytest -q tests/test_swing*.py tests/test_leaps_expiration_calendar.py tests/test_paper_abc_scheduler.py
tests/test_paper_dashboard.py tests/test_openai_intelligence.py`.
Fixtures stub providers and AI, cover two workspaces, dual cohorts, delayed
and stale inputs, scheduled review deduplication, simulated fills and exits.
Live entitlements, the first live scan, and first long-dated quote still need
a private deployment smoke test.


## Release checks

After an approved deployment, compare the first saved watchlist coverage and
broker statuses with the worker revision. Distinguish unavailable input from
a failed setup, a budget skip and a simulated option fill. A valid session can
have zero fills. To roll back this release, restore the previous worker and
dashboard revisions together. Keep the original journal and configuration.
