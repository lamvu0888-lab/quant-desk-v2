# Tradytics movement replay

Run this comparison offline after the close. It reads private files and prints JSON to standard output. The paper worker never imports this module. It cannot send alerts, request quotes, run AI, change thresholds, promote a rule or write to the journal.

## Run the comparison

Use authorized exports for one session or a continuous set of sessions. Keep exports, raw books and per-origin outputs outside the repository. The example assumes the files are already available in a private directory.

```sh
python tradytics_shadow.py /private/scans.jsonl
python tradytics_shadow.py /private/scans.jsonl --gamma /private/gamma.jsonl --details
```

The journal input uses one JSON object per line with `id`, `kind`, `scope` (session date), `symbol`, `origin` and `payload`. The payload may be a JSON object or the original JSON text. Export both `v3_scan` and `paper_cash_history` from `qd25_observation`. Do not filter on score, candidate, outcome or forecast. Preserve all provider and decision timestamps including timezone offsets.

The optional gamma input is the private collector's current SPX 0DTE strike sample, with `received_at`, `data`, `meta` and `transport` (`rest` by default, or `stream` for an independently recorded, matching frame). The [provider schema](https://tradytics.com/docs/options-positioning/options-exposure-0dte) distinguishes SPX strike runs from timelines and ETF estimates. Only contemporaneous SPX strike receipts qualify. Historical lookups cannot supply a fabricated receipt. A blank file is valid and yields zero matched observations.

## Read the output

- **Coverage.** Keep the first valid, live scan in each ticker and closed minute before looking for outcomes. Check candle receipt, decision and processed time against that minute. Require a complete, validated, same-source cash archive for labels. Count duplicated scans, incomplete sources, price gaps and unresolved first touches separately. The exchange calendar sets the regular-session boundaries, including shortened days. Daily results separate session, ticker, model version and sensitivity. A missing ticker with no valid scan contributes no cohort.
- **Baseline.** Compare saved directional ignition or expansion warnings against the same warnings plus pressure with aligned acceleration in the last completed one-minute flow bin. The extra-only row isolates the cost of new alerts. Missing flow cannot remove a baseline warning.
- **Flip comparison.** On matched origins only, compare the baseline and flow variant against a third policy adding pressure when two distinct SPX dealer runs show a spot crossing of the earlier flip in the same direction. The gamma sign alone never supplies a directional call. The latest spot and run must be within 60 seconds of the decision. Prior model time must be within 60 seconds of that run, with advancing spot time and the same recorded model. A second receipt of the same run cannot establish movement. Conflicting versions of a run are unusable once observed.
- **Outcomes.** Inspect only the next five complete one-minute cash bars after the decision minute. Record which side of the frozen V3 band is touched first. Exclude next opens already on or beyond a boundary and first-touch bars hitting both sides. Precision includes warnings with neither side touched. Recall divides correct warnings by all unambiguous hits. Paired lead times compare first correct warnings sharing the same session, ticker, source, scope, model, mode, direction and hit minute. Bands may differ. A positive median means pressure led the baseline in those pairs.
- **Independent windows.** Inspect all fixed five-minute cash intervals separately by ticker, day and broker. The 20 basis point absolute open-to-close threshold matches the existing drought audit. A missing scan leaves coverage incomplete. Only five observed silent baseline minutes identify an unflagged window. The immediately preceding minute is reported separately. Several brokers can describe one economic move.
- **Context.** Compare signed and absolute returns separately. Gamma sign, sign changes, prior flip crossings, wall room, volume relative to the saved window median, compression, breakout and sweep categories overlap. Wall room measures distance from the recorded cash close to the directional wall in frozen band widths. Negative room, absent levels and missing observations stay unknown. CVD divergence compares the recorded last-minute footprint delta against price velocity. The separate SPX proxy uses the aligned sampled ES/MES composite. Sampled flow is an estimate. No bid/ask footprint is reconstructed.
- **Timing.** Saved versus fast ages use paired scans. REST versus stream compares earliest receipts for the same timestamp, model, spot, spot time, net gamma and walls/flip. Positive REST-minus-stream values indicate earlier stream receipt. This comparison measures receipt differences, independent of the HTTP round-trip metric. It cannot infer missing transport performance.

These are descriptive cash outcomes. Overlapping windows are dependent. Option profitability remains unverified without matched contract, venue, sizes, post-reservation quotes, risk, spread, fees, slippage and exits. Freeze the rules before evaluating future sessions. Review missingness and holdout results by session before considering any separate changes.

## Verification and rollback

Run `python -m pytest -q tests/test_tradytics_shadow.py`. The fixtures exercise a native V3 recorder and temporary SQLite journal, read-only replay, incomplete inputs, delayed or conflicting gamma, future receipts, crossing direction, short sessions and paired timing. Stop invoking the CLI to retire the comparison. No database migration or strategy rollback is required.
