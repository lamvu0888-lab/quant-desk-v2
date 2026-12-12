"""Offline, read-only five-minute V3 warning replay from private journal and 0DTE JSONL exports."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import timedelta
from functools import lru_cache
import json
from pathlib import Path
from statistics import median
from types import SimpleNamespace

from dealer_integrity import same_day_sample, validate_exposure
from kli_review import valid_bar
from market_session import ET, rth_bounds
from terminal_data import numeric, positive, time_or_none
from tradytics_feed import Feed, Snapshot
from v3_provenance import display_only, live_record

MINUTE = timedelta(minutes=1)
LEVELS = ("flip", "call_wall", "put_wall")
SYMBOLS = ("SPX", "SPY", "QQQ")
_bounds = lru_cache(maxsize=64)(rth_bounds)


def _sign(value):
    return None if value is None else int(value > 0) - int(value < 0)


def _median(values):
    present = [x for x in values if x is not None]
    return round(median(present), 4) if present else None


def _history(row, counts):
    """Only an entire, validated single-source archive can supply outcome labels."""
    payload = row["payload"]
    day, symbol = payload.get("session"), payload.get("symbol")
    at = time_or_none(row.get("origin"))
    receipt = time_or_none(payload.get("received_at"))
    if (symbol not in SYMBOLS or symbol != row.get("symbol") or day != row.get("scope")
            or not at or not receipt or not day or receipt > at
            or display_only(row) or display_only(payload) or payload.get("source") not in ("Schwab", "Webull")
            or payload.get("label_only") is not True or payload.get("complete") is not True):
        counts["invalid_history"] += 1
        return None
    bounds = _bounds(day)
    if not bounds or receipt < bounds[1]:
        counts["invalid_history"] += 1
        return None
    bars = {}
    for bar in payload["bars"]:
        stamp = time_or_none(bar.get("time_utc"))
        if (not stamp or stamp in bars or not bounds[0] <= stamp < bounds[1] or stamp.second
                or stamp.microsecond or not valid_bar(bar) or bar.get("closed") is not True or bar.get("forming")):
            counts["invalid_history"] += 1
            return None
        bars[stamp] = bar
    if len(bars) != (bounds[1] - bounds[0]) // MINUTE:
        counts["invalid_history"] += 1
        return None
    return (day, symbol, payload["source"]), bars


def _gamma_records(records, counts):
    """Keep both clocks. Older model runs arriving late cannot undo more recent runs."""
    by_day, timing = defaultdict(list), defaultdict(dict)
    for record in records:
        data, meta = record.get("data") or {}, record.get("meta") or {}
        if not same_day_sample(data, meta, record, stream=record.get("transport") == "stream"):
            counts["invalid_gamma"] += 1
            continue
        at = time_or_none(record.get("received_at"))
        stamp, spot_at = time_or_none(data.get("time")), time_or_none(data.get("spot_at"))
        transport = record.get("transport", "rest")
        day = at.astimezone(ET).date() if at else None
        bounds = _bounds(day) if day else None
        if (not bounds or not stamp or not spot_at or not bounds[0] <= spot_at <= stamp <= at < bounds[1]
                or at - spot_at > MINUTE or data.get("date") != str(day)
                or data.get("symbol") != "SPX" or data.get("view") != "strikes"
                or numeric(data.get("total")) is None or not positive(data.get("spot"))
                or not isinstance(data.get("levels") or {}, dict) or not isinstance(meta, dict)
                or transport not in ("rest", "stream") or record.get("error")):
            counts["invalid_gamma"] += 1
            continue
        ctx = SimpleNamespace(ticker="SPX", now=at, session=day, paused=False)
        _, issue = validate_exposure(ctx, "gamma", str(day), Feed(Snapshot(data, meta, at)), max_age=60)
        if issue:
            counts["invalid_gamma"] += 1
            continue
        levels = data.get("levels") or {}
        values = dict(total=numeric(data["total"]), spot=positive(data["spot"]), spot_at=spot_at,
                      model=data.get("model"), **{k: positive(levels.get(k)) for k in LEVELS})
        by_day[str(day)].append((at, stamp, values))
        key = (stamp, json.dumps(values, sort_keys=True, default=str))
        receipts = timing[key]
        receipts[transport] = min(receipts.get(transport, at), at)
    diffs = [(p["rest"] - p["stream"]).total_seconds() for p in timing.values() if len(p) == 2]
    return by_day, dict(paired_runs=len(diffs), stream_earlier=sum(d > 0 for d in diffs),
                        rest_earlier=sum(d < 0 for d in diffs), median_rest_minus_stream_s=_median(diffs),
                        rest_unpaired=sum(set(p) == {"rest"} for p in timing.values()),
                        stream_unpaired=sum(set(p) == {"stream"} for p in timing.values()))


def _gamma_features(snapshots, cutoff, sig):
    """Freeze runs as observed by the scan. Do not interpolate gaps or differences across model changes."""
    frame = {}
    for receipt, stamp, value in snapshots:
        if receipt <= cutoff and cutoff - stamp <= 2 * MINUTE:
            if frame.setdefault(stamp, value) != value:
                frame[stamp] = None  # two incompatible versions of one model run
    if not frame:
        return {}
    stamp = max(frame)
    now = frame.pop(stamp)
    if not now or cutoff - now["spot_at"] > MINUTE:
        return {}
    side = sig["side"]
    wall = now["call_wall"] if side == 1 else now["put_wall"] if side == -1 else None
    dist = (wall - sig["price"]) * side if wall else None
    band = sig["forecasts"]["5"]["upper" if side == 1 else "lower"]
    room = dist / abs(band - sig["price"]) if dist is not None and dist >= 0 else None
    result = dict(gex=now["total"], age_s=(cutoff - stamp).total_seconds(),
                  room_in_bands=room, flip=now["flip"], call_wall=now["call_wall"], put_wall=now["put_wall"])
    if not frame:
        return result
    prior = max(frame)
    prev = frame[prior]
    if (not prev or stamp - prior > MINUTE or prev["model"] != now["model"]
            or prev["spot_at"] >= now["spot_at"]):
        return result
    result["gex_change"] = now["total"] - prev["total"]
    result["gex_sign_change"] = now["total"] * prev["total"] < 0
    for key in LEVELS:
        if prev[key] and now[key]:
            result[key + "_change"] = now[key] - prev[key]
    # Crossing a prior level is different from a level migrating across unchanged spot.
    flip = prev["flip"]
    if flip:
        result["cross"] = (1 if prev["spot"] < flip <= now["spot"] else
                           -1 if prev["spot"] > flip >= now["spot"] else 0)
    return result


def _origin(row):
    payload = row["payload"]
    if not live_record(row):
        return None
    sig = payload["signal"]
    cutoff = time_or_none(row.get("origin"))
    close, receipt = time_or_none(sig.get("at")), time_or_none(payload.get("received"))
    price = positive(sig.get("price"))
    band = (sig.get("forecasts") or {}).get("5") or {}
    lo, hi = positive(band.get("lower")), positive(band.get("upper"))
    if (not cutoff or not close or not receipt or not close <= receipt <= cutoff < close + MINUTE
            or close.second or close.microsecond or time_or_none(sig.get("processed")) != cutoff
            or not price or not lo or not hi or not lo < price < hi or sig.get("side") not in (-1, 0, 1)
            or type(sig["side"]) is not int or type(sig["price"]) not in (int, float)
            or any(type(band[k]) not in (int, float) for k in ("lower", "upper"))
            or not all(isinstance(v, str) and v for v in (sig.get("version"), sig.get("mode"),
                                                          sig.get("state"), payload.get("scope")))
            or sig.get("symbol") not in SYMBOLS or row.get("symbol") != sig["symbol"]
            or sig.get("session") != str(cutoff.astimezone(ET).date()) or row.get("scope") != sig["session"]):
        return None
    bounds = _bounds(sig["session"])
    if not bounds or not bounds[0] < close <= cutoff < bounds[1]:
        return None
    return cutoff, close, sig


def _prediction(cutoff, close, sig, snapshots):
    """Derive every feature before consulting a single label."""
    f, clocks = sig.get("features") or {}, sig.get("freshness") or {}
    state, side = sig["state"], sig["side"]
    direction = "BULLISH" if side > 0 else "BEARISH"
    baseline = side if state in (direction + " IGNITION", direction + " EXPANSION") else 0
    accel = numeric(f.get("net_acceleration")) if time_or_none(clocks.get("netflow")) == close else None
    extra = side if state == direction + " PRESSURE" and side and _sign(accel) == side else 0
    cvd = numeric(f.get("footprint_value")) if time_or_none(clocks.get("cvd")) == close else None
    velocity = numeric(f.get("velocity"))
    proxy = sig.get("futures_cvd") or {}
    composite = None
    if (sig["symbol"] == "SPX" and proxy.get("shadow") is True and time_or_none(proxy.get("at")) == close
            and proxy.get("agreement") == "Aligned"):
        composite = numeric(proxy.get("composite"))
    slow = time_or_none(clocks.get("gamma"))
    slow_age = (cutoff - slow).total_seconds() if (slow and slow <= cutoff and
                slow >= _bounds(sig["session"])[0] and numeric(f.get("gex")) is not None) else None
    fast = _gamma_features(snapshots, cutoff, sig) if sig["symbol"] == "SPX" else {}
    crossing = side if state == direction + " PRESSURE" and side == fast.get("cross") else 0
    return dict(session=sig["session"], symbol=sig["symbol"], source=sig["source"], mode=sig["mode"],
                version=sig["version"], at_et=cutoff.astimezone(ET).isoformat(), state=state, side=side,
                baseline=baseline, extra=extra, combined=baseline or extra, fast=fast, saved_gex_age_s=slow_age,
                crossing=baseline or crossing,
                flow_available=accel is not None, relative_volume=numeric(f.get("relative_volume")),
                compressed=f.get("compressed"), breakout=f.get("breakout"), sweep=f.get("sweep"),
                cvd_divergence=(velocity * cvd < 0 if velocity is not None and cvd is not None else None),
                sampled_divergence=(velocity * composite < 0 if velocity is not None and composite is not None else None))


def _label(cutoff, sig, bars, counts):
    if not bars:
        counts["no_matching_history"] += 1
        return None
    # Match the audit. Never use the bar containing the decision, even on a second-zero timestamp.
    start = cutoff.replace(second=0, microsecond=0) + MINUTE
    if start + 5 * MINUTE > _bounds(sig["session"])[1]:
        counts["short_horizon"] += 1
        return None
    path = [bars[start + i * MINUTE] for i in range(5)]
    lo, hi = (sig["forecasts"]["5"][k] for k in ("lower", "upper"))
    op = path[0]["open"]
    if not lo < op < hi:
        counts["gap"] += 1
        return None
    side, touched = 0, None
    for i, bar in enumerate(path, 1):
        up, down = bar["high"] >= hi, bar["low"] <= lo
        if up and down:
            counts["ambiguous"] += 1
            return None
        if up or down:
            side = 1 if up else -1
            touched = (start + i * MINUTE).astimezone(ET).isoformat()
            break
    return dict(first_touch=side, touch_bar_end_et=touched, move_bp=(path[-1]["close"] / op - 1) * 1e4,
                maximum_up_bp=(max(x["high"] for x in path) / op - 1) * 1e4,
                maximum_down_bp=(min(x["low"] for x in path) / op - 1) * 1e4)


def _score(rows, policy):
    alerts = [r for r in rows if r[policy]]
    correct = sum(r[policy] == r["first_touch"] for r in alerts)
    touches = sum(bool(r["first_touch"]) for r in rows)
    return dict(alerts=len(alerts), correct=correct, opposite=sum(r[policy] == -r["first_touch"] for r in alerts),
                neither=sum(not r["first_touch"] for r in alerts), precision=correct / len(alerts) if alerts else None,
                recall=correct / touches if touches else None)


def _timing(rows):
    matches = defaultdict(dict)
    for r in rows:
        if not r["first_touch"]:
            continue
        key = tuple(r[k] for k in ("session", "symbol", "source", "version", "mode", "scope", "first_touch", "touch_bar_end_et"))
        for policy in ("baseline", "extra"):
            if r[policy] == r["first_touch"]:
                matches[key].setdefault(policy, time_or_none(r["at_et"]))
    gains = [(v["baseline"] - v["extra"]).total_seconds() for v in matches.values() if len(v) == 2]
    return dict(paired=len(gains), earlier=sum(g > 0 for g in gains), later=sum(g < 0 for g in gains),
                median_lead_s=_median(gains), median_earlier_s=_median(g for g in gains if g > 0))


def _summary(rows):
    paired = [r for r in rows if "cross" in r["fast"]]
    return dict(flip_comparison=dict(observable=len(paired), baseline=_score(paired, "baseline"),
                                    pressure=_score(paired, "combined"), crossing=_score(paired, "crossing")),
                origins=len(rows), touches=sum(bool(r["first_touch"]) for r in rows),
                unflagged_touches=sum(not r["baseline"] and bool(r["first_touch"]) for r in rows),
                unflagged_neither=sum(not r["baseline"] and not r["first_touch"] for r in rows),
                baseline=_score(rows, "baseline"), extra=_score(rows, "extra"), combined=_score(rows, "combined"),
                approximate_warning_pairs=_timing(rows))


def _context(rows):
    groups = defaultdict(list)
    for r in rows:
        fast = r["fast"]
        for k in ("compressed", "cvd_divergence", "sampled_divergence"):
            if type(r[k]) is bool:
                groups[k + ("_yes" if r[k] else "_no")].append(r)
        if r["relative_volume"] is not None and r["relative_volume"] >= 0:
            groups["volume_above_median" if r["relative_volume"] > 1 else "volume_at_or_below_median"].append(r)
        for k in ("breakout", "sweep"):
            if r[k] in (-1, 1):
                groups[k + ("_up" if r[k] > 0 else "_down")].append(r)
        if r["state"] in ("FAILED MOVE", "EXHAUSTION", "CONFLICTING PRESSURE"):
            groups[r["state"]].append(r)
        if not fast:
            continue
        groups["gex_" + str(_sign(fast["gex"]))].append(r)
        if "gex_change" in fast:
            groups["gex_change_" + str(_sign(fast["gex_change"]))].append(r)
            groups["sign_change" if fast["gex_sign_change"] else "no_sign_change"].append(r)
        if "cross" in fast:
            groups["flip_cross_" + str(fast["cross"])].append(r)
        if fast["room_in_bands"] is not None:
            groups["wall_inside_band" if fast["room_in_bands"] < 1 else "wall_at_or_beyond_band"].append(r)
    return {k: dict(origins=len(v), up_first=sum(r["first_touch"] == 1 for r in v),
                    down_first=sum(r["first_touch"] == -1 for r in v),
                    median_abs_move_bp=_median(abs(r["move_bp"]) for r in v),
                    median_signed_move_bp=_median(r["move_bp"] for r in v), combined=_score(v, "combined"))
            for k, v in groups.items()}


def _independent_windows(histories, predictions):
    """Fixed cash labels, even without V3. Keep missing scans separate from observed silence."""
    summaries = []
    for (day, symbol, source), bars in sorted(histories.items()):
        if not bars:
            continue
        start, close = _bounds(day)
        large, count = [], 0
        while start + 5 * MINUTE <= close:
            count += 1
            change = 1e4 * (bars[start + 4*MINUTE]["close"] / bars[start]["open"] - 1)
            if abs(change) >= 20:  # existing paper_drought_shadow.sql diagnostic, never used to fire alerts
                def lookup(minute):
                    return predictions.get((day, symbol, source, start + minute * MINUTE))
                prior = lookup(-1)
                during = [lookup(i) for i in range(5)]
                covered = sum(bool(r) for r in during)
                large.append(dict(start_et=start.astimezone(ET).isoformat(), move_bp=round(change, 4),
                                  prior_baseline=prior["baseline"] if prior else None,
                                  prior_challenger=prior["combined"] if prior else None,
                                  scans=covered, unflagged=not any(r["baseline"] for r in during)
                                  if covered == 5 else None))
            start += 5 * MINUTE
        summaries.append(dict(session=day, symbol=symbol, source=source, windows=count,
                              large_moves=len(large), incomplete=sum(r["scans"] < 5 for r in large),
                              unflagged=sum(r["unflagged"] is True for r in large),
                              largest=max(large, key=lambda r: abs(r["move_bp"]), default=None)))
    return summaries


def run_replay(rows, gamma=(), *, details=False):
    """Inputs are saved rows. Output has no action, entry, broker, alert or model-training hook."""
    counts, histories, origins = Counter(), {}, []
    for raw in rows:
        row = dict(raw)
        if isinstance(row.get("payload"), str):
            row["payload"] = json.loads(row["payload"])
        if row["kind"] == "paper_cash_history":
            history = _history(row, counts)
            if history:
                key, bars = history
                if histories.setdefault(key, bars) != bars:
                    histories[key] = None
                    counts["conflicting_history"] += 1
        elif row["kind"] == "v3_scan":
            counts["scans"] += 1
            origin = _origin(row)
            if origin:
                origins.append((*origin, row))
            else:
                counts["invalid_scan"] += 1
    snapshots, transport = _gamma_records(gamma, counts)
    seen, cases, daily = set(), [], defaultdict(list)
    daily_exclusions = defaultdict(Counter)
    predictions = {}
    for cutoff, close, sig, row in sorted(origins, key=lambda v: (v[0], v[3].get("id", ""))):
        key = sig["session"], sig["symbol"]
        cohort = (*key, sig["version"], sig["mode"])
        if (*key, close) in seen:
            daily_exclusions[cohort]["duplicate_minute"] += 1
            continue
        seen.add((*key, close))  # commit before reading future bars or inspecting coverage
        case = _prediction(cutoff, close, sig, snapshots.get(key[0], ()))
        case["scope"] = row["payload"]["scope"]
        predictions[(*key, sig["source"], close)] = case
        label = _label(cutoff, sig, histories.get((*key, sig["source"])), daily_exclusions[cohort])
        if label:
            case.update(label)
            cases.append(case)
            daily[cohort].append(case)
    for exclusions in daily_exclusions.values():
        counts.update(exclusions)
    paired = [r for r in cases if r["fast"] and r["saved_gex_age_s"] is not None]
    report = dict(promotion=False, option_profitability="unverified", horizon_minutes=5,
                  coverage=dict(counts), comparison=_summary(cases), context=_context(cases),
                  independent_windows=_independent_windows(histories, predictions),
                  gamma=dict(matched=sum(bool(r["fast"]) for r in cases), paired_age_origins=len(paired),
                             median_fast_age_s=_median(r["fast"]["age_s"] for r in paired),
                             median_saved_age_s=_median(r["saved_gex_age_s"] for r in paired), **transport),
                  daily=[dict(session=key[0], symbol=key[1], version=key[2], mode=key[3],
                              excluded=dict(daily_exclusions[key]), **_summary(daily[key]), context=_context(daily[key]))
                         for key in sorted(daily_exclusions)])
    if details:
        report["cases"] = cases
    return report


def read_jsonl(path):
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if line.strip():
                yield json.loads(line)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path, help="V3 scans and same-source paper cash history JSONL")
    parser.add_argument("--gamma", type=Path, help="Optional SPX 0DTE strike snapshots JSONL")
    parser.add_argument("--details", action="store_true", help="Include per-origin details in private output")
    args = parser.parse_args()
    print(json.dumps(run_replay(read_jsonl(args.journal), read_jsonl(args.gamma) if args.gamma else (),
                                details=args.details), allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
