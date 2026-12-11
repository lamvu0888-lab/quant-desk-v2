# Adaptive paper exits

The monitor evaluates SPY, SPX and QQQ against the 60-point entry threshold and the existing Early 3m and Standard 5m confirmation rules. Paper fills require the exact ranked option, a current worker heartbeat, verified remaining loss capacity and a fresh post-alert executable ask. A quote can become ineligible between ranking and the fill. Webull rechecks authorization periodically when the provider omits an absolute expiration time.

## Stops and execution

The Trade Plan selects the strategy reference before it ranks contracts. A higher low or lower high requires two confirmed pivots. Retests use a completed swing near the tested level. Sweeps use the reclaimed wick. Range reversals use the outside of the rejection wick and the range boundary. A three-candle pivot becomes available at the close of its right-hand candle. The entry buffer uses 0.10, 0.20, 0.30 or 0.50 times five-minute ATR for compression, normal, expansion or accelerating expansion respectively. These are initial research settings.

Contract Intelligence values the exact series at the stop and both targets. Its stressed stop valuation combines elapsed time, lower IV, a wider exit spread, extra slippage and round-trip fees. The worker rechecks price, size, spread and dollar capacity at entry. Paper entries are long single contracts only. The manual SPX vertical-spread scenario enforces a $300 maximum-loss review budget.

Set `QD_PAPER_TRADE_RISK` on the decision and paper processes to the same positive dollar amount. The initial paper run uses the upper test arm of $200. That amount also controls the per-position emergency bid liquidation threshold. Independent $100, $150 and $200 research books record their achievable size on the admitted series, their own capacity and their own exits. A lower primary budget restricts the opportunities seen by the other books. The standalone SPX/SPXW near-money paper strategy instead budgets 30% of entry premium, multiplied by contract multiplier and filled quantity. Original, Early and KLI share a $5,000 daily loss halt. Independent comparison books retain the $1,000 daily halt. The simulator limits new positions to two contracts and $5,000 debit including entry fees.

A structural breach or emergency loss queues liquidation on the first eligible bid. If only one contract is displayed, the rest wait for a subsequent quote. A gap, a missing quote or a delayed poll can produce a larger loss. Expiration without an executable bid leaves an unresolved position.

After one initial unit of underlying risk in favorable progress, a newly confirmed swing can tighten the stop. Expanding setups use 3m swings, other setups use 1m swings. Two contracts allow a TP1 partial. A single contract can run through TP1 during expansion. Stop revisions and queued fills survive a worker restart.

An early reversal exit needs two fully post-entry, nonoverlapping 3m observations with opposing Netflow and CVD, weakening price momentum and failed continuation, an opposing sweep, EMA deterioration or VWAP loss. A single opposing window can produce WATCH EXIT. Stalled moves can time out earlier based on strategy, DTE, theta, flow context and progress to TP1. The plan deadline and session close bound the holding period.

## Read the results

Market Overview shows managed stops on the price chart, then nearest-expiry gamma exposure and cumulative flow and momentum. Trade Plan shows its initial reference, buffer and targets. Paper Trading shows current stops, revisions, fills and risk. The worker journals management transitions for paper Discord alerts.

In Paper Trading turn off demo mode and select **Compare adaptive paper exits**. Group by ticker, strategy, DTE or entry regime. Figures use actual paper fills, commissions and the chosen additional slippage. Maximum drawdown uses realized fills. MFE and MAE use observed option bids. The matched historical-premium comparator uses the same admitted entry, series, quantity, underlying geometry and deadline, with the former premium rule applied to recorded bids. It excludes observation gaps over 90 seconds and incomplete simulated fills. Stop-outs followed by an observed TP1 are reported separately. Missing coverage can hide both target and stop touches.

The repository has no continuous synchronized historical bid/ask and underlying tape for calibrating the requested parameters. The worker collects paired observations during and after a paper trade through the plan deadline. Review out-of-sample sessions by 0DTE and later expirations before changing coefficients or selecting a budget. The price-path Monte Carlo can model candidate structural trails. Its option scenarios estimate price and IV risk. Future flow-driven exits, order-book depth and achieved fills require forward observation.

## Compatibility and rollback

The existing worker creates two additive tables, `qd_budget_trial` and `qd_exit_observation`. A dashboard using a separate read-only database role needs SELECT on those tables for the comparison. Previous closed rows keep their original outcomes. Existing open paper rows retain their recorded initial geometry. New entries require a priced structural stop.

Run `python -m pytest -q` from the repository. For the database integration tests, point `QUANT_DESK_TEST_PG_DSN` and `SCHWAB_TEST_PG_DSN` at a disposable PostgreSQL instance. These variables are for testing only.

Before merging, closing the review branch or pull request leaves production on its current revision. After a merge, let open simulated positions settle, revert the adaptive-exits commit or use GitHub's **Revert** on the merged pull request, then redeploy the previous worker and dashboard code together. Retain the journal and its additive tables for the audit history.
