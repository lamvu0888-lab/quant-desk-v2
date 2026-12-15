"""Read-only, sampled ES/MES flow for comparison with SPX. No inferred flow authorizes entries."""
from collections import deque
from datetime import timedelta
import re

from market_session import ET, rth_bounds
from terminal_data import numeric, positive, time_or_none
from v3_provenance import simulated_feed

MULTIPLIER = {"ES": 50, "MES": 5}
MINUTE = timedelta(minutes=1)
MAX_GAP = timedelta(seconds=12)
MAX_SPREAD_AGE = timedelta(seconds=5)
SOURCE = "Schwab sampled futures quotes"
QUALITY = "Estimated · sampled last trades"
FIELDS = ("es", "mes", "composite", "webull")


def sign(value):
    return int(value > 0) - int(value < 0)


def parse_quote(body, root, received, bounds):
    """Keep the parser's public contract for CVD readers."""
    return _checked_quote(body, root, received, bounds)[0]


def _checked_quote(body, root, received, bounds):
    """Return one verified leg or a fixed diagnostic. Never expose response fields."""
    from contract_sources import clean_broker_record

    if root not in MULTIPLIER or not isinstance(body, dict):
        return None, "unverified response"
    requested = "/" + root
    quarterly = re.compile(re.escape(requested) + r"[HMUZ][0-9]{2}")
    # Accept a unique root or matching contract key in the batch. Never
    # guess a delivery month from price, list order or the session date.
    keys = [k for k in body if isinstance(k, str) and (k == requested or quarterly.fullmatch(k))]
    if not keys:
        return None, "symbol missing"
    if len(keys) != 1:
        return None, "ambiguous contract"
    key = keys[0]
    obj = body[key]
    if not isinstance(obj, dict) or obj.get("assetMainType") != "FUTURE":
        return None, "asset type unverified"
    if obj.get("realtime") is not True:
        return None, "delayed quote" if obj.get("realtime") is False else "real-time status absent"
    ref, q = obj.get("reference"), obj.get("quote")
    if not isinstance(ref, dict) or not isinstance(q, dict):
        return None, "missing reference or quote"
    if not all(clean_broker_record(row, "Schwab") for row in (body, obj, ref, q)):
        return None, "stale, delayed or unverified source"
    if ref.get("futureIsActive", True) is not True:
        return None, "inactive or unverified contract"
    code = str(ref.get("futureActiveSymbol", "")).strip().upper()
    # Some quote records use the exact quarterly as the symbol instead of
    # populating futureActiveSymbol. Require the explicit active flag there.
    if not code and ref.get("futureIsActive") is True:
        code = str(obj.get("symbol") or "")
    if re.fullmatch(root + r"[HMUZ][0-9]{2}", code):
        code = "/" + code
    if not quarterly.fullmatch(code):
        return None, "active symbol unverified"
    if (key not in (requested, code) or obj.get("symbol") not in (requested, code)
            or ref.get("product") not in (None, root, requested)):
        return None, "contract mismatch"
    quarter_month = dict(H=3, M=6, U=9, Z=12)[code[-3]]
    year = 2000 + int(code[-2:])
    receipt_day = received.astimezone(ET).date()
    months = (year - receipt_day.year) * 12 + quarter_month - receipt_day.month
    if not 0 <= months <= 12:
        return None, "delivery month outside range"
    if ref.get("futureMultiplier") is not None and numeric(ref["futureMultiplier"]) != MULTIPLIER[root]:
        return None, "multiplier mismatch"
    expiry = time_or_none(ref.get("futureExpirationDate"))
    if ref.get("futureExpirationDate") is not None and (not expiry or expiry.date() < receipt_day):
        return None, "expired or invalid expiry"
    at, quote_at = time_or_none(q.get("tradeTime")), time_or_none(q.get("quoteTime"))
    if not at:
        return None, "trade time missing"
    if not bounds[0] <= at < bounds[1]:
        return None, "trade outside cash session"
    if not timedelta(0) <= received - at <= MAX_GAP:
        return None, "trade time ahead of receipt" if at > received else "trade older than 12 seconds"
    last, size, total = positive(q.get("lastPrice")), positive(q.get("lastSize")), numeric(q.get("totalVolume"))
    if not last:
        return None, "last price missing"
    if not size or not size.is_integer():
        return None, "last size missing or invalid"
    if total is None or total < size or not total.is_integer():
        return None, "total volume missing or invalid"
    bid, ask = positive(q.get("bidPrice")), positive(q.get("askPrice"))
    bid_at = time_or_none(q.get("bidTime")) or quote_at
    ask_at = time_or_none(q.get("askTime")) or quote_at
    return dict(contract=code, last=last, size=size, total=total, at=at, received=received,
                bid=bid, ask=ask, bid_at=bid_at, ask_at=ask_at), None


def side(previous, current):
    """Quote test with a strictly pre-trade spread; tick estimate only for a price change."""
    at = current["at"]
    bid, ask = previous["bid"], previous["ask"]
    if (bid and ask and bid < ask and
            all(t and timedelta(0) < at - t <= MAX_SPREAD_AGE for t in (previous["bid_at"], previous["ask_at"]))):
        if current["last"] >= ask:
            return 1
        if current["last"] <= bid:
            return -1
    return sign(current["last"] - previous["last"])


class SampledFutures:
    """One instance per credential-backed feed store. FeedStore serializes this single request key."""
    def __init__(self):
        self.day = None
        self.previous = {}
        self.buckets = {}
        from schwab_profile import ProfileSampler
        self.profile = {root: ProfileSampler() for root in MULTIPLIER}

    def _reset(self, root):
        self.previous.pop(root, None)
        self.buckets[root] = deque(maxlen=400)

    def observe(self, body, received, *, issues=None):
        day = received.astimezone(ET).date()
        bounds = rth_bounds(day)
        if self.day != day:
            self.day = day
            for root in MULTIPLIER:
                self._reset(root)
                self.profile[root].update(None)
        if not bounds or not bounds[0] <= received <= bounds[1]:
            if issues is not None:
                issues.update(dict.fromkeys(MULTIPLIER, "outside cash session"))
            return {}
        result = {}
        for root in MULTIPLIER:
            sample, issue = _checked_quote(body, root, received, bounds)
            if issue and issues is not None:
                issues[root] = issue
            bars = self.profile[root].update(sample)
            if not sample:
                self._reset(root)
                continue
            self.append_trade(root, sample)
            result[root] = {"contract": sample["contract"], "last_trade": sample["at"].isoformat(),
                            "points": self.completed(root, received), "profile_bars": bars}
        return result

    def append_trade(self, root, sample):
        """Append one verified trade observation to this transport's own series."""
        prev = self.previous.get(root)
        if not prev or (prev["contract"] != sample["contract"] or prev["total"] > sample["total"]
                        or not timedelta(0) <= sample["at"] - prev["at"] <= MAX_GAP
                        or not timedelta(0) <= sample["received"] - prev["received"] <= MAX_GAP):
            self._reset(root)
            prev = None
        self.previous[root] = sample
        if prev and sample["at"] == prev["at"] and sample["total"] == prev["total"]:
            return
        minute = sample["at"].replace(second=0, microsecond=0)
        series = self.buckets[root]
        if not series or series[-1]["minute"] != minute:
            series.append(dict(minute=minute, first=sample["at"], last=sample["at"], close=sample["last"],
                               signed=0., classified=0., seen=0., samples=0))
        bucket = series[-1]
        bucket.update(last=sample["at"], close=sample["last"], received=sample["received"])
        # The cumulative-volume change across a minute boundary cannot be split reliably.
        if not prev or prev["at"] < minute:
            return
        increment = sample["total"] - prev["total"]
        bucket["seen"] += increment
        # A Level One delta may omit last size. Never reuse the previous size
        # or sign the whole volume increment in its place.
        if not sample["size"] or increment < sample["size"] or sample["at"] == prev["at"]:
            return
        direction = side(prev, sample)
        if direction:
            # A multi-print volume increment has just one last print. Count that print only.
            bucket["signed"] += direction * sample["size"]
            bucket["classified"] += sample["size"]
            bucket["samples"] += 1

    def completed(self, root, received):
        points, cumulative, last_end = [], 0., None
        for b in self.buckets.get(root, ()):
            end = b["minute"] + MINUTE
            if end > received or b["received"] > received:
                break
            coverage = b["classified"] / b["seen"] if b["seen"] else 0.
            # These minimums qualify a research observation, never a trading signal.
            if (b["first"] - b["minute"] > MAX_GAP or end - b["last"] > MAX_GAP
                    or b["samples"] < 3 or coverage < .02):
                cumulative, last_end = 0., None
                continue
            if last_end != b["minute"]:
                cumulative = 0.
            cumulative += b["signed"]
            last_end = end
            points.append({"time": end.isoformat(), "close": b["close"], "delta": b["signed"],
                           "cvd": cumulative, "classified": b["classified"], "observed_volume": b["seen"],
                           "coverage": coverage, "samples": b["samples"], "imbalance": b["signed"]/b["classified"]})
        return points


def leg_features(series, target):
    if not series:
        return None
    points = series["points"]
    if not points or time_or_none(points[-1]["time"]) != target:
        return None
    streak = [points[-1]]
    for point in reversed(points[:-1]):
        if time_or_none(streak[-1]["time"]) - time_or_none(point["time"]) != MINUTE:
            break
        streak.append(point)
    last = streak[0]
    change_pct = (100 * (last["close"] / streak[1]["close"] - 1) if len(streak) >= 2 else None)
    velocity = last["delta"]  # d(sampled cumulative signed volume) / one minute
    acceleration = velocity - streak[1]["delta"] if len(streak) >= 2 else None
    direction = sign(last["imbalance"])
    persistence = sum(sign(p["delta"]) == direction for p in streak[:3])/3 if direction and len(streak)>=3 else None
    divergence, absorption, reversal = None, None, None
    if len(streak) >= 3:
        move = last["close"] - streak[2]["close"]
        pressure = sum(p["delta"] for p in streak[:3])/sum(p["classified"] for p in streak[:3])
        divergence = bool(abs(pressure)>=.2 and sign(move) == -sign(pressure))
        absorption = bool(abs(pressure)>=.5 and abs(move)<=.25)
        reversal = bool(sign(streak[1]["delta"]) == sign(streak[2]["delta"]) == -direction
                        and direction and direction == sign(last["close"] - streak[1]["close"]))
    return dict(contract=series["contract"], time=last["time"], last_trade=series["last_trade"], cvd=last["cvd"],
                change_pct=change_pct,
                velocity=velocity, acceleration=acceleration, imbalance=last["imbalance"], samples=last["samples"],
                coverage=last["coverage"], classified=last["classified"], observed_volume=last["observed_volume"],
                persistence=persistence, divergence=divergence, possible_absorption=absorption, possible_reversal=reversal)


def context(feed, target, now, *, include_history=False):
    if not target or not timedelta(0)<=now-target<MINUTE or not feed or feed.error or not feed.snapshot or simulated_feed(feed):
        return None
    if (feed.snapshot.meta.get("source") != "Schwab" or feed.snapshot.meta.get("delay_minutes") != 0
            or not timedelta(0) <= now - feed.snapshot.received_at <= MAX_GAP):
        return None
    legs = {}
    for root in MULTIPLIER:
        series = feed.obj.get(root)
        stamp = time_or_none(series.get("last_trade")) if series else None
        if stamp and timedelta(0)<=now-stamp<=MAX_GAP:
            leg = leg_features(series, target)
            if leg:
                leg["classified_notional"] = leg["classified"] * MULTIPLIER[root] * series["points"][-1]["close"]
                if include_history:
                    leg["history"] = series["points"]
                legs[root] = leg
    if not legs:
        return None
    es, mes = legs.get("ES"), legs.get("MES")
    composite = composite_cvd = composite_acceleration = None
    window_minutes = 0
    agreement = "Waiting for both contracts"
    if es and mes and es["contract"][-3:] == mes["contract"][-3:]:
        composite = (es["imbalance"] + mes["imbalance"])/2
        es_path = {p["time"]: p["imbalance"] for p in feed.obj["ES"]["points"]}
        mes_path = {p["time"]: p["imbalance"] for p in feed.obj["MES"]["points"]}
        cursor = target
        normalized = []
        while cursor.isoformat() in es_path and cursor.isoformat() in mes_path:
            key = cursor.isoformat()
            normalized.append((es_path[key] + mes_path[key]) / 2)
            cursor -= MINUTE
        window_minutes = len(normalized)
        composite_cvd = sum(normalized)
        composite_acceleration = normalized[0] - normalized[1] if window_minutes >= 2 else None
        signs = (sign(es["imbalance"]), sign(mes["imbalance"]))
        agreement = "Aligned" if signs[0]==signs[1]!=0 else "Disagree" if signs[0]*signs[1]<0 else "Mixed"
    elif es and mes:
        agreement = "Different delivery months"
    confidence = min(leg["coverage"] for leg in legs.values())
    return {"source":SOURCE, "quality":QUALITY, "at":target.isoformat(), "legs":legs,
            "transport":"Level One" if feed.snapshot.meta.get("transport") == "Level One" else "REST",
            "classified_fraction_min":confidence, "confidence_basis":"Sample coverage; aggressor side inferred",
            "primary":"ES" if es else "MES", "composite":composite, "composite_cvd":composite_cvd,
            "composite_acceleration":composite_acceleration, "paired_minutes":window_minutes,
            "agreement":agreement, "shadow":True}


def proxy_caption(proxy):
    if not proxy or not proxy.get("shadow"):
        return ""
    root = proxy.get("primary")
    leg = (proxy.get("legs") or {}).get(root)
    if not leg or numeric(leg.get("cvd")) is None or numeric(leg.get("coverage")) is None:
        return ""
    return (f"Schwab {leg['contract']} estimated futures CVD {leg['cvd']:+,.0f} sampled contracts · "
            f"{leg['coverage']:.0%} classified volume in sampled intervals · ES/MES {proxy['agreement'].lower()} · research only")


def stream_return(ctx, close):
    """Chart-only peer return when Webull data is unavailable. Never SPX cash."""
    feed = getattr(ctx, "futures_stream_feed", None)
    if (ctx.ticker != "SPX" or ctx.preview or ctx.paused or not close or not feed or feed.error
            or not feed.snapshot or simulated_feed(feed) or feed.snapshot.meta.get("source") != "Schwab"
            or feed.snapshot.meta.get("transport") != "Level One" or feed.snapshot.meta.get("delay_minutes") != 0
            or not timedelta(0) <= ctx.now - feed.snapshot.received_at <= MAX_GAP
            or close != ctx.now.replace(second=0, microsecond=0)):
        return None
    bounds = rth_bounds(ctx.session)
    if not bounds or not bounds[0]+2*MINUTE <= close <= ctx.now < bounds[1]:
        return None
    for root in MULTIPLIER:
        leg = feed.obj.get(root) or {}
        code = leg.get("contract")
        trade = time_or_none(leg.get("last_trade"))
        bars = leg.get("bars") or []
        if (not re.fullmatch("/"+root+r"[HMUZ]\d{2}", str(code)) or len(bars) != 2 or not trade
                or not close <= trade <= feed.snapshot.received_at or ctx.now - trade > MAX_GAP):
            continue
        if all(b.get("symbol") == code[1:] and b.get("time_utc") == close-i*MINUTE
               and positive(b.get("volume")) and positive(b.get("close"))
               and (at := time_or_none(b.get("received_at")))
               and b["time_utc"]+MINUTE <= at <= feed.snapshot.received_at
               for i,b in enumerate(reversed(bars),1)):
            change = 100 * (float(bars[1]["close"]) / float(bars[0]["close"]) - 1)
            return dict(symbol=code, at=close.isoformat(), change_pct=change, direction=sign(change),
                        source="Schwab", method="streamed futures bars", shadow=True)
    return None


def fetch_context(ctx, close, *, include_history=False):
    if ctx.ticker != "SPX" or ctx.preview or ctx.paused or not getattr(ctx, "schwab_store", None) or not close:
        return None
    bounds = rth_bounds(ctx.session)
    if not bounds or not bounds[0] <= ctx.now < bounds[1]:
        return None
    # The paper scanner pins both sources at the same decision cutoff. Do
    # not combine legs, cumulative volume, or trade sides across transports.
    stream = getattr(ctx, "futures_stream_feed", None)
    sampled = context(stream, close, ctx.now, include_history=include_history)
    if sampled:
        return sampled
    feed = ctx.profile_quotes if hasattr(ctx, "profile_quotes") else request_feed(ctx.schwab_store)
    return context(feed, close, ctx.now, include_history=include_history)


def request_feed(store):
    if store and getattr(getattr(store, "client", None), "supports_futures_proxy", False) is True:
        return store.get("futures_proxy")
    return None


def comparison(cases):
    """Identical forward, nonambiguous SPX origins for all methods, including flats."""
    paired = []
    coverage = {key:0 for key in FIELDS}
    for row in cases:
        if row.get("symbol") != "SPX" or row.get("outcome") not in ("up","down","neither"):
            continue
        f = row.get("features") or {}
        values = [numeric(f.get("proxy_"+key)) for key in FIELDS]
        for k,v in zip(FIELDS,values):
            coverage[k] += int(v is not None)
        if all(v is not None for v in values):
            paired.append((values, row["label"]))
    out = {}
    for i,k in enumerate(FIELDS):
        votes = [(sign(v[i]),truth) for v,truth in paired if v[i]!=0]
        good = sum(side==truth for side,truth in votes)
        out[k] = {"calls":len(votes),"correct":good,"directional_precision":good/len(votes) if votes else None}
    return {"paired_origins":len(paired),"coverage":coverage,"methods":out}
