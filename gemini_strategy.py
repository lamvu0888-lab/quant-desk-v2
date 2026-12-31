"""Match a published ABC scenario to a fresh Quant Desk setup for the paper simulator."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from data_utils import utc
from decision_engine import ENTRY_STATES, MIN_REWARD_R
from decision_flow import apply_model_gate, model_summary
from desk_analytics import FIVE_MINUTES, MINUTE, candles_on
from gemini_sessions import session_context, revision_reason, summarize, review_window, overnight_context, etf_context, ETF_SYMBOLS
from gemini_advisor import FLOW_CHOICES, SHADOW, AdvisorQueue, evidence, packed, unpack_plan
from v3_provenance import display_plan, live_record
from market_session import ET, calendar, rth_bounds, session_state
from movement_detector import ENTRY_COOLDOWN, MIN_ENTRY_SCORE
from research_journal import plan_scope
from terminal_data import numeric, positive, time_or_none
from trade_validation import paper_records, performance


def market_snapshot(plan, read):
    at = utc(plan["detected"])
    levels = {v.label: v.price for v in read["levels"] if positive(v.price)
              and (v.as_of is None or (time_or_none(v.as_of) and utc(v.as_of) <= at))}
    anchors = {"Session VWAP": plan.get("vwap"), **(plan.get("gamma_levels") or {})}
    box = plan.get("range_reversal") or {}
    anchors.update({"Range midpoint": box.get("midpoint")})
    if levels.get("Range low") and levels.get("Range high"):
        anchors["Range midpoint"] = (levels["Range low"] + levels["Range high"]) / 2
    for tf, ema in (plan.get("ema") or {}).items():
        if tf in ("3m", "5m"):
            for name in ("ema9", "ema21"):
                anchors[f"{tf} {name.upper()}"] = ema.get(name)
    bounds = rth_bounds(plan["session"])
    bars = candles_on(read["buckets"], at.astimezone(ET).date())
    if bars and bounds and utc(bars[0]["time_utc"]) == bounds[0] and bounds[0] + FIVE_MINUTES <= at:
        high, low = bars[0]["high"], bars[0]["low"]
        anchors.update({"Opening 5m high": high, "Opening 5m low": low,
                        "Opening range projection up (1x)": high + (high - low),
                        "Opening range projection down (1x)": low - (high - low)})
    levels.update({key: val for key, val in anchors.items() if positive(val)})
    return {"symbol": plan["symbol"], "session": plan["session"], "as_of": at.isoformat(),
            "source": plan["source"], "spot": plan["price"], "levels": {k: round(v, 2) for k, v in levels.items()},
            "atr_5m": read["regime"].get("atr"), "evidence": evidence(plan)}


def combined_geometry(plan, leg, side):
    """Tighten protection and cap the second target at the scenario boundary."""
    if not all(positive(plan.get(k)) for k in ("entry", "invalidation", "stop", "trigger", "tp1", "tp2")):
        return None
    tighter, nearer = (max, min) if side > 0 else (min, max)
    entry = plan["entry"]
    stop = plan["stop"]
    trigger = tighter(plan["trigger"], leg["trigger"])
    tp1, tp2 = plan["tp1"], nearer(plan["tp2"], leg["target"])
    risk = side * (entry - stop)
    if (risk <= 0 or side * (entry - trigger) <= 0 or side * (tp2 - tp1) <= 0
            or side * (tp1 - entry) < MIN_REWARD_R * risk):
        return None
    return {"stop": stop, "invalidation": tighter(plan["invalidation"], leg["invalidation"]),
            "trigger": trigger, "tp1": tp1, "tp2": tp2, "stop_risk": risk,
            "rr": round(side * (tp1 - entry) / risk, 2), "rr2": round(side * (tp2 - entry) / risk, 2)}


def assess(plan, read, daily, now, *, defer_contract=False):
    """Return a prospective paper plan and the exact reasons an entry was withheld."""
    if display_plan(plan) or session_state(now)["status"] != "OPEN":
        return None, ["A live regular-session scan is required."]
    if not daily or daily["state"] != "ready":
        detail = (daily or {}).get("issue") or (daily or {}).get("state") or "waiting for fresh anchor levels"
        return None, [f"Daily A/B/C plan pending · {detail}."]
    data = daily["input"]
    if (data["symbol"] != plan["symbol"] or data["session"] != plan["session"]
            or now.astimezone(ET).date().isoformat() != data["session"]):
        return None, ["No published plan for this ticker and session."]
    reasons = list(plan.get("data_reasons") or ())
    quote_at = time_or_none(plan.get("quote_at"))
    if not quote_at or not timedelta(0) <= now - quote_at <= timedelta(seconds=45):
        reasons.append("Waiting for a verified underlying quote no more than 45 seconds old.")
    at = time_or_none(plan.get("entry_bar"))
    if not at or not daily["at"] < at <= now or now - at > timedelta(seconds=90):
        reasons.append("Waiting for a fresh 1m candle completed after plan publication.")
    if not plan.get("price_context_ready") or plan.get("confidence") != "Synchronized":
        reasons.extend(plan.get("missing", []) if plan.get("confidence") != "Synchronized" else [])
        reasons.append("Current quote and synchronized completed price bars are required.")
    if reasons:
        return None, list(dict.fromkeys(reasons))
    side = plan.get("direction")
    if side not in (1, -1) or not plan.get("confirmed"):
        return None, list(dict.fromkeys(["Waiting for a completed Quant Desk entry setup.", *(plan.get("missing") or ())]))
    box = plan.get("range_reversal")
    name = ("C support" if side > 0 else "C resistance") if box else ("A" if side > 0 else "B")
    leg = daily["legs"][name]
    if leg["setup"] != plan.get("setup"):
        return None, [f"{name} calls for {leg['setup']}. Quant Desk detected {plan.get('setup')}."]
    reasons.extend(plan.get("blocks") or [])
    option = plan.get("option_quote")
    # The displayed contract can differ from the selected series. Only defer
    # this check to the actual, mandatory broker ranking on the standalone lane.
    if option is not None and not option.get("ready") and not defer_contract:
        reasons.append(f"Waiting for an executable exact-expiry option quote · {option.get('status', 'unavailable')}.")
    if plan.get("premium_review_required"):
        reasons.append("Executable premium requires review.")
    if (plan.get("score") or 0) < MIN_ENTRY_SCORE:
        reasons.append(f"Evidence score {plan.get('score') or 0} is below {MIN_ENTRY_SCORE}.")
    if not 5 <= (plan.get("hold") or 0) <= 15:
        reasons.append("Insufficient session time for a paper entry.")
    if box:
        if not box.get("follow_through") or not box.get("ema_turn_confirmed"):
            reasons.append("Waiting for the range-edge rejection, subsequent 1m close and 1m/3m EMA turn.")
    else:
        move = plan["movement"]
        # A scenario may choose one premium interval. It still needs the
        # trend strategy's two completed price bars before contract ranking.
        if move.get("price_confirmed") is not True:
            reasons.append("Waiting for two completed 5m price bars in the setup direction.")
        if any(plan["ema"][tf]["direction"] != side for tf in ("1m", "3m", "5m")):
            reasons.append("The 5m trend and 1m/3m EMA timing must agree.")
        if move["range_hold"] or move["momentum"] != side:
            reasons.append("Waiting for directional momentum outside the sideways range.")
    flow = plan.get("flow_confirmation") or {}
    intervals = flow.get("intervals") or []
    latest = intervals[-1] if intervals else {}
    floor = positive(flow.get("floor"))
    if (plan["feed_timing"]["flow_state"] != "Aligned" or plan["flow"].get("direction") != side
            or not floor or latest.get("close") != plan["bar"] or side * (latest.get("net") or 0) < floor):
        reasons.append("Latest synchronized 5m premium and recent net flow must both favor the setup.")
    elif leg["flow"] == FLOW_CHOICES[1] and not flow["confirmed"]:
        reasons.append("This scenario requires two aligned 5m flow closes.")
    last = next((bar for bar in reversed(read["candles"]) if utc(bar["time_utc"]) + MINUTE == at
                 and bar.get("closed", True) and not bar.get("forming")), None)
    if not last or side * (last["close"] - leg["trigger"]) <= 0:
        reasons.append(f"The completed 1m close must clear the scenario trigger at {leg['trigger']:,.2f}.")
    reference = box.get("edge") if box else plan.get("trigger")
    atr = positive(read["regime"].get("atr"))
    if not positive(reference) or not atr or abs(reference - leg["trigger"]) > atr:
        reasons.append("The detected setup is more than one 5m ATR from the planned level or lacks a reference.")
    geometry = combined_geometry(plan, leg, side)
    if not geometry:
        reasons.append(f"Current price, scenario target and protective stop must leave at least {MIN_REWARD_R}R to TP1 and room for TP2.")
    if reasons:
        return None, list(dict.fromkeys(reasons))
    details = {"plan_id": daily["id"], "revision": data.get("revision",1), "stage": data.get("stage","Daily"), "published_at": daily["at"].isoformat(), "model": daily.get("model"), "leg": name,
               "flow": leg["flow"], "trigger": leg["trigger"], "invalidation": leg["invalidation"],
               "target": leg["target"], "baseline_status": plan["status"]}
    if leg.get("hold_minutes") is not None:
        geometry["hold"] = min(plan["hold"], leg["hold_minutes"])
        details["planned_hold_minutes"] = leg["hold_minutes"]
    return {**plan, **geometry, "gemini": details, "origin": now.isoformat(),
            "status": "ENTER LONG" if side > 0 else "ENTER SHORT"}, []


def morning_backdrop(journal, symbol, levels, now):
    """Reference data stays outside the set of executable cash labels."""
    view = {"reference_only": True}
    low, high = positive(levels.get("RTH low")), positive(levels.get("RTH high"))
    if low and high and high > low:
        view["prior_range_from_low"] = {label: round(low + (high-low)*ratio, 2)
            for label, ratio in (("38.2%", .382), ("50%", .5), ("61.8%", .618))}
    prior, pre = positive(levels.get("RTH close")), positive(levels.get("PRE close"))
    if prior and pre:
        view["premarket_gap_pct"] = round(100*(pre/prior-1), 3)
    try:
        for row in journal.records(symbol, "hedge", limit=6):
            payload = row["payload"]
            snap = payload.get("snapshot") or {}
            stamp, received = time_or_none(snap.get("stamp")), time_or_none(row.get("origin"))
            if (display_plan(payload) or display_plan(snap) or not stamp or not received
                    or not now-FIVE_MINUTES <= stamp <= received <= now
                    or numeric(snap.get("gex")) is None):
                continue
            dealer = {key: numeric(snap.get(key)) for key in
                      ("gex", "gamma_shares_per_point", "vanna_shares_per_iv_point", "charm_shares_per_day")}
            dealer["levels"] = {k: positive((snap.get("levels") or {}).get(k))
                                for k in ("flip", "call_wall", "put_wall")}
            dealer.update(stamp=stamp.isoformat(), scope=row.get("scope"), model=snap.get("model"))
            view["dealer"] = dealer
            break
    except Exception as exc:
        print(f"Optional morning hedge unavailable ({type(exc).__name__}).", flush=True)
    return view


class ScenarioMonitor:
    def __init__(self, journal, clock=None, webull=None, schwab=None):
        self.ai_allowed = None  # Standalone worker supplies a live authorization callback.
        self.providers = webull, schwab
        self.next_pre = {}
        self._last_gate = {}
        self.journal, self.jobs = journal, AdvisorQueue(journal)
        self.jobs.start()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="abc-scan")
        self.pending = {}
        self._futures_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="abc-reference")
        self._futures_task = self._futures_key = self._latest_future = None
        self._etf_task = self._etf_key = None
        self._contracts = (None, {})
        self._etf_carried = (None, {})
        self._latest_etf = {}

    def planner_wait(self, symbol, day, phase, now, reason, **evidence):
        """Latest sanitized gate per symbol/day/phase; not a job, plan or paper candidate."""
        key = f"abc-wait:{day}:{symbol}:{phase}"
        payload = dict(phase=phase, reason=reason, **evidence)
        previous = self._last_gate.get((symbol, phase))
        if previous and previous[0] == key and previous[1] == payload and now-previous[2] < timedelta(minutes=5):
            return
        try:
            with self.journal.connection() as db:
                self.jobs.run(db, """INSERT INTO qd25_observation(id,symbol,kind,scope,origin,payload)
                    VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET origin=excluded.origin,payload=excluded.payload
                    WHERE qd25_observation.origin <= excluded.origin""", key, symbol, "abc_plan_gate", day,
                    utc(now).isoformat(timespec="microseconds"), packed(payload))
            self._last_gate[(symbol,phase)] = (key, payload, now)
        except Exception as exc:
            print(f"Paper A/B/C diagnostic unavailable for {symbol} ({type(exc).__name__}).",flush=True)

    def drain(self):
        # Observe failures before replacing completed futures, even when premarket ends.
        for symbol, task in list(self.pending.items()):
            if task.done():
                try:
                    task.result()
                except Exception as exc:
                    print(f"ABC paper scan unavailable for {symbol} ({type(exc).__name__}).", flush=True)
                del self.pending[symbol]

    def submit(self, plan, read, now, ctx=None):
        if display_plan(plan):
            return
        self.drain()
        symbol = plan["symbol"]
        if symbol not in self.pending:
            self.pending[symbol] = self.pool.submit(self.record, plan, read, now, ctx)

    def _reference(self, now, day):
        if self._contracts[0] != day:
            self._contracts = (day,{})
        result = overnight_context(now,self.providers[0],contracts=self._contracts[1])
        seen = self.clock()
        result["observed_at"] = seen.isoformat()
        self.journal.insert("abc-futures:"+now.replace(second=0,microsecond=0).isoformat(),
                            "SPX","abc_futures_reference",day,seen,result)
        if result.get("coverage") == "complete":
            self._latest_future = (day,result)
        return result

    def _etf_reference(self, now, day, symbols):
        if self._etf_carried[0] != day:
            self._etf_carried = (day,{})
        carried = self._etf_carried[1]
        results = etf_context(now,self.providers[0],symbols,carried=carried)
        seen = self.clock()
        for symbol, result in results.items():
            result["observed_at"] = seen.isoformat()
            ovn = result["windows"].get("OVN")
            if ovn and ovn.get("source_bars"):
                carried[symbol] = ovn
            self.journal.insert("abc-etf:"+symbol+":"+now.replace(second=0,microsecond=0).isoformat(),
                                symbol,"abc_etf_reference",day,seen,result)
            self._latest_etf[symbol] = (day,result)
        return results

    def prewarm(self, symbols, now):
        day = now.astimezone(ET).date()
        bounds = rth_bounds(day)
        if not self.providers[0] or not bounds or not bounds[0]-timedelta(minutes=35) <= now < bounds[0]:
            return
        # Bounded broker-only context, independent from the cash plan and its paid inference.
        bucket = (day,(now-(bounds[0]-timedelta(minutes=35)))//timedelta(minutes=10))
        for prefix, tickers, target in (
            ("_futures", tuple(s for s in symbols if s=="SPX"), self._reference),
            ("_etf", tuple(s for s in symbols if s in ETF_SYMBOLS), self._etf_reference),
        ):
            task = getattr(self,prefix+"_task")
            if task and task.done():
                try:
                    task.result()
                except Exception as exc:
                    print(f"ABC optional broker context unavailable ({type(exc).__name__}).",flush=True)
                task = None
                setattr(self,prefix+"_task",None)
            if tickers and task is None and bucket != getattr(self,prefix+"_key"):
                setattr(self,prefix+"_key",bucket)
                args = (now,str(day)) if prefix == "_futures" else (now,str(day),tickers)
                setattr(self,prefix+"_task",self._futures_pool.submit(target,*args))

    def premarket(self, symbols, now):
        day = now.astimezone(ET).date()
        bounds = rth_bounds(day)
        if not bounds or not bounds[0]-timedelta(minutes=30) <= now < bounds[0]:
            return
        self.prewarm(symbols,now)
        self.drain()
        for symbol in symbols:
            # Keep warming broker references while the extension collects all 21 frames.
            if symbol in ("SPX", "SPY", "QQQ") and now < bounds[0] - 10*MINUTE:
                continue
            if now >= self.next_pre.get(symbol, now) and symbol not in self.pending:
                self.next_pre[symbol] = now + timedelta(minutes=2)
                self.pending[symbol] = self.pool.submit(self.draft,symbol,str(day),now)

    def _attach_reference(self, context, symbol, day, now, previous=None):
        """Only use already-observed, same-session context. Never wait for it or amend levels."""
        old = self._latest_future if symbol == "SPX" else self._latest_etf.get(symbol)
        key = "Overnight futures reference" if symbol == "SPX" else "Extended-hours ETF reference"
        options = (old[1] if old and old[0]==str(day) else None,(previous or {}).get(key))
        for ref in options:
            if not ref or ref.get("reference_only") is not True:
                continue
            seen = time_or_none(ref.get("observed_at"))
            if not seen or seen>now or seen.astimezone(ET).date().isoformat()!=str(day):
                continue
            windows = [ref] if symbol=="SPX" else list(ref.get("windows",{}).values())
            ends = [time_or_none(x.get("as_of") or x.get("end")) for x in windows]
            if not ends or any(t is None or t>seen or t.astimezone(ET).date().isoformat()!=str(day) for t in ends):
                continue
            if symbol=="SPX" and ref.get("coverage")!="complete":
                continue
            if symbol!="SPX" and not any("frames" in w for w in windows):
                continue
            context[key] = ref
            break

    def draft(self, symbol, day, now):
        if self.ai_allowed and not self.ai_allowed(symbol):
            return
        with self.journal.connection() as db:
            latest = self.jobs.session_plan(db,symbol,day)
        if latest and latest["state"] != "expired":
            return
        try:
            context, levels = session_context(symbol,now,*self.providers)
        except Exception:
            self.planner_wait(symbol, day, "Premarket", now, "Unable to validate the prior session or price history.")
            raise
        self._attach_reference(context,symbol,day,now)
        spot = levels.get("PRE close") or levels.get("RTH close")
        if spot and len(set(levels.values())) >= 3:
            snap = dict(session=day,symbol=symbol,as_of=now.isoformat(),spot=spot,levels=levels,
                        source=context["PRE" if "PRE close" in levels else "RTH"]["source"],
                        sessions=context,stage="Premarket",reason="Scheduled premarket draft")
            if symbol in ("SPX", "SPY", "QQQ"):
                snap["backdrop"] = morning_backdrop(self.journal, symbol, levels, now)
            return self.publish_request(snap,latest,now,rth_bounds(day)[0])
        rth = context.get("RTH", {})
        evidence = dict(cash_session=(rth.get("start") or "")[:10], distinct_cash_levels=len(set(levels.values())),
                        coverage=rth.get("attempts",{}))
        if symbol == "SPX":
            evidence.update(cash_reference=context.get("Cash daily reference"))
        self.planner_wait(symbol, day, "Premarket", now, "Incomplete exact-symbol cash history."
                          if not spot else "Fewer than three distinct eligible cash levels.", **evidence)

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
        self._futures_pool.shutdown(wait=True, cancel_futures=True)

    def previous_checks(self, db, symbol, day):
        prior = str(calendar().previous_session(day).date())
        rows = self.jobs.run(db, """SELECT payload FROM qd25_observation WHERE symbol=? AND kind='gemini_scan'
                             AND scope=? ORDER BY origin DESC LIMIT 400""", symbol, prior).fetchall()
        regular, shadow = Counter(), Counter()
        for (raw,) in rows:
            check = json.loads(raw)
            regular.update(dict.fromkeys(check.get("baseline_reasons") or [], 1))
            shadow.update(dict.fromkeys(check.get("reasons") or [], 1))
        return {"session": prior, "observed_minutes": len(rows),
                "original_checks": dict(regular.most_common(5)), "gemini_checks": dict(shadow.most_common(5))}

    def daily(self, plan, read, now, *, still_allowed=None):
        symbol, session = plan["symbol"], plan["session"]
        with self.journal.connection() as db:
            daily = self.jobs.session_plan(db, symbol, session)
        if not plan.get("price_context_ready") or not positive(plan.get("price")):
            return daily
        opened, close = rth_bounds(session)
        opening = summarize(read["buckets"], opened, min(now, opened+3*FIVE_MINUTES), FIVE_MINUTES)
        complete = opening["bars"] == 3
        market = (plan.get("movement") or {}).get("market")
        stage = "Opening range" if complete else "Regular session"
        reason = "First three completed 5m candles" if complete else "First usable regular-session scan"
        checkpoint = review_window(now, opened, close)
        scheduled = (daily or {}).get("input", {}).get("scheduled_reviews", [])
        if daily and daily["state"] == "failed" and not (
                complete and daily["input"].get("stage") in ("Premarket", "Regular session")
                or checkpoint and checkpoint not in scheduled):
            return daily
        if daily and daily["state"] != "expired":
            if complete and daily["input"].get("stage") in ("Premarket","Regular session",None):
                pass
            elif checkpoint and checkpoint not in scheduled:
                stage, reason = checkpoint, f"Scheduled {checkpoint.lower()} review"
            elif daily["state"] == "ready":
                bar = time_or_none(plan.get("bar"))
                previous = None
                if bar and bar <= now and now-bar < FIVE_MINUTES:
                    key = f"gemini-market:{symbol}:"
                    self.journal.insert(key+bar.isoformat(),symbol,"gemini_market",session,bar,{"market":market})
                    with self.journal.connection() as db:
                        row = self.jobs.run(db,"SELECT payload FROM qd25_observation WHERE id=?",key+(bar-FIVE_MINUTES).isoformat()).fetchone()
                    previous = json.loads(row[0])["market"] if row else None
                reason = revision_reason(daily, read["buckets"], market, now, previous)
                if not reason:
                    return daily
                stage = "Intraday revision"
            else:
                return daily
        snapshot = market_snapshot(plan, read)
        current_hedges = self.journal.records(symbol, "hedge", scope=plan_scope(plan), limit=3)
        for record in current_hedges:
            payload = record["payload"]
            dealer = payload.get("snapshot") or {}
            stamp = time_or_none(dealer.get("stamp"))
            received = time_or_none(record.get("origin"))
            if (not display_plan(payload) and received and received <= now and stamp
                    and timedelta(0) <= now-stamp <= FIVE_MINUTES):
                fields = ("stamp", "model", "complete", "gex", "gamma_shares_per_point", "vanna_shares_per_iv_point",
                          "charm_shares_per_day", "delta_shares", "levels")
                snapshot["dealer_positioning"] = {key: dealer[key] for key in fields if dealer.get(key) is not None}
                break
        previous_sessions = (daily or {}).get("input",{}).get("sessions",{})
        sessions = dict(previous_sessions)
        if any(self.providers) and (not sessions or stage == "Opening range"):
            sessions, anchors = session_context(symbol,now,*self.providers)
            snapshot["levels"].update(anchors)
        self._attach_reference(sessions,symbol,session,now,previous=previous_sessions)
        if checkpoint and not daily:
            stage, reason = checkpoint, f"First usable snapshot in the {checkpoint.lower()} window"
        snapshot.update(stage=stage, reason=reason, market=market, sessions=sessions,
                        scheduled_reviews=list(dict.fromkeys([*scheduled, *([stage] if stage in ("Midday","Afternoon") else [])])))
        if complete:
            snapshot["levels"].update({"Opening 15m high":opening["high"],"Opening 15m low":opening["low"]})
        if len(set(snapshot["levels"].values())) < 3:
            self.planner_wait(symbol, session, "Regular", now, "Fewer than three distinct eligible cash levels.",
                              distinct_cash_levels=len(set(snapshot["levels"].values())))
            return daily
        return self.publish_request(snapshot,daily,now,close-timedelta(minutes=5),still_allowed=still_allowed)

    def publish_request(self,snapshot,previous,now,cutoff,*,still_allowed=None):
        symbol, session = snapshot["symbol"], snapshot["session"]
        deadline = min(now+timedelta(minutes=10),cutoff).timestamp()
        if deadline <= max(now,self.clock()).timestamp():
            self.planner_wait(symbol, session, "Premarket" if snapshot.get("stage") == "Premarket" else "Regular",
                              now, "Plan window closed before the verified snapshot could be queued.")
            return previous
        # Include only completed research strictly preceding this snapshot and scoped to this ticker.
        lessons = []
        for row in self.journal.records("DESK", "v3_report", limit=8):
            if (display_plan(row) or display_plan(row["payload"]) or row["scope"] >= str(session) or not time_or_none(row["origin"]) or
                    time_or_none(row["origin"]) > now):
                continue
            block = row["payload"].get(symbol) or {}
            if block and not display_plan(block):
                lessons.append({"session": row["scope"], **{k: block[k] for k in
                    ("recorded", "independent_events", "paper", "abc_outcomes") if k in block}})
            if len(lessons) == 2:
                break
        snapshot["previous_results"] = lessons
        with self.journal.connection() as db:
            self.jobs.lock_plan(db,symbol,session)
            if (still_allowed is not None and not still_allowed()) or (self.ai_allowed and not self.ai_allowed(symbol)):
                return previous
            current = self.jobs.session_plan(db,symbol,session)
            if (current or {}).get("id") != (previous or {}).get("id"):
                return current
            revision = current["input"].get("revision",1)+1 if current else 1
            snapshot.update(revision=revision,replaces=(current or {}).get("id"))
            if current:
                snapshot["prior_scenarios"] = current["legs"]
                self.jobs.run(db,"UPDATE qd_gemini_job SET state='superseded', owner=NULL WHERE id=? AND state IN ('working','queued','retry')",current["id"])
            snapshot["prior_reviews"] = self.jobs.prior_reviews(db,symbol,session,now)
            snapshot["previous_session_checks"] = self.previous_checks(db,symbol,session)
            self.jobs.enqueue(db,f"plan:{session}:{symbol}:v{revision}", "plan",symbol,session,now,snapshot,deadline)
            return self.jobs.session_plan(db,symbol,session)

    def record(self, plan, read, now, ctx=None, *, published=None, still_allowed=None):
        if display_plan(plan) or session_state(now)["status"] != "OPEN":
            return
        symbol, day = plan["symbol"], plan["session"]
        standalone = still_allowed is not None
        if standalone and not still_allowed():
            return
        daily = published if standalone else self.daily(plan, read, now)
        reasons = []
        if standalone and daily and daily.get("state") == "ready":
            data = daily.get("input") or {}
            anchor, ready = time_or_none(data.get("as_of")), time_or_none(daily.get("at"))
            if (not anchor or not ready or not anchor <= ready <= now or
                    data.get("source") != plan.get("source") or data.get("symbol") != symbol or
                    data.get("session") != day):
                reasons.append("Published A/B/C plan does not match the current cash source, ticker or session clock.")
            if not plan.get("rank_contracts") or ctx is None:
                reasons.append("Standalone A/B/C comparison requires exact-contract ranking and paper risk checks.")
        candidate = None
        if not reasons:
            candidate, reasons = assess(plan, read, daily, now, defer_contract=standalone)
        ident = f"gemini-entry:{day}:{symbol}:{plan.get('entry_bar')}"
        if candidate:
            rows = self.journal.records(symbol, "candidate", scope=plan_scope(plan), settled=True, limit=1200)
            history = paper_records(rows, before=now, hold=candidate["hold"], setup=candidate["setup"])
            model = model_summary(read["candles"], candidate, now)
            gated = apply_model_gate({**candidate, "missing": []}, model, performance(history))
            if gated["status"] not in ENTRY_STATES:
                reasons = gated["blocks"] or gated["missing"]
                candidate = None
            else:
                candidate = gated
                if plan.get("rank_contracts"):
                    if ctx is None:
                        reasons, candidate = ["A fresh contract comparison is required for this scenario."], None
                    else:
                        from decision_flow import finalize_contract
                        if standalone:
                            candidate.update(standalone_abc=True, paper_producer="standalone",
                                             monitor_features=list(getattr(ctx, "monitor_features", ())))
                        candidate = finalize_contract(ctx, candidate, read, track=SHADOW)
                        if candidate["status"] not in ENTRY_STATES:
                            reasons, candidate = candidate.get("missing") or candidate.get("blocks") or ["No qualified contract for the revised scenario."], None
        captured = max(now, self.clock())
        if standalone and candidate:
            from ranked_position import approved_series
            rec = candidate.get("contract_recommendation") or {}
            _, issue = approved_series({"symbol": symbol, "origin": captured, "plan": candidate}, captured)
            if issue or rec.get("daily_capacity_verified") is not True:
                candidate, reasons = None, [issue or "Paper worker and available contract slots could not be verified."]
        if candidate and (session_state(captured)["status"] != "OPEN"
                          or captured - utc(plan["entry_bar"]) > timedelta(seconds=90)
                          or captured - utc(plan["quote_at"]) > timedelta(seconds=45)):
            candidate, reasons = None, ["Quote or completed trigger aged out during the paper comparison."]
        with self.journal.connection() as db:
            if candidate:
                self.jobs.lock_plan(db,symbol,day)
                current = self.jobs.session_plan(db,symbol,day)
                if not current or current["id"] != daily["id"] or current["state"] != "ready":
                    candidate, reasons = None, ["Scenario superseded during evaluation."]
            if standalone and not still_allowed():
                return
            if candidate:
                seen = self.jobs.run(db, "SELECT 1 FROM qd25_observation WHERE id=?", ident).fetchone()
                if not seen:
                    if self.journal._claim_entry_window(db, symbol, "Gemini paper comparison", captured, ENTRY_COOLDOWN):
                        from monitor_engine import strategy_record
                        self.journal._insert(db, ident, symbol, "gemini_entry", day, captured, {"plan": strategy_record(candidate)})
                    else:
                        reasons = ["An ABC paper entry was recorded for this ticker in the last 10 minutes."]
            state = "PAPER CANDIDATE" if candidate and not reasons else "WAIT"
            check = {"evaluated_at":captured.isoformat(), "option_scope":getattr(ctx, "scope", None),
                     "plan_id": (daily or {}).get("id"), "status": state, "reasons": reasons, "baseline": plan["status"],
                     "baseline_reasons": list(dict.fromkeys(plan["data_reasons"] + plan["blocks"] + plan["missing"])),
                     "setup": plan.get("setup"), "score": plan.get("score"), "source": plan["source"],
                     "entry_bar": plan.get("entry_bar"), "leg": candidate["gemini"]["leg"] if candidate else None}
            key = f"gemini-scan:{symbol}:{now.replace(second=0, microsecond=0).isoformat()}"
            # One row per ticker/minute. Preserve a captured candidate if another scan waits on that minute.
            if not self.journal._insert(db, key, symbol, "gemini_scan", day, now, check):
                old = self.jobs.run(db, "SELECT payload FROM qd25_observation WHERE id=?", key).fetchone()[0]
                if json.loads(old)["status"] != "PAPER CANDIDATE":
                    self.jobs.run(db, "UPDATE qd25_observation SET origin=?,payload=? WHERE id=? AND payload=?",
                                  utc(now).isoformat(timespec="microseconds"), packed(check), key, old)
        # Only signal the ledger owner after the candidate transaction commits.
        return state


def abc_outcomes(journal, symbol, session, scans):
    """Count forward geometric outcomes per published active leg, separately from paper fills."""
    with journal.connection() as db:
        table = (db.execute("SELECT to_regclass('qd_gemini_job')").fetchone() if journal.dsn else
                 db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='qd_gemini_job'").fetchone())
        if not table or not table[0]:
            return {"status": "No planning journal", "published_versions": 0}
        rows = db.execute(journal.sql("SELECT created,updated,input,result,state FROM qd_gemini_job "
                                      "WHERE symbol=? AND session=? AND kind='plan' ORDER BY created,id"),
                          (symbol, str(session))).fetchall()
    closes = {}
    for row in scans:
        if not live_record(row):
            continue
        payload = row["payload"]
        sig, bar = payload["signal"], payload.get("ohlcv") or {}
        at = time_or_none(sig.get("at"))
        if (at and sig.get("symbol") == symbol and sig.get("session") == str(session)
                and all(positive(bar.get(key)) for key in ("close", "high", "low"))):
            closes.setdefault(sig.get("source"), {})[at] = bar
    published = 0
    totals = Counter()
    for i, (created, updated, request, raw, state) in enumerate(rows):
        if state != "ready" or not raw:
            continue
        data = json.loads(request)
        if display_plan(data) or data.get("stage") == "Premarket":
            continue
        bars = closes.get(data.get("source"), {})
        start = datetime.fromtimestamp(updated, timezone.utc)
        # Only bars beginning after publication; stop at the first *requested* replacement.
        first = start.replace(second=0, microsecond=0) + (MINUTE if start.second or start.microsecond else timedelta()) + MINUTE
        end = rth_bounds(session)[1]
        if i+1 < len(rows):
            end = min(end, datetime.fromtimestamp(rows[i+1][0], timezone.utc))
        published += 1
        for name, leg in unpack_plan(json.loads(raw))[0].items():
            if leg.get("setup") == "Wait":
                totals["wait_legs"] += 1
                continue
            if leg.get("hold_minutes") not in (5, 10, 15):
                totals["missing_horizon"] += 1
                continue
            side = 1 if name in ("A", "C support") else -1
            direction = lambda x: x * side
            triggered = None
            outcome = "no_trigger"
            at = first
            while at <= end:
                bar = bars.get(at)
                if not bar:
                    outcome = "coverage_gap"
                    break
                if triggered:
                    hit = direction(bar["high" if side > 0 else "low"] - leg["target"]) >= 0
                    lost = direction(bar["low" if side > 0 else "high"] - leg["invalidation"]) <= 0
                    if hit or lost:
                        outcome = "ambiguous" if hit and lost else "target_first" if hit else "invalidation_first"
                        break
                    if at - triggered >= leg["hold_minutes"] * MINUTE:
                        outcome = "horizon_elapsed"
                        break
                elif direction(bar["close"] - leg["trigger"]) > 0:
                    if direction(bar["close"] - leg["target"]) >= 0:
                        outcome = "target_already_passed"
                        break
                    triggered, outcome = at, "window_truncated"
                at += MINUTE
            totals[outcome if first <= end else "window_truncated"] += 1
    return {"status": "Recorded conditional price paths" if published and closes else "Insufficient coverage",
            "published_versions": published, "leg_outcomes": dict(totals)}
