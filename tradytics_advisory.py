"""Opt-in research notes. No worker, model, order, or journal writes live here."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import Lock
from time import monotonic

from market_session import ET, rth_bounds
from terminal_data import numeric, time_or_none
from v3_provenance import display_only, display_plan, live_signal

WATCH = ("SPX", "SPY", "QQQ")


class AdvisoryReader:
    """Only an idle dashboard read can start a local cache lookup.

    Reads never wait for the database or queue behind a previous lookup. Failure
    clears prior content on the next poll. Only one private namespace per reader.
    """

    def __init__(self, read, *, seconds=60):
        self._seconds = seconds
        self._read = read
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="advisory-cache")
        self._lock = Lock()
        self._future = None
        self._next = 0
        self._notes = {}

    def poll(self):
        with self._lock:
            if self._future and self._future.done():
                try:
                    self._notes = self._future.result()
                except Exception:
                    self._notes = {}
                self._future = None
            if not self._future and monotonic() >= self._next:
                self._next = monotonic() + self._seconds
                self._future = self._executor.submit(self._read)
            return self._notes

    def close(self):
        self._executor.shutdown(wait=False, cancel_futures=True)


@dataclass(frozen=True)
class Note:
    label: str
    text: str
    received_at: datetime
    written_at: datetime | None


def _text(s, size=140):
    if not isinstance(s, str):
        return ""
    clean = " ".join(s[:size*3].split())
    return "".join(c for c in clean if c.isprintable())[:size]


def _bad(obj):
    return (not isinstance(obj, dict) or display_only(obj) or obj.get("stale") or obj.get("delayed")
            or obj.get("error") or numeric(obj.get("delay_minutes", 0)) != 0)


def _story(row, received, now):
    if _bad(row):
        return None
    written = time_or_none(row.get("time"))
    title = _text(row.get("title"))
    if (written and title and written.astimezone(ET).date() == now.astimezone(ET).date()
            and now - timedelta(minutes=40) <= written <= received):
        return written, title


def cached_notes(cache, now):
    """Filter by *both* publication and receipt. The fund has only a receipt clock."""
    notes = []
    for key in ("insights_market", "insights_movers", "fund"):
        item = cache.get(key)
        if _bad(item) or _bad(item.get("meta", {})):
            continue
        received = time_or_none(item.get("received_at"))
        ttl = timedelta(minutes=65 if key == "fund" else 40)
        if (not received or not now - ttl <= received <= now
                or received.astimezone(ET).date() != now.astimezone(ET).date()):
            continue
        as_of = item.get("meta", {}).get("as_of")
        if as_of is not None:
            stamp = time_or_none(as_of)
            if not stamp or not now - ttl <= stamp <= received:
                continue
        data = item.get("data")
        if key == "insights_movers" and isinstance(data, list):
            # These are company catalysts. Do not assign their direction to an index.
            stories = []
            for row in data[:20]:
                if info := _story(row, received, now):
                    ticker = _text(row.get("symbol"), 12)
                    if ticker:
                        stories.append((info[0], ticker, info[1]))
            for written, ticker, title in sorted(stories, reverse=True)[:2]:
                notes.append(Note("Company sample · " + ticker, title, received, written))
        elif key == "insights_market" and (info := _story(data, received, now)):
            summary = _text(data.get("summary"), 300)
            notes.append(Note("Market digest", " — ".join(filter(None, [info[1], summary])), received, info[0]))
        elif key == "fund" and not _bad(data):
            exposure = data.get("exposure")
            delta = numeric(exposure.get("net_delta")) if isinstance(exposure, dict) else None
            if delta is not None:
                line = f"Portfolio net delta {delta:+.1%} · source time unavailable"
                positions = data.get("positions")
                if isinstance(positions, list):
                    # Multi-leg exposures may be hedges. Never infer direction from membership.
                    counts = {s: 0 for s in WATCH}
                    for position in positions:
                        if _bad(position) or position.get("status") != "open":
                            continue
                        opened = time_or_none(position.get("opened_at"))
                        tickers = position.get("symbols")
                        if opened and opened <= received and isinstance(tickers, list):
                            for ticker in counts:
                                counts[ticker] += ticker in tickers
                    mentions = [f"{k} {v}" for k, v in counts.items() if v]
                    if mentions:
                        line += " · open position mentions " + ", ".join(mentions)
                notes.append(Note("AI Fund", line, received, None))
    return notes


@dataclass(frozen=True)
class Review:
    scope: tuple
    close: datetime
    readings: dict
    stable: dict
    changes: tuple = ()


def _sign(n):
    return "positive" if n > 0 else "negative" if n < 0 else "flat"


def _readings(plan, close, detected):
    observations = {}
    if regime := _text(plan.get("regime"), 40):
        observations["Regime"] = regime, close
    if plan.get("status") in ("GET READY", "ENTER LONG", "ENTER SHORT", "WAIT", "AVOID"):
        observations["Setup"] = plan["status"], close
    gex = numeric(plan.get("gex"))
    gamma_time = time_or_none(plan.get("gamma_at"))
    if (gex is not None and gamma_time and gamma_time.astimezone(ET).date() == close.astimezone(ET).date()
            and detected - timedelta(minutes=7) <= gamma_time <= detected):
        observations["Dealer gamma"] = _sign(gex), gamma_time
    sig = plan.get("movement_v3")
    if (not isinstance(sig, dict) or not live_signal(sig) or time_or_none(sig.get("at")) != close
            or time_or_none(sig.get("processed")) != detected
            or any(sig.get(k) != plan.get(k) for k in ("symbol", "source", "session"))):
        return observations
    features, stamps = sig.get("features") or {}, sig.get("freshness") or {}
    if (acc := numeric(features.get("net_acceleration"))) is not None and time_or_none(stamps.get("netflow")) == close:
        observations["Flow acceleration"] = _sign(acc), close
    pressure = numeric(features.get("footprint_pressure"))
    velocity = numeric(features.get("velocity"))
    if pressure and velocity and time_or_none(stamps.get("cvd")) == close:
        observations["Delta and price"] = ("diverging" if velocity * pressure < 0 else "aligned"), close
    if features.get("breakout") in (-1, 0, 1):
        observations["Range"] = {-1: "below", 0: "inside", 1: "above"}[features["breakout"]], close
    return observations


def review_changes(previous, plan, symbol, now, revision):
    """UI-only de-duplication across reruns. Never expose commentary as a decision."""
    bounds = rth_bounds(now.astimezone(ET).date())
    if (not plan or symbol not in WATCH or symbol != plan.get("symbol") or display_plan(plan)
            or not plan.get("price_context_ready") or not bounds or not bounds[0] <= now < bounds[1]
            or str(now.astimezone(ET).date()) != plan.get("session")):
        return None
    close, detected = time_or_none(plan.get("entry_bar")), time_or_none(plan.get("detected"))
    if not (close and detected and bounds[0] < close <= detected <= now < close + timedelta(seconds=90)):
        return None
    scope = (symbol, plan["session"], plan.get("source"), plan.get("expiry"), revision)
    if previous and previous.scope == scope and close == previous.close:
        return previous
    readings = _readings(plan, close, detected)
    if not previous or previous.scope != scope or close - previous.close != timedelta(minutes=1):
        return Review(scope, close, readings, {})
    # Debounce each observation independently. Seeing the same dealer timestamp
    # under a second cash bar does not count as another independent update.
    stable = {label: value for label, value in previous.stable.items() if label in readings}
    changes = []
    for label, (new, new_at) in readings.items():
        prior, prior_at = previous.readings.get(label, (None, None))
        if prior == new and prior_at < new_at:
            old = stable.get(label)
            if old != new:
                if old is not None:
                    changes.append(f"{label} · {old} → {new}")
                stable[label] = new
    return Review(scope, close, readings, stable, tuple(changes))
