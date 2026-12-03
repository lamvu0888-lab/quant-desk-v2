# Quant Desk paper validation

Use this checklist to distinguish market-data, strategy, and simulated-fill
problems. It is a read-only verification procedure. Do not change risk limits,
paper-mode settings or Discord state to make a check pass. Do not place orders,
trigger a paid review, replay historical entries, or print credentials or DSNs.

## 1. Verify the deployed writer and journal

- Record the Eastern session date, the deployed revision of each service being
  checked, its start command, and its status. A GitHub merge is not evidence
  that a worker has deployed. Keep a suspended Discord monitor suspended.
- On the existing Paper worker, check the startup logs for a shared-journal
  connection and the expected mode. `Paper session review enabled` marks the
  read/record lane. `Paper A/B/C scheduler enabled … plans only` marks the
  display planner, not an entry producer. Check presence of required secrets
  and the states of non-secret feature flags, never their secret values.
- Verify two advancing Paper heartbeats in the non-demo dashboard or its
  journal. Confirm both dashboards read the intended shared journal by matching
  current dated journal observations. A heartbeat proves the Paper process is
  alive, not that another process is creating candidates.
- Check the most recent watch permissions for the ticker. An existing but empty
  permissions record is not the same as no record. Check monitoring, paper,
  history, ML and AI permissions separately.

## 2. Follow one qualifying setup through the system

| Checkpoint | Evidence to retain |
| --- | --- |
| Inputs ready | Exact ticker/session; same-provider underlying quote and completed candles; quote timestamp synchronized to the required setup close (the current gate allows a five-second lead); fresh, correctly scoped flow when needed for entry. SPX futures context is a labeled proxy, not an SPX cash quote or option chain. |
| A/B/C planning | Check the saved job state and plan history. Distinguish no job, a pending first plan, and a pending revision with an earlier ready plan. A plan can be saved without directional flow and does not imply an entry. |
| Research observation | Count directional scans and feed-health records separately. Record wait reasons and coverage. The Paper observation lane does not perform final contract selection, risk sizing, or candidate submission. |
| Entry candidate | Identify the configured producer and inspect the dated candidate event and its disposition. In the monitor-driven path, Standard ingestion requires an entry ID plus acknowledged Discord delivery or explicit paper-only routing; Early uses its own event. A plans-only worker need not produce either. |
| Simulated execution | Match the candidate to the Paper ledger. Distinguish pending, skipped, open, closed and unresolved. Verify the exact intended contract, current executable broker quote and the recorded skip or fill time. An observed chain, modeled price, plan, or candidate is not a fill. |

For SPX, verify exact cash quote and candle readiness first. Keep any ES/MES
context explicitly labeled; never substitute futures levels for SPX execution
levels. If bars, quote, or contract data are missing, report which feed gate
failed rather than weakening the gate or labeling a missed trade. Do not force
a trade just to check the path. If no setup qualifies, verify the wait evidence
and defer fill verification to the next naturally eligible opportunity.

## 3. Review the after-close evidence

- In AI Learning, confirm the latest completed report matches the intended
  Eastern session and detector configuration. Normal eligible stage times are
  close +15 minutes for the report, +30 for challenger training, +45 for paid
  aggregate feedback, and +60 for proposal replay. Inspect the actual stage
  status; flags, permissions, eligible samples and budget can prevent a run.
  The broker/AI plan path and the paid aggregate feedback path are separate.
- Distinguish the local baseline-fill review (at least 60 eligible closed trades
  across eight sessions per ticker) from V3 challenger training (at least 20
  comparable sessions and 500 eligible, nonambiguous five-minute origins per
  ticker). An empty session, a feed gap, and an underpowered sample are different
  outcomes. Do not add fills from comparison books that share the same entry.
- Holdout or walk-forward scores measure performance on available samples.
  They do not establish executable profitability. Evaluate options on matched
  bid/ask and timestamp evidence with fees and slippage, and maintain an
  unchanged comparison baseline. Log a proposed adjustment and test it in
  forward paper evaluation before considering any change; do not promote it
  on a promising result from one session.

## Focused Trade Plan and opening KLI

The Trade Plan headline is a read-only recommendation, not a new order router. It
prioritizes management of an actual open paper position. For new setups it
shows WAIT on qualified opposite directions; otherwise context can focus
KLI, a fresh recorded A/B/C candidate, confirmation by Movement, or the
Original strategy. Movement does not create an independent paper entry.
Draft A/B/C scenarios and raw Movement observations remain available under
Strategy details and history; neither can become a confirmed entry on its own.

For live acceptance, separately verify the hosted Streamlit tab, the Render
Paper worker's deployed revision and startup, and one session's stored KLI
observations for a ticker with explicit monitor and paper permissions. A
strategy selector or a scan is not evidence of a fill. Check the paper journal
for exact ticker, strategy, source, fill status, and any skip reason. No real
orders are involved.
