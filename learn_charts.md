## Overview

### Chart studies and timeframe trends

Start with the 5-minute EMA trend, then compare the 1-minute and 3-minute readings to see whether the shorter moves agree. On a 1-minute or 3-minute chart, select **5m EMA 21 overlay** to see the last confirmed 5-minute average at each candle close. A missing close flags a gap in the expected session data. The trend strip is a chart reading, independent of the Trade Plan’s entry checklist.

Use **Price chart style** to switch between candles, hollow up candles, OHLC bars, the closing-price line, and Heikin-Ashi. Heikin-Ashi smooths the candle body. Exact trigger prices come from the underlying.

Tap the arrow next to **Price & large orders** to open **Price chart filters**. Choose a study under **Price overlays** and tap **Apply**. **Opening range** draws the high and low once the first 15 regular-session minutes have closed. **Highest-volume anchored VWAP** tracks an estimated average price paid since the largest completed volume minute so far. A larger volume minute resets the anchor going forward. Cash SPX does not have share volume. **Confirmed swing levels** mark a local high or low after two completed bars on either side establish it. The level first appears when the second confirming candle closes. **Bollinger bands** show two population standard deviations around a 20-close moving average.

Use the **Momentum pane** for **RSI**, which compares the size of recent gains and losses, or **MACD**, which shows the separation of two moving averages alongside its signal line. All three price-derived studies use the chart’s selected timeframe. Indicator readings start once enough completed bars are available.

### Market overview and Entry Command Center

**What you see.** The top row shows the selected ticker, price, net premium, net gamma and IV rank. Open the setup line for the score and the reason for the current status. Check **Data sources** for coverage and timestamps.

**Look for.** Start with the source clocks and session state. Check whether 5-minute direction agrees with the 3-minute structure and 1-minute timing. Use the sidebar to open Trade Plan for entry conditions. Check whether the latest price and flow closes describe the same period.

**Example.** A rising 1-minute reading inside a neutral 5-minute range is a reason to watch the range high. If the next opposing level leaves little room above the trigger, the plan can still show AVOID. The evidence score summarizes rule agreement and carries no probability units.

### Price action and large-order overlays

**What you see.** Horizontal position is candle time, and the right scale is underlying price. The candle body spans open to close, and the wick spans low to high. The lower panel shows share volume when available. VWAP is volume-weighted session price. The chart can label a candle-based estimate when native VWAP is unavailable. Dashed price levels and optional C/P markers add context.

**Look for.** The blue EMA 9 responds faster than the gold EMA 21. For an uptrend, check that EMA 9 is above a rising EMA 21 and price holds above EMA 21. Reverse the reading for a downtrend. Tight or repeatedly crossing lines suggest a range. Use 5m for the bias, then use 1m or 3m to see whether price holds a pullback or breaks the nearby range. The gold diamond is a separately timestamped quote between closes. Hover a large print to see its option strike, expiry, premium and side.

**Example.** A wick above 760 followed by a close at 759.75 shows a rejection at that moment. A second close above 760 after a retest gives stronger evidence of acceptance. A call bubble near 760 may represent a different strike or a leg of a spread. Treat it as a prompt to inspect the tape.

### EMA 9/21 trend and entry timing

**What you see.** A Discord **EMA 9/21 trend** message follows two consecutive 3m closes beyond both EMAs in the same direction. **Move watch** reports a quick price change. The **Trade Plan** separately checks 5m trend, aligned 5m flow, the underlying quote, and risk to the next price level.

**Look for.** On a bullish pullback, watch the area between EMA 9 and 21 for price to stabilize. A completed 1m candle testing that area and closing back above EMA 9 supports continuation. On a bearish pullback, watch for rejection and a close back below EMA 9. Wait for the broad 5m bias to agree if the 3m alert arrived first.

**Example.** A 3m trend turns up while the 5m EMAs are still falling. On the next pullback, see whether the 3m EMA 21 holds. If price keeps rising but the next resistance is close, check how much room remains to the Trade Plan target.

### Overview flow snapshot

**What you see.** The compact cumulative premium line summarizes the loaded session. The larger chart adds interval net premium and momentum, with price on a separate axis when supplied.

**Look for.** Read the newest completed bar first, then compare the line's slope with the last several bars. A positive running total can coexist with recent selling pressure. Use the detailed Flow & Bubbles view to check scope and time alignment before treating a divergence as meaningful.

**Example.** Cumulative flow stays at +$8M after dropping from +$12M. The session is still net positive, but the latest $4M deterioration matters more for immediate timing.

### Near-spot 0DTE net gamma

**What you see.** Bars show modeled net gamma at each visible strike. The strike is on the horizontal axis, net exposure is on the vertical axis in the displayed units, and dotted lines mark spot and a modeled flip when available. Verify the expiration shown if the dashboard used the next listed date.

**Look for.** Identify the nearest large absolute bars on both sides of spot. Compare the distance to the next wall with the setup's target distance. Use the source timestamp and scope when comparing with the full exposure view.

**Example.** A long trigger at 760 with a large modeled strike at 761 gives one point of room before that area. Observe whether price closes through 761, stalls there, or rejects. The strike is a reference, and outcomes depend on actual price and flow.

### Estimated share-volume CVD

**What you see.** The upper line accumulates signed share volume through the session. Lower bars show signed volume by interval. The dashboard estimates sign from completed price candles. For SPX, select SPY to compare share activity or ES/MES to view futures contracts. The futures chart shows contract volume, with footprint CVD when Webull supplies usable buy and sell quantities for the displayed contract.

**Look for.** Compare the line's slope and recent signed bars with underlying price. Rising price and rising CVD support broad directional activity in that ticker. If price makes a new high while CVD weakens, look for a failed retest or renewed activity before drawing a conclusion.

**Example.** An up minute with 100,000 shares and a down minute with 70,000 contribute an estimated +30,000 shares. Candle direction assigns the whole minute's volume, so the chart cannot identify which individual trades lifted the offer.

## Movement Detector

### Movement status and next action

The headline stays WAIT until the raw direction and a qualified Trade Plan agree on fresh, completed price and flow evidence. An opposite direction cannot replace a confirmed setup on the same completed bar. Raw PRESSURE, IGNITION, EXPANSION, EXHAUSTION and FAILED MOVE remain visible as research, not contract signals. An independent range reversal can still qualify through Trade Plan.

### Evidence behind the move

The seven 0–100 readings summarize readiness, buying pressure, selling pressure, ignition, continuation, exhaustion and data confidence. They are evidence scores. Read the checklist for the inputs that contributed, their source times, conflicting evidence and what needs to change. Model-based dealer positioning describes potential amplification or damping. An ES/MES footprint for SPX measures futures activity. Missing directional flow stays unavailable.

### Price and pressure history

Use the chart to compare movement transitions with completed prices and the direction of subsequent pressure. A warning may arrive while an executable contract quote is still missing. Read the Trade Plan qualification reason before interpreting a marker as an entry. Compare timeframes only where complete observations support the aggregation. Sparse observations and gaps limit comparisons. AI Learning holds historical V2 and V3 performance.

### Levels and scenarios

A trigger or invalidation refers to the underlying price. A projected movement barrier is a volatility-scaled scenario boundary. It carries a time horizon and does not establish the probability of hitting that price. When levels or a qualifying setup are unavailable, wait for fresh structure. A synthetic preview illustrates the interface and has no live market status.

## Options Flow

### Net premium timeline and flow acceleration

**What you see.** The top panel accumulates directional net premium and optional net calls and net puts. Price uses its own axis when available. The middle bars are interval net dollars. The bottom bars compare the average of the latest three consecutive intervals with the preceding three. Amber diamonds can flag price/flow disagreement on the 5-minute view.

**Look for.** Match ticker, expiry scope, session and interval. Look for recent flow acceleration with price follow-through. Compare the newest interval values with the cumulative line so old activity does not dominate your read. A gap in consecutive intervals can leave momentum unavailable.

**Example.** +$6M net call premium and −$2M net put premium contribute +$8M directional net under the displayed convention. Positive flow into a falling price is a divergence to investigate. Possible explanations include hedging, mixed strategies or timing differences.

### Flow bubble chart and executed tape

**What you see.** Bubbles are placed by trade time and matched underlying price. Size represents premium, C/P denotes call/put, and filled/hollow indicates classified buy/sell. Open the tape for actual contract details, filters and quote-side review. Review points describe tape characteristics.

**Look for.** Inspect repeated prints at the same expiry and nearby strikes, with checked side and clean single-leg classification when available. Compare what price did after the print. Check the loaded sample size and filters if nothing appears.

**Example.** A large hollow P is an estimated put sale. One such print can be a spread leg, closing trade or hedge. Repeated qualifying prints and a price level that holds provide more context than bubble size alone.

### Directional premium in the loaded tape

**What you see.** The lines accumulate bullish premium, bearish premium and their signed net from loaded, side-checked prints. Filters and the recent-tape limit define the sample.

**Look for.** Compare the slopes after narrowing to the maturity or minimum premium you care about. Cross-check with the provider's aggregate timeline before making session-wide claims. Recheck filters when the two views differ.

**Example.** A large bullish tape net with flat aggregate flow can mean activity concentrates in the selected trades or expiration. The views may cover different prints.

### Contract-volume delta

**What you see.** The line accumulates bought minus sold option contracts. Lower bars show signed contract volume by interval in the loaded sample.

**Look for.** Use the chart to identify a shift in classified buying versus selling. Read contract type, expiry and directional premium alongside it. Compare like-for-like samples.

**Example.** Buying 100 puts adds +100 contracts while contributing bearish directional premium. Buying 100 calls adds the same contract volume with a different directional interpretation.

## Money Map

### Money Map treemap

**What you see.** Tile area is absolute directional net premium for a ticker or group. Green and red indicate opposite net directions. Color intensity reflects activity versus usual when the metric is available. The universe can be leaders, sectors or a watchlist.

**Look for.** Compare peer groups and ask whether a move has broad sector participation or centers on one name. Use the activity multiple to find smaller names with unusual activity relative to their own baseline. Open the ticker's price and flow views for confirmation.

**Example.** A +$30M tile in a large name and a +$8M tile at 4× usual in a smaller peer answer different questions. The larger tile dominates absolute net premium while the smaller name is more unusual relative to itself.

## Positioning

### Strike-by-expiration heat map

**Start at the spot arrow.** Each row is a strike. Compare the signed dollar reading across dates to see whether exposure is concentrated in one expiration. The All column comes from a separate all-expiration request. In Gamma, the outlined cells identify up to two strikes in the selected scope. Green **Brake** marks positive gamma where hedging might slow a move. Purple **Amplifier** marks negative gamma where a move could accelerate in either direction.

**Example.** With spot at 701.54, a brake at 702 and an amplifier at 700 describe two different places to watch. A rally toward 702 could lose momentum. A move through 700 could gain speed if price and flow confirm. These are modeled exposures. The table below the map shows each column’s observation time and totals for all available strikes on each side of spot.

**On the candles.** In Overview, open **Price & large orders**, select **Gamma brake / amplifier** and tap **Apply**. The labels use the sidebar expiration and appear when the strike fits the intraday chart. Switch to Vanna in the heat map to inspect modeled delta sensitivity per IV point.

### Hedge-pressure heatmap and scenario table

**What you see.** The horizontal axis is hypothetical spot, the vertical axis is the IV shock in percentage points, and the selected horizon supplies elapsed time. The color/hover value is estimated hedge demand in share-equivalents or SPX index-equivalents. Positive values represent modeled buying. The map uses combined gamma, vanna and charm when compatible inputs exist, and otherwise labels a gamma-only map.

**Look for.** Start at current spot and zero IV shock. Compare neighboring price scenarios and test a plausible IV change. Check whether the sign survives a modest change in assumptions. In the table, identify which component drives the result. Review actual price and flow separately for confirmation.

**Example.** A selloff and +1 IV point can show estimated buying in the combined model while the gamma-only case shows selling. The sign depends on the scenario and available components. These values are model outputs and do not report executed hedges.

### Pressure timeline and scenario validation

**What you see.** One line records the flat-spot, flat-IV 5-minute scenario at each journal origin. The other estimates hedge units using subsequently observed spot with IV still held flat. Tables show available subsequent price outcomes and agreement counts.

**Look for.** Check that both traces refer to the same origin and that the outcome window has matured. Review several nonoverlapping observations and sample size before reading directional agreement. The conditional line still comes from the model.

**Example.** A flat scenario projects buying while the observed-spot proxy shows selling. This can mean the price move changed the modeled hedge requirement. It does not establish who traded or why.

### Gamma, vanna, charm and delta exposure profiles

**What you see.** The horizontal axis is strike or expiry. The vertical axis is modeled net exposure in the displayed unit. Spot and flip can appear for strike views. The optional split shows supported call/put components. Near-spot focus trims the visible strike window, while the top total can describe a broader scope.

**Look for.**
- **Gamma** measures how delta changes with spot. Focus on near-spot concentrations and compare net sign by expiry.
- **Vanna** measures how delta changes with IV. Compare the sign and magnitude per displayed IV point. Use an IV shock relevant to the chosen expiry.
- **Charm** measures how delta changes with elapsed time. Check the sign convention and per-day unit. Apply intraday scenarios within remaining session time.
- **Delta** measures the model's current directional exposure in its stated equivalent units. Review the current inventory proxy alongside gamma to distinguish level from sensitivity.

**Example.** Positive gamma concentrated in 0DTE can coexist with negative gamma in a later expiry. An all-expiry total can hide both. Compare using the same timestamp, source, units and scope before interpreting changes. Walls, flip and max pain are model references.

### Webull exposure comparison and option chain

**What you see.** The comparison has a Webull modeled strike chart when a sufficient fresh sample is available. The table shows source, timestamp, unit and scope. Option Chain lists strikes, bid/ask, IV, Greeks and volume/open interest where available.

**Look for.** Compare matched expiries and overlapping strikes first. Check Webull sample coverage and which source supplied the quote or model. In the chain, compare bid, ask, midpoint, quote age, spread, delta, IV and the contract's actual expiration and settlement terms. Open interest measures outstanding contracts and can have an older observation time than quotes.

**Example.** A $4.80 bid and $5.20 ask give a $5.00 midpoint and an 8% quoted width. A standard 100 multiplier makes the width $40 per contract. A fresh midpoint is still an indicative price. A scoped strike sample and a full-chain Tradytics model can legitimately produce different totals.

## Volatility

### IV Decision Center and expected move

**What you see.** The cards show selected-expiry ATM IV, trailing 20-session realized volatility, their ratio, the 30-day IV rank and percentile, and a provider or calculated move estimate. Remaining band appears only when a matching provider expiry and anchor are available.

**Look for.** Choose the actual expiration being evaluated. Compare like maturities and check the event calendar. IV rank measures where the 30-day benchmark sits in its historical range. Percentile measures how often readings were below today's reading. The app labels IV/RV at or below 0.85× low and at or above 1.20× rich. Those are comparison labels and offer no direction by themselves.

**Example.** ATM IV of 24% and realized volatility of 20% give 1.20×. A matching expected move of ±4 around 100 gives reference levels at 96 and 104. Spot at 103 leaves one point to the upper reference, which price can exceed.

### ATM IV term structure

**What you see.** Horizontal positions are expirations, and the vertical axis is annualized at-the-money IV. This is a cross-section at the current provider snapshot.

**Look for.** Identify event humps, front-end stress and unusually expensive maturities relative to nearby expirations. Compare the expiry before and after a known catalyst. When comparing far-dated options, verify coverage beyond the dates visible on the chart.

**Example.** IV rises from 24% in one expiry to 34% in the first expiry after earnings, then falls to 27% farther out. That pattern can be consistent with event premium concentrated in the nearer expiry. The curve does not determine event direction.

### 25-delta skew

**What you see.** Two lines show annualized put and call IV at roughly matched absolute delta for each expiry. The gap is put IV minus call IV in volatility points.

**Look for.** Compare the gap across nearby maturities and with the same maturity on earlier observations when available. Look for unusually costly downside protection or upside premium. Check whether the strikes you would actually trade show the same relationship.

**Example.** A 29% put IV and 24% call IV show +5 points of put skew. This tells you about relative premium at those deltas. The market can still rally.

### 30-day ATM IV versus 20-session realized volatility

**What you see.** The chart plots daily observations of annualized 30-day ATM IV and trailing 20-session realized volatility over the displayed history. The series measure forward-priced and backward-looking volatility respectively.

**Look for.** Check whether the gap is widening, narrowing or near its typical range. Review recent earnings, macro events or actual price shocks. Use the term structure or exact chain for the contract you are evaluating.

**Example.** IV at 30% and realized volatility at 19% can reflect an upcoming event outside the realized window. A historically wide gap by itself cannot establish that short volatility is attractive.

### Realized price regime and breadth panels

**What you see.** The regime panel uses completed 5-minute bars and can show annualized short-window realized volatility, range-width rank and share volume relative to the prior 20 bars. Breadth shows advancing and declining liquid stocks and equal-weight versus cap-weight index changes.

**Look for.** A rising range rank with volume expansion supports a move out of compression. Check whether participation is broad. For an index move carried by a few large stocks, treat weak breadth as context and watch whether the divergence persists.

**Example.** Cap-weighted S&P 500 rises while equal-weight declines and most names are down. The index can continue higher, with narrower participation than the headline move suggests.

## Dark Pool

### Off-exchange price profile and block flow

**What you see.** Horizontal bar length is reported off-exchange notional, and each row is a price bucket. The chart shows up to 12 leading levels by notional. The table groups off-exchange blocks into completed five-minute intervals. The dollar threshold applies to each block in an interval. The inferred net sums buying minus selling at the quoted sides. Individual executions cannot be reconstructed from these totals.

**Look for.** Locate clusters near present spot, especially around an independently identified range or prior high/low. Track the reaction on a return to the level. Check the reporting timestamp and scope. SPX itself has no share tape.

**Example.** A $120M bucket around 760 makes that area worth observing if spot returns there. An accepted break through 760 and a rejection at 760 imply different price behavior. The reported prints alone do not reveal the initiator or motive.

## Signals

### Contract mark history

**What you see.** The line plots available marks for the selected options contract against time. The detail panel identifies the contract, pattern, signal trades and ask-based entry when reported.

**Look for.** Verify symbol, strike, expiration and quote timestamps. Compare entry with later marks and settlement. Look at the observed bid and ask if available before interpreting marked returns as executable. Sparse points hide what happened between marks.

**Example.** A $2.00 ask-based entry and a later $2.60 mark represent a 30% marked gain. A $2.30 bid at that moment gives a different potential exit before fees.

### Provider signal performance

**What you see.** Provider aggregates describe historical patterns. Individual signal lists may include open or settled observations, depending on the selection.

**Look for.** Compare sample count, settlement status, median, mean and the period. Separate repeated patterns from duplicated prints. Check whether a few extreme results dominate the mean and whether the sample represents your expiry and hold period.

**Example.** A pattern with a +25% average and −5% median may depend on a few outliers. Compare it with a larger and more relevant settled sample before drawing conclusions.

## Trade Plan

### Range reversal at support or resistance

**What you see.** A qualifying sideways hour shows support, midpoint and resistance in Trade Plan. A support bounce points long. A resistance rejection points short.

**Look for.** A completed 3m candle rejects one edge and a later 1m close clears the rejection candle toward the middle. EMA 9/21 timing and two completed 5m options-flow intervals must turn inward. Check the stop beyond the edge and the available reward to TP1.

**Example.** In a range from 100 to 104 the midpoint is 102. If price has already reached 102, the earlier bounce at 100 has played out. Wait for a fresh setup.

### Entry conditions, risk geometry and quote check

**What you see.** Trade Plan displays directional evidence, blockers, entry or trigger, invalidation, stop, TP1/TP2 and any recorded transitions. The option quote panel shows matching contract information, spread, age and readiness when available.

**Look for.** Read the reason for the status. Verify ticker, expiry, side and the freshness of price, flow and the option. Measure the room to the first target and opposing wall after a realistic fill. Review the quote check and distinguish underlying risk from the option premium's dollar risk.

**Example.** A confirmed underlying break can still sit near an opposing level and have a wide quoted spread. Compare the expected net payoff after entry and exit friction. Worker transitions and Discord history describe recorded events and may have different timestamps.

## Forecast

### Price forecast fan chart

**What you see.** The horizontal axis is minutes from forecast start, and the vertical axis is underlying price. Shading shows pointwise 68% and 95% simulated ranges. The center line is the simulated median, and the dotted horizontal line is starting spot.

**Look for.** Compare the chosen horizon and width with a real support, stop or target. Review the model, source bars and available calibration. A pointwise range describes price at one time. For target-before-stop and fill-aware outcomes, use Trade probability.

**Example.** A 15-minute band of 758–762 around spot 760 places a 763 target beyond that band at minute 15. Some paths can touch 763 earlier and finish back inside the band. The endpoint band does not provide the touch probability.

### Trade probability, net payoff and stress tables

**What you see.** Tables compare entry methods on the same plan geometry, showing fill rate, conditional target and stop rates, modeled net P&L and downside. R normalizes the result by modeled risk. The full paper exit follows TP2, stop, invalidation or time limit. No fills count as zero in EV per opportunity.

**Look for.** Compare per-opportunity EV and EV when filled. Then review worst-tail outcomes, baseline and jump stress, and costs. In option mode check actual expiry, quoted legs, IV assumptions and the units per package. Model sampling intervals capture uncertainty inside the simulation's assumptions.

**Example.** A retest with +0.40R conditional EV and 25% fills gives +0.10R per opportunity under zero P&L on misses. An immediate method at +0.15R per opportunity ranks higher on that metric. Stress cases may change the ordering.

### Calibration and paper outcomes

**What you see.** Price forecast validation compares historical range coverage. The Validation view groups model probabilities, observed outcomes, Brier score, paper expectancy and drawdown. Historical replay and prospective worker records are distinct sources.

**Look for.** Compare predicted and observed frequencies in the same cohort, read the sample count and check baseline performance. A lower Brier score indicates better probability accuracy on the evaluated sample. Look for repeatability across sessions and regimes before relying on headline figures.

**Example.** If forecasts in a 60% band hit only 45% of the time, they overestimated outcomes on that sample. Ten observations provide weak evidence. Paper underlying returns omit contract-specific execution effects.

## Scanner

### Scanner rankings and filters

**What you see.** The table ranks names by selected metrics such as dollar premium, relative activity, IV or dark-pool value. The displayed provider snapshot uses all DTE.

**Look for.** Choose a ranking that matches your question. Use relative activity to spot an unusual name for itself and absolute dollars to see where the most premium is concentrated. Check the observation time, then open the actual ticker, expiry and chart.

**Example.** A large index ETF can lead total premium every day. A stock at three times its normal activity may be a more unusual research candidate. Confirm with price, catalyst timing and the actual options chain.

## TradingView

### Exported price levels

**What you see.** The export packages selected dashboard levels as a Pine indicator or JSON snapshot. The plotted lines refer to the chosen symbol and the export timestamp.

**Look for.** Apply the indicator to the matching underlying. Verify spot scale, expiry and source timestamp. Regenerate after a material refresh and compare the plotted levels with price behavior on the chart.

**Example.** A line at a 760 SPY strike cannot be plotted meaningfully on a 7,600 SPX cash chart. A previously exported gamma flip can also drift as exposure changes.

## Data Health

### Source comparison and data readiness

**What you see.** The tables show source price, market timestamp, age, provider status and request diagnostics. Separate lines show latest 1-minute price close, 5-minute flow close and Webull options coverage. Auto tries Schwab for cash SPX when configured, then Webull. Supported stocks and ETFs use Webull first, then Schwab. Tradytics can provide separate index references. Schwab shows a real-time entitlement and the market timestamp alongside completed regular-session candles. The Webull cash SPX route checks for a current completed candle with an explicit zero-delay response.

**Look for.** Check market time first, then provider status, matching expiry and session. For Webull options, compare usable two-sided quotes with returned coverage and verify SPXW separately for SPX. Distinguish closed session, a missing permission, a stale observation and a rate-limit cooldown.

**Example.** Webull SPY price can update while Tradytics flow is still on the last completed 5-minute bucket. A 1-minute watch may be useful, while the confirmation still waits for the aligned bucket. After the regular close, expired options can correctly show no usable quotes.

## Contracts

### Option premium timeline

Choose an actual listed series and a target time. Each dashed line is the result of repricing that contract along the chosen path to its payoff reference. Displayed Greeks use calendar days and IV percentage points. ETF exercise uses an American tree with continuous dividend yield. A cash-settled AM index contract uses its opening reference and can finish trading the prior session. Settlement depends on the official fixing. The research ranking compares conditional returns at a single target and arrival.

## Labs

### Choose a view
**Futures** shows MES and MNQ paper activity. **Backtests** compares historical results. **Prop firms** runs virtual evaluations. **Executor** shows connections, mock accounts and costs. **AI learning** reviews session evidence, strategy history and options models.

## Learning

### Daily learning evidence

The worker records original observations when recording is enabled. Reports compare V2 entry decisions and V3 movement warnings at the same observable origins. A label requires contiguous forward observations. A candle that touches both barriers first is ambiguous. Multiple horizons may overlap, so origin counts do not represent independent trades. Candidate performance and model feedback are research outputs.

## Swing & LEAPS

### Saved research and entry decisions

Select a completed scan and either Swing or LEAPS. Use the entry decision table to see which checks are pending or failed. Stock prices define the trigger and invalidation, but new paper trades require a valid option quote. The option contract, strike, expiry and Eastern fill time are shown when available.

### Open positions and trade history

Use the standalone Paper Trading dashboard to review simulated results and broker-quote timestamps. Older share simulations remain labeled as historical. Paper stops use setup invalidation or a verified bid at or below 70% of the actual option entry premium, whichever comes first. Dollar exposure, daily losses and daily trade count are uncapped. Gaps and missing quotes can cause a worse exit. Existing positions keep their normal exit checks.

## Market Warnings

### Read the two meters

The intraday scores describe pressure in the selected ticker on a scale from 0 to 100. A reading of 70 is the research warning threshold. It does not mean a 70% chance of a crash or rally. SPY and SPX represent much of the same market, so avoid counting agreement twice. Historical readings describe the last completed session.

### Compare dates and pressure

The separate three-session study compares past periods with similar five-day direction and range conditions. A conditional date refers to a 2% touch relative to the last completed close. The date stays blank when there are too few examples or insufficient evidence of an elevated rate. A touch can occur in either direction in the same period.

### Inspect false alarms

Choose a session to replay the price path against intraday scores. Archived candles cannot recreate missing real-time flow, gamma, volume or receipt times. Review the actual recorded scans separately. An alert can occur after a large move has already begun. Lead time measures time remaining until a 2% closing-minute move from a prior extreme, not time before the move began. This page never changes orders or entries.

## Chart Matches

### Read a live pattern

Choose SPX, SPY or QQQ, then open Chart Matches. During regular hours the reference ends at the latest verified cash minute. The 1m view uses 20 completed closes and the 3m view uses ten completed three-minute closes aligned to the open. If the current 3m candle is still building, the comparison uses the last completed one. Both views measure subsequent price changes from the displayed reference minute. Times are Eastern.

### Read the score

Each line is scaled to its own mean and standard deviation so different price levels can be compared. The search keeps one qualifying pattern per earlier session within 30 minutes of the reference time. A high score means the paths and available context resemble each other. It gives no probability of a winning trade.

Compare the EMA 9/21 trend, completed five-minute trend efficiency, position relative to VWAP and the frozen value area, cumulative volume delta pressure, options flow and gamma. Missing fields earn no points. SPX cash has no share volume. Its volume context requires synchronized futures evidence. Positive dealer gamma describes exposure and does not imply a bullish move.

### Inspect the next 15 minutes

Compare outcomes with the same time on earlier days, then switch the highlighted session. The forward lines track the underlying. They omit option spreads, execution timing and fees. Use the separate breakout comparison to check whether the latest one-minute close crossed the upper band and whether its trend filter agreed.

During regular hours, choose the same expiration scope as the saved scans to compare options data. After the close, choose a saved session and minute. Replay uses recorded 0 DTE options data where available. The options flow comparison uses signed pressure from one-minute or five-minute bins, or a blend when both are available. Reveal its later path only after inspecting the comparison. Archive bars can differ from what arrived in real time. This study cannot reserve or fill a trade.

### Chart Match Breakout in Trade Plan

The hosted worker scans for SPX, SPY and QQQ breakouts even when Trade Plan is closed. In Trade Plan, the on-screen study and the latest worker scan have separate timestamps. Watch the paper status to see whether the worker reserved a contract, filled it or rejected it. The browser and replay never submit orders. The other seven paper strategies retain their own rules.

The strategy starts at 10:00 a.m. ET and stops with 15 minutes remaining. The 1m and 3m charts must share at least three earlier dates with same-time returns available. On each chart at both horizons, two thirds of those dates must agree on direction and the median matched return minus that date's same-time return must favor that direction. Flat outcomes count in the denominator. The dates overlap across comparisons, so the four rows are not four independent samples.

WATCH also needs agreement from the last four completed 5m candles. A 1m close strictly through the preceding three candles' high or low confirms the breakout. The other edge invalidates it. The reference levels roll with each close. Outside regular hours, use the dated replay and reveal the outcome separately. The sample minimum and vote threshold are research settings. A confirmation provides no estimate of expected option profit.


Only a confirmed live breakout can reserve a simulated call for a long setup or a put for a short setup. The four required checks account for 60 points. Extra shared dates and stronger agreement can add up to 40. This rule score is experimental. It does not estimate the odds of winning.

Open **Paper Trading → Paper strategy → Chart Match Breakout** for reservations, fills, exit reasons and P/L. The independent book requires fresh monitor and paper permissions, a qualified risk-adjusted option, a fresh cash price still beyond the trigger, and a new executable quote with size at or below the ranked ask. It allows up to two simultaneous contracts. One position per ticker and a 10-minute reservation cooldown apply. A 30% premium stop can fill at a worse price if the market gaps.

Initial stops include a buffer beyond the opposite side of the setup. Targets start at two and three times the underlying distance from the signal close to the stop. The plan uses a 15-minute holding window, the standard paper exit checks and a verified exit bid. The worker can skip a confirmation for price, liquidity, session, cooldown, or risk reasons. Setting `QD_CHART_MATCH_PAPER_ENTRIES=false` pauses new entries and leaves exit management running.

Morning TradingView charts are a separate input to the A/B/C plan. Chart Match Breakout uses the verified regular-session broker feed. It does not require the extension or an AI request.

## Backtest Lab

Start with **Results**. Select SPX, SPY or QQQ, then choose one source of evidence. The forward paper ledger reports closed positions in dollars. Native replay follows the underlying in points. Profile replay estimates execution from recorded option books under its own historical policy. Switching sources changes the units and the eligible sample.

Use **Experiments** for entry delays, opening range confirmation, flow, gamma, contract expirations, missed setups and morning levels. Missing observations cannot establish whether an input helped. **Trade explorer** shows the recorded entry and exit and the session cash chart. A stop can fill beyond its trigger.

**Daily research** includes weekly and monthly summaries through the selected session. **Tradytics** lists suggested independent checks. Operators can copy a prompt and keep its QD identifier in the backtest. A later sync imports matched runs for review. **Inventory** distinguishes executable books from studies and older research. Nothing on this page can place a trade or promote a strategy.

## Execution Lab

Compare closed forward paper results with adverse premium shocks per side. Profit and loss includes existing paper fees. An assumed cost is a sensitivity test. Only recorded executable quotes can validate a delay or a different contract.

Use **Timeline** for mock acknowledgment and fill history on a connected private ledger. Data comes from the selected simulation only. No external destination is available. Review account limits, rejected orders and unresolved exits before reading a fill rate.

## Futures Trading Lab

### MES and MNQ paper books
Open Labs → Futures. The trade date is the day the session ends. Standard hours run from 6 PM the previous evening to 5 PM Eastern on weekdays, with shorter holiday sessions. The daily risk budget carries through midnight. Choose a contract and trade date. Check the archived contract, bar coverage and the timestamp of the last worker update before comparing strategies. Paper fills use observed two-sided quotes. Bar replay uses a model. Each strategy has its own budget and its own P/L.

The separate Paper Trading app shows public summaries under **Paper market → MES** or **MNQ**. Detailed fills remain on this dashboard.

## Universal Executor

### Connection coverage
Read the capability column before interpreting a route. Website observations show visible labels only. They cannot verify account ownership or simulation permissions. External orders stay disabled.

### Paper timing
The delay runs from the observed signal to the recorded qualifying quote. Check the sample size. These intervals include polling and cannot measure a broker round trip.

## Prop Firm Lab

### Virtual evaluation
Pick an evaluation profile, instrument and independent book. Only completed sessions with reconciled positions and complete replay bars qualify. The model measures closed trade outcomes against selected limits. It cannot certify compliance or payout eligibility.
