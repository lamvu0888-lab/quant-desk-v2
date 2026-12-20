# Dot — Topstep local worker handoff

Vu has authorized installation and offline/read-only testing of this separate Topstep futures project. Preserve Vanquish, all existing Quant Desk installations and all previous evidence. No production database, hosting, settings changes, or order submission in this conformance package.

## A — Install now
1. Download QD_Topstep_Local_T1T2.zip from Library. Extract in a fresh folder. Do not overwrite an existing environment.
2. Activate the existing Quant Desk Python interpreter in that folder. Do not install or upgrade dependencies without permission.
3. Run `python -I Check.py`. Require all checksums and all offline tests pass. Stop on any failure; preserve output.
4. Run `Run-Simulation.cmd`. Require all eight synthetic lifecycle cases pass. Save the Summary.json and eight case JSON files. No retry after failure.
5. Run `python -I Review.py`. Run `Run-Practice.cmd`; require LOCKED status and no requests (expected exit code 3).
6. Return only sanitized Summary.json and review/check outputs to Work. Keep SQLite locally.

## B — Read-only verification
Start only when Vu has an active API subscription and authorizes private account inspection. During a tradable session (coordinate with Monday Vanquish testing; do not touch Vanquish), run Run-Observer.cmd.
- Vu enters username and API key privately. Never ask for these in chat.
- Vu selects the actual Practice account, verify it visually in TopstepX; do not change any setting.
- Require only Practice account and exact active MES/MNQ contract resolution.
- Require real-time quote updates and affirmative simulated account event. If not received, do not invent the flag or retry.
- Inspect the account's risk settings visually, without changes, and report whether it uses Auto OCO Brackets or Position Brackets. Do not disclose account IDs, login, token, balance, or other personal information.
- Verify Windows clock status with `w32tm /query /status` (read-only), do not change settings. Record whether synchronization is confirmed; do not publish the NTP server or host names.
- Return only sanitized summary and bracket-mode observation. If market is closed or no quote/account event, mark incomplete and preserve evidence.
- Do not run local-strategy history until bar start/end timestamp semantics are independently verified against actual platform closed candles.
- No practice order submissions are implemented or permitted in this version. Ask Work to review actual schema and protective order support before the next gated end-to-end order phase.

The existing options mirror is untouched. The new futures research relay is not deployed yet. Do not connect Run-Research.cmd to the Phase 8 options mirror.
