# TopstepX local Practice observer — first phase

**Read-only, manual, local PC. No order methods.** The existing MES/MNQ research
worker continues running in Render; no changes to its entry, exit, sizing, trading
session, or risk rules. The public paper dashboard displays only its independent
simulation books. Do not put actual Topstep account information in that public
view.

Topstep's official API documentation and rules were checked on 2026-12-20:
- https://help.topstep.com/en/articles/11187768-topstepx-api-access
- https://help.topstep.com/en/articles/8284134-practice-account
- https://gateway.docs.projectx.com/docs/getting-started/authenticate/authenticate-api-key/
- https://gateway.docs.projectx.com/docs/api-reference/account/search-accounts/
- https://gateway.docs.projectx.com/docs/api-reference/market-data/search-contracts/
- https://gateway.docs.projectx.com/docs/api-reference/positions/search-open-positions/
- https://gateway.docs.projectx.com/docs/realtime/

## Local Windows preparation
Use the existing Quant Desk Python environment and run from the repository root:
```powershell
python -m pytest -q tests/test_topstep_readonly.py tests/test_futures_position_tables.py
python -m topstep_lab.readonly
```
Run the second command only after independently setting up TopstepX API access,
activating your Practice account, and authorizing a read-only inspection. Enter
the username and API key directly in the console; the key is hidden. Do not paste
keys into ChatGPT, GitHub, Render environment variables, or logs. The key itself
grants broad trading access, although this observer implements no order methods.

Select the visible Practice account from the local list. The CLI takes a single
snapshot and exits. It refuses other account labels or a returned live flag,
matches positions against exact API contract IDs for MES/MNQ, and reports
unmatched positions separately. No credential storage, cloud upload, remote
listener, retry on ambiguous failure, or order submission. Actual account schema
and contract identity still need read-only verification on the PC.

## Later phases — not enabled
- Local user/market SignalR read-only feeds, exact account and contract identity,
  rollover, reconciliation and stale data handling.
- Reuse the same futures strategy functions locally with verified local market
  inputs; compare decisions to Render's research results separately.
- Use the paper book as a benchmark, not as broker order instructions. A remote
  signal that triggers order endpoints is outside Topstep's published policy.
  Render can publish alerts for manual review and accept sanitized observations
  of completed events, but cannot determine or transmit automated orders.
- Topstep-specific session cutoff, drawdown and position constraints, strategy
  arbitration, order lifecycle, emergency stop, and test evidence before any
  separately authorized Practice-only execution integration.
- Never enable Trading Combine, Express Funded, Live Funded, or other real
  execution through this observer. Keep real/funded execution disabled.

No API key, subscription purchase, external account read, or live API test was
performed during development.
