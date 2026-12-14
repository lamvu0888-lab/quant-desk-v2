"""Post-close diagnostics on frozen KLI scans. Price outcomes and paper fills are separate."""
from collections import Counter, defaultdict
from datetime import timedelta
from math import isfinite

from terminal_data import time_or_none
from v3_provenance import display_only

MINUTE = timedelta(minutes=1)
ENTRY = {"ENTER LONG": 1, "ENTER SHORT": -1}


def number(value):
    return type(value) in (int, float) and isfinite(value)


def valid_bar(bar):
    return (isinstance(bar, dict) and all(number(bar.get(k)) and bar[k] > 0 for k in ("open", "high", "low", "close"))
            and bar["low"] <= min(bar["open"], bar["close"]) <= max(bar["open"], bar["close"]) <= bar["high"])


def target_before_stop(path, side, target, stop):
    for bar in path:
        won = bar["high"] >= target if side == 1 else bar["low"] <= target
        lost = bar["low"] <= stop if side == 1 else bar["high"] >= stop
        if won or lost:
            return "ambiguous" if won and lost else "target_first" if won else "stop_first"
    return "neither"


def family_actions(rows):
    actions = {}
    for row in rows:
        p = row["payload"]
        if display_only(p):
            continue
        captured = time_or_none(p.get("evaluated_at"))
        if not captured or not p.get("option_scope"):
            continue
        key = (time_or_none(row["origin"]), p.get("source"), time_or_none(p.get("entry_bar")), p["option_scope"])
        if p.get("status") == "WAIT":
            actions[key] = (0,captured)
        elif p.get("status") == "PAPER CANDIDATE" and p.get("leg") in ("A", "B", "C support", "C resistance"):
            actions[key] = (1 if p["leg"] in ("A", "C support") else -1, captured)
    return actions


def review(scans, abc_scans, symbol, session, horizon=5, *, cash_paths=None):
    bars = defaultdict(dict)
    decisions = []
    seen = set()
    statuses = Counter()
    for row in sorted(scans, key=lambda x: x["origin"]):
        p = row["payload"]
        origin, at = time_or_none(row["origin"]), time_or_none(p.get("bar_at"))
        if (display_only(p) or p.get("symbol") != symbol or p.get("session") != session
                or p.get("source") not in ("Webull", "Schwab", "Tradytics") or not origin):
            continue
        statuses[str(p.get("status"))] += 1
        if not at or origin < at:
            continue
        source = p["source"]
        if valid_bar(p.get("ohlcv")):
            bars[source].setdefault(at, p["ohlcv"])
        # First observed decision in this scope/minute fixes the comparison origin.
        key = (source, p.get("scope"), at)
        if key not in seen and origin < at + MINUTE:
            seen.add(key)
            decisions.append((origin, at, p))

    abc = family_actions(abc_scans)
    pairs = defaultdict(Counter)
    reactions = defaultdict(Counter)
    geometry = Counter()
    gamma_results = defaultdict(Counter)
    level_responses = Counter()
    timing = defaultdict(Counter)
    missed_geometry = Counter()
    missing = Counter()
    examples = []
    first_confirmation = {}
    near_zone = Counter()
    comparison = Counter()
    for origin, at, p in decisions:
        start = origin.replace(second=0, microsecond=0)
        if start < origin:
            start += MINUTE
        ends = [start + i*MINUTE for i in range(1, horizon+1)]
        path = [bars[p["source"]].get(end) for end in ends]
        complete = all(bar is not None for bar in path)
        if cash_paths is not None:
            # Compare coverage only. Training and the primary report still use
            # the exact bars saved by the original scan path.
            history = cash_paths.get(p["source"], {})
            covered = all(end in history for end in ends)
            comparison["scan_complete"] += int(complete)
            comparison["archive_complete"] += int(covered)
            comparison["archive_only"] += int(covered and not complete)
            comparison["neither"] += int(not covered and not complete)
        if not complete:
            missing["incomplete_future_minutes"] += 1
            continue
        change = 10000 * (path[-1]["close"]/path[0]["open"] - 1)
        kli = ENTRY.get(p.get("status"), 0)
        original = p.get("original_status")
        # The common scan clock precedes the KLI contract lookup; returns start after that lookup.
        scan_at = time_or_none(p.get("scan_at")) or origin
        original_bar = time_or_none(p.get("original_entry_bar")) if "original_entry_bar" in p else at
        matched = abc.get((scan_at, p["source"], original_bar, p.get("scope")))
        abc_side = matched[0] if matched and scan_at <= matched[1] <= start else None
        actions = {"Original": ENTRY.get(original, 0) if original else None,
                   "ABC": abc_side if original_bar else None}
        for family, side in actions.items():
            if side is None:
                missing["unmatched_" + family] += 1
                continue
            bucket = pairs[family]
            bucket["paired_scans"] += 1
            for name, action in (("KLI", kli), (family, side)):
                bucket[name+"_entered"] += int(action != 0)
                bucket[name+"_direction_correct"] += int(action*change > 0)
                bucket[name+"_signed_bp_sum"] += action*change
        zone = p.get("zone") or {}
        side = p.get("direction")
        atr = p.get("atr")
        price = p.get("price")
        level = zone.get("price")
        if all(number(x) for x in (atr,price,level)) and atr>0 and abs(level-price) <= 0.5*atr:
            base = path[0]["open"]
            outcome = target_before_stop(path, 1, base+0.5*atr, base-0.5*atr)
            actual = {"target_first":1,"stop_first":-1,"neither":0}.get(outcome)
            if actual is None:
                near_zone["ambiguous"] += 1
            else:
                near_zone["eligible"] += 1
                near_zone["directional_moves"] += int(actual!=0)
                near_zone["entry_signals"] += int(kli!=0)
                near_zone["correct_entries"] += int(kli!=0 and kli==actual)
                near_zone["missed_directional_moves"] += int(actual!=0 and kli!=actual)
                near_zone["wrong_or_flat_entries"] += int(kli!=0 and kli!=actual)
        lo, hi = zone.get("low"), zone.get("high")
        spot = p.get("price")
        if all(number(x) for x in (lo,hi,spot)):
            approach = 1 if spot > hi else -1 if spot < lo else 0
            touched = any(bar["low"] <= hi and bar["high"] >= lo for bar in path)
            final = path[-1]["close"]
            after = 1 if final > hi else -1 if final < lo else 0
            if touched and approach:
                label = "returned_to_approach_side" if after == approach else "crossed_zone" if after else "inside_zone"
                level_responses[label] += 1
        if side not in (-1, 1) or not zone:
            continue
        reaction_at = time_or_none(p.get("reaction_at"))
        if reaction_at and reaction_at + MINUTE <= origin and zone.get("id"):
            for rule, state in (p.get("confirmations") or {}).items():
                if state is True:
                    key = (p["source"],p.get("scope"),zone["id"],p.get("setup"),side,reaction_at,rule)
                    first_confirmation.setdefault(key,(origin-reaction_at-MINUTE).total_seconds())
        target, stop = p.get("tp1"), p.get("stop")
        if all(number(x) for x in (target, stop)) and side*(target-stop) > 0:
            if side*(path[0]["open"]-stop) <= 0 or side*(target-path[0]["open"]) <= 0:
                geometry["already_past_barrier_at_reference_open"] += 1
            else:
                outcome = target_before_stop(path, side, target, stop)
                geometry[outcome] += 1
                if not kli:
                    missed_geometry[outcome] += 1
                gamma = p.get("gamma_environment")
                if isinstance(gamma,dict):
                    gamma = gamma.get("label")
                gamma_results[str(gamma or "unavailable")][outcome] += 1
                for rule, state in (p.get("confirmations") or {}).items():
                    if type(state) is bool:
                        timing[f"{rule}={state}"][outcome] += 1
                for family in set(zone.get("families", [])):
                    reactions[str(family)][outcome] += 1
        evidence = p.get("evidence") or {}
        if evidence and number(p.get("score")):
            features = {}
            for k, v in evidence.items():
                points = v.get("points") if isinstance(v, dict) else v
                if number(points):
                    features[k] = points
            if features:
                examples.append({"session":session, "at":origin.isoformat(), "end":(start+horizon*MINUTE).isoformat(),
                                 "features":features, "y":int(side*change > 0)})
    for family, counts in pairs.items():
        for name in ("KLI", family):
            counts[name+"_mean_bp_per_origin"] = round(counts.pop(name+"_signed_bp_sum") / counts["paired_scans"], 4)
    from statistics import median
    delays = defaultdict(list)
    for event,value in first_confirmation.items():
        delays[event[-1]].append(value)
    def rate(a,b):
        return near_zone[a]/near_zone[b] if near_zone[b] else None
    # Rates can be undefined. Counter.update adds counts and cannot add None.
    near_zone["precision"] = rate("correct_entries","entry_signals")
    near_zone["recall"] = rate("correct_entries","directional_moves")
    report = {"near_zone_half_atr_price_events":dict(near_zone), "first_confirmation_delay_sec":{key:{"n":len(times),"median":median(times)} for key,times in delays.items()},
             "observations":sum(statuses.values()), "distinct_origins":len(decisions), "statuses":dict(statuses),
             "horizon_minutes":horizon, "missing":dict(missing), "paired_underlying":dict(pairs),
             "tp1_vs_stop":dict(geometry), "nonentries_with_geometry":dict(missed_geometry),
             "five_minute_level_responses":dict(level_responses), "by_gamma_environment":dict(gamma_results),
             "by_confirmation":dict(timing), "level_family_outcomes":dict(reactions),
             "metric":"Future completed underlying bars only. Abstentions score zero signed bp. No option costs or fills inferred.",
             "promotion":False}
    if cash_paths is not None:
        report["cash_history_coverage"] = dict(
            horizon_minutes=horizon, origins=len(decisions), providers=sorted(cash_paths),
            scan_complete=comparison["scan_complete"], archive_complete=comparison["archive_complete"],
            archive_only=comparison["archive_only"], neither=comparison["neither"],
            label_only=True, promotion=False)
    return report, examples


def compare_features(prior, current):
    """Fit only earlier sessions. Evaluate each feature group on the same held-out examples."""
    import numpy as np
    from scipy.optimize import minimize
    from scipy.special import expit
    if not current:
        return {"status":"No labeled decisions", "promotion":False}
    first = min(r["session"] for r in current)
    prior = [r for r in prior if r["session"] < first]
    days = len({r["session"] for r in prior})
    output = {"training_sessions":days, "training_rows":len(prior), "test_rows":len(current), "promotion":False}
    if days < 10 or len(prior) < 100 or len({r["y"] for r in prior}) < 2:
        return {**output, "status":"Insufficient historical coverage"}
    keys = sorted(set.intersection(*(set(r["features"]) for r in prior + current)))
    if not keys:
        return {**output,"status":"No common feature groups"}
    train_y, test_y = (np.array([r["y"] for r in batch]) for batch in (prior,current))
    def matrix(rows):
        return np.array([[r["features"][k] for k in keys] for r in rows], dtype=float)
    train, test = matrix(prior), matrix(current)
    mu, scale = train.mean(0), train.std(0)
    scale[scale==0] = 1
    train, test = (train-mu)/scale, (test-mu)/scale
    def loss_without(index):
        use = [j for j in range(len(keys)) if j != index]
        x = np.column_stack([np.ones(len(train)), train[:,use]])
        z = np.column_stack([np.ones(len(test)), test[:,use]])
        def objective(w):
            score = x@w
            penalty = w.copy()
            penalty[0] = 0
            return (float(np.sum(np.logaddexp(0,score)-train_y*score) + penalty@penalty),
                    x.T@(expit(score)-train_y) + 2*penalty)
        fit = minimize(objective,np.zeros(x.shape[1]),jac=True,method="L-BFGS-B")
        if not fit.success:
            return None
        return float(np.mean((expit(z@fit.x)-test_y)**2))
    full = loss_without(None)
    return {**output,"status":"Frozen daily evaluation","full_brier":full,
            "training_frequency_brier":float(np.mean((train_y.mean()-test_y)**2)),
            "brier_without_group":{k:loss_without(i) for i,k in enumerate(keys)},
            "label":"Five-minute underlying direction. Overlapping origins, no profitability inference."}


def session_review(journal, symbol, session, now, train, *, cash_paths=None):
    scans = journal.records(symbol, "kli_scan", scope=session, limit=6000)
    if not scans:
        return {}
    if cash_paths is None:
        from cash_replay import verified_cash_paths
        cash_paths = verified_cash_paths(journal, symbol, session, now)
    summary, labels = review(scans, journal.records(symbol, "gemini_scan", scope=session, limit=1200),
                             symbol, session, cash_paths=cash_paths)
    if train and labels:
        previous = journal.records(symbol,"kli_research_labels",limit=65)
        prior = [r for row in previous if row["scope"] < session for r in row["payload"].get("rows",[])]
        summary["feature_validation"] = compare_features(prior, labels)
        journal.insert(f"kli:labels:v1:{symbol}:{session}", symbol, "kli_research_labels",session,now,{"rows":labels})
    return summary
