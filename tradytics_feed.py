"""Read-only Tradytics REST client and a shared, bounded snapshot cache."""
from __future__ import annotations

import math
import os
import threading
import time
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

import requests

from data_utils import DataError, utc
from market_session import ET

BASE_URL = "https://tradytics.com/api/public/v1"
UTC = timezone.utc


@dataclass(frozen=True)
class Endpoint:
    path: str
    label: str
    scope: str
    refresh_seconds: int


ENDPOINTS = {
    "indices": Endpoint("/market/indices", "Index levels", "market", 30),
    "breadth": Endpoint("/market/breadth", "Market breadth", "market", 60),
    "timeline": Endpoint("/options/flow/timeline", "Net options flow", "options", 15),
    "flow": Endpoint("/options/flow", "Options tape", "options", 12),
    "leaders": Endpoint("/options/flow/leaders", "Options flow leaders", "options", 60),
    "expirations": Endpoint("/options/expirations", "Listed expirations", "options", 300),
    "exposure": Endpoint("/options/exposure", "Dealer positioning", "options", 30),
    "exposure_history": Endpoint("/options/exposure/history", "Daily exposure", "options", 600),
    "volatility": Endpoint("/options/volatility", "Implied volatility", "options", 90),
    "volatility_history": Endpoint("/options/volatility/history", "Daily volatility", "options", 600),
    "dark_flow": Endpoint("/darkpool/flow", "Dark-pool aggregates", "darkpool", 300),
    "gamma_0dte": Endpoint("/options/exposure/0dte", "Same-day gamma", "options", 30),
    "insights_market": Endpoint("/insights/market", "Market digest", "market", 1800),
    "insights_movers": Endpoint("/insights/movers", "Company insights", "market", 900),
    "fund": Endpoint("/fund", "AI Fund", "fund", 3600),
    "channels": Endpoint("/stream/channels", "Stream catalog", "options", 3600),
    "files": Endpoint("/files", "Archive catalog", "market", 3600),
    "dark_levels": Endpoint("/darkpool/levels", "Dark-pool levels", "darkpool", 120),
    "dark_daily": Endpoint("/darkpool/daily", "Dark-pool sessions", "darkpool", 300),
    "signals": Endpoint("/signals", "Tradytics signals", "signals", 35),
    "signal": Endpoint("/signals/{id}", "Signal detail", "signals", 60),
    "performance": Endpoint("/signals/performance", "Signal performance", "signals", 300),
    "swing_news": Endpoint("/news", "Ticker news", "market", 300),
    "swing_earnings": Endpoint("/calendar/earnings", "Earnings calendar", "market", 1800),
    "screener": Endpoint("/screener/stocks", "Stock screener", "scanner", 300),
}


class FeedError(DataError):
    def __init__(self, status, message, retry_seconds=30):
        self.status = status
        self.retry_seconds = retry_seconds
        super().__init__(message)


@dataclass(frozen=True)
class Snapshot:
    data: list | dict | None
    meta: dict
    received_at: datetime
    cursor: str | None = None


@dataclass(frozen=True)
class Feed:
    snapshot: Snapshot | None = None
    error: FeedError | None = None
    loading: bool = False
    cooldown_after_success: bool = False

    @property
    def rows(self):
        if self.snapshot is None:
            return []
        data = self.snapshot.data
        if isinstance(data, list):
            return [row for row in data if isinstance(row, dict)]
        if isinstance(data, dict):
            for name in ("rows", "items", "prints", "bars", "quotes", "levels", "signals", "results", "contracts", "indices", "expirations"):
                if isinstance(data.get(name), list):
                    return [row for row in data[name] if isinstance(row, dict)]
        return []

    @property
    def obj(self):
        if self.snapshot and isinstance(self.snapshot.data, dict):
            return self.snapshot.data
        return {}


def _cooldown(headers, default):
    try:
        seconds = float(headers.get("Retry-After", default))
        if math.isfinite(seconds) and seconds >= 0:
            return max(1, seconds)
    except (ValueError, TypeError):
        pass
    return default


def _integer_setting(name, default):
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


class TradyticsClient:
    endpoints = ENDPOINTS

    def __init__(self, key, auth_mode="query", *, transport=requests.get, cache=None):
        self._key = key.strip()
        from hashlib import sha256
        self.cache_identity = sha256(self._key.encode()).hexdigest()
        if auth_mode not in ("query", "bearer"):
            raise FeedError("CONFIG", "Set TRADYTICS_AUTH_MODE to query or bearer in .env.", 300)
        self.auth_mode = auth_mode
        self._get = transport
        self._lock = threading.Lock()
        self._recent_calls = deque()
        self._blocked_until = 0.0
        self._blocked_error = None
        self._scope_errors = {}
        self._gone = set()
        self._shared = cache
        if cache is None and os.getenv("TRADYTICS_SHARE_REQUESTS") == "1":
            from tradytics_shared import SharedCache
            self._shared = SharedCache.from_env()
        self._remaining = None
        self._remaining_day = None
        self._day_limit = None
        self._quota_day = None
        self._quota_observed_at = None
        self._daily_reserve = max(0, min(10000, _integer_setting("TRADYTICS_DAILY_RESERVE", 1000)))
        self._offhours_seconds = max(0, min(3600, _integer_setting("TRADYTICS_OFFHOURS_SECONDS", 300)))

    @property
    def configured(self):
        return bool(self._key)

    def budget(self):
        now = time.monotonic()
        with self._lock:
            return {
                "calls_last_minute": sum(now - t < 60 for t in self._recent_calls),
                "local_limit": 150,
                "cooldown_seconds": max(0, round(self._blocked_until - now)),
                "vendor_minute_remaining": self._remaining,
                "vendor_day_remaining": self._remaining_day if self._quota_day == datetime.now(UTC).date() else None,
                "vendor_day_limit": self._day_limit,
                "quota_observed_at": self._quota_observed_at,
                "daily_reserve": self._daily_reserve,
            }

    def refresh_delay(self, seconds):
        now = datetime.now(ET)
        minute = now.hour * 60 + now.minute
        if now.weekday() >= 5 or not 570 <= minute < 975:
            seconds = max(seconds, self._offhours_seconds)
        with self._lock:
            if (self._quota_day == datetime.now(UTC).date() and self._remaining_day is not None
                    and self._day_limit and self._remaining_day < self._day_limit * .20):
                seconds *= 3
        return seconds

    def _reserve(self, scope):
        if not self.configured:
            raise FeedError("KEY REQUIRED", "Set TRADYTICS_API_KEY in the local .env file.", 300)
        now = time.monotonic()
        with self._lock:
            if now < self._blocked_until:
                error = self._blocked_error
                raise FeedError(error.status, str(error), self._blocked_until - now)
            today = datetime.now(UTC).date()
            if self._quota_day == today and self._remaining_day is not None:
                if self._remaining_day <= self._daily_reserve:
                    reset = datetime.combine(today + timedelta(days=1), datetime.min.time(), UTC)
                    raise FeedError("DAILY QUOTA", "Tradytics daily reserve reached. Cached data stays available until 00:00 UTC.",
                                    max(1, (reset - datetime.now(UTC)).total_seconds()))
            denied_until = self._scope_errors.get(scope, 0)
            if now < denied_until:
                raise FeedError("SCOPE REQUIRED", f"Enable the {scope} scope on your Tradytics key.", denied_until - now)
            while self._recent_calls and now - self._recent_calls[0] >= 60:
                self._recent_calls.popleft()
            if len(self._recent_calls) >= 150:
                raise FeedError("COOLDOWN", "Local Tradytics request budget is cooling down.", 60 - (now - self._recent_calls[0]))
            self._recent_calls.append(now)
            if self._quota_day == today and self._remaining_day is not None:
                self._remaining_day -= 1

    def _block(self, error):
        with self._lock:
            deadline = time.monotonic() + error.retry_seconds
            if deadline >= self._blocked_until:
                self._blocked_until = deadline
                self._blocked_error = error
        return error

    def get(self, name, **params):
        if name not in ENDPOINTS or name in self._gone:
            raise FeedError("UNSUPPORTED", "Retired or unknown Tradytics route. Check Data Health.", 86400)
        if not self.configured:
            raise FeedError("KEY REQUIRED", "Missing Tradytics key.", 300)
        params = {k: v for k, v in params.items() if v is not None and k != "apiKey"}
        if self._shared:
            return self._shared.fetch(self, name, params)
        return self._request(name, **params)

    def _request(self, name, **params):
        endpoint = ENDPOINTS[name]
        path = endpoint.path
        if name == "signal":
            try:
                signal_id = int(params.pop("id"))
                if signal_id < 0:
                    raise ValueError()
            except (KeyError, TypeError, ValueError):
                raise FeedError("INPUT", "Choose a signal to inspect.") from None
            path = path.format(id=signal_id)
        requested_day = datetime.now(UTC).date()
        self._reserve(endpoint.scope)
        query = {key: str(value).lower() if isinstance(value, bool) else value
                 for key, value in params.items() if value is not None and key != "apiKey"}
        headers = {"Accept": "application/json", "User-Agent": "QuantDesk/2.5"}
        if self.auth_mode == "bearer":
            headers["Authorization"] = f"Bearer {self._key}"
        else:
            query["apiKey"] = self._key
        # Disallow redirects so a URL credential cannot follow another host.
        try:
            request_at = datetime.now(UTC).isoformat()
            started = time.monotonic()
            response = self._get(BASE_URL + path, params=query, headers=headers, timeout=(4, 9), allow_redirects=False)
        except requests.RequestException:
            raise FeedError("NETWORK", "Tradytics could not be reached. Retrying shortly.") from None
        try:
            elapsed = round((time.monotonic() - started) * 1000, 2)
            payload = response.json()
        except ValueError:
            payload = {}
        status = response.status_code
        error = payload.get("error") if isinstance(payload, dict) else None
        code = error.get("code") if isinstance(error, dict) else error
        code = code or (payload.get("code") if isinstance(payload, dict) else None)
        remaining = response.headers.get("X-RateLimit-Remaining")
        if isinstance(remaining, str) and remaining.isdecimal():
            with self._lock:
                self._remaining = int(remaining)
        today = datetime.now(UTC).date()
        if requested_day == today:
            remaining_day = response.headers.get("X-RateLimit-Remaining-Day")
            limit_day = response.headers.get("X-RateLimit-Limit-Day")
            with self._lock:
                if isinstance(remaining_day, str) and remaining_day.isdecimal():
                    value = int(remaining_day)
                    if self._quota_day == today and self._remaining_day is not None:
                        value = min(value, self._remaining_day)
                    self._remaining_day = value
                    self._quota_day = today
                    self._quota_observed_at = datetime.now(UTC).isoformat()
                if isinstance(limit_day, str) and limit_day.isdecimal():
                    self._day_limit = int(limit_day)
        if status == 429:
            default = 60
            if code == "quota_exceeded":
                now = datetime.now(UTC)
                tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
                default = (tomorrow - now).total_seconds()
            message = ("Tradytics daily quota reached. Resumes at 00:00 UTC."
                       if code == "quota_exceeded" else "Tradytics rate limit reached. Automatic retry is scheduled.")
            raise self._block(FeedError("COOLDOWN", message, _cooldown(response.headers, default)))
        if status == 401:
            raise self._block(FeedError("CHECK KEY", "Tradytics rejected the key. Check it in .env and relaunch.", 300))
        if status == 403:
            if code == "missing_scope":
                with self._lock:
                    self._scope_errors[endpoint.scope] = time.monotonic() + 180
            error = FeedError("SCOPE REQUIRED", f"Check access and the {endpoint.scope} scope for this endpoint.", 180)
            error.scope_missing = code == "missing_scope"
            raise error
        if status == 410:
            with self._lock:
                self._gone.add(name)
            raise FeedError("UNSUPPORTED", f"Tradytics retired {endpoint.label} (HTTP 410).", 86400)
        if status == 404:
            raise FeedError("UNAVAILABLE", "Tradytics has no result for this symbol, date or endpoint.", 180)
        if status != 200:
            raise FeedError("REQUEST ERROR", f"Tradytics returned HTTP {status} for {endpoint.label}.", 45)
        if not isinstance(payload, dict) or "data" not in payload or not isinstance(payload["data"], (dict, list, type(None))):
            raise FeedError("FORMAT ERROR", f"Unexpected Tradytics response for {endpoint.label}.")
        meta = dict(payload["meta"]) if isinstance(payload.get("meta"), dict) else {}
        for field in ("as_of", "date", "session", "symbol", "timeframe", "interval", "expiry", "delayed", "count", "scan_as_of", "quote_as_of", "delay_minutes",
                      "stale", "greek", "unit", "by", "sandbox", "synthetic", "realtime", "spot_at"):
            if field in payload and field not in meta:
                meta[field] = payload[field]
            elif field in payload and field in {"stale", "delayed", "sandbox", "synthetic"} and payload[field]:
                meta[field] = payload[field]
            elif field == "delay_minutes" and field in payload:
                try:
                    delay = [float(v or 0) for v in (meta[field], payload[field])]
                    if all(math.isfinite(v) and v >= 0 for v in delay):
                        meta[field] = max(delay)
                    else:
                        meta["delayed"] = True
                except (TypeError, ValueError, OverflowError):
                    meta["delayed"] = True
            elif field in ("symbol", "greek", "unit", "by", "expiry", "date", "interval") and (
                    payload.get(field) is not None and meta.get(field) is not None and payload[field] != meta[field]):
                raise FeedError("MISMATCH", f"Conflicting Tradytics {field} in response.")
        if payload.get("realtime") is False:
            meta["realtime"] = False
        meta["http_ms"] = elapsed
        meta["http_started_at"] = request_at
        for header, field in (("X-Response-Time", "vendor_elapsed"), ("X-Request-ID", "request_id")):
            value = response.headers.get(header)
            if isinstance(value, str) and len(value) <= 100 and self._key not in value:
                meta[field] = value
        cursor = payload.get("next_cursor")
        return Snapshot(payload["data"], meta, datetime.now(UTC), str(cursor) if cursor is not None else None)


@dataclass
class _Entry:
    feed: Feed = Feed()
    next_due: float = 0
    head_at: float = 0
    market_day: str = ""


def _print_id(row):
    value = row.get("id")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    return None


def _print_time(row):
    try:
        return utc(row.get("time")).timestamp()
    except DataError:
        return 0.0


def _next_timeline_poll(snapshot, interval, now, delay):
    """A request crossing the end of a bin cannot satisfy the next poll."""
    period = {"1m": 60, "5m": 300}.get(interval)
    if not period or not snapshot.meta.get("http_started_at"):
        return delay
    try:
        start = utc(snapshot.meta["http_started_at"]).timestamp()
    except DataError:
        return delay
    return min(delay, max(0., (int(start // period) + 1) * period - now.timestamp()))


class FeedStore:
    """One worker pool for all pages. Only requested feeds refresh."""

    def __init__(self, client, *, cadence=None):
        self.client = client
        self._cadence = cadence
        self._pool = ThreadPoolExecutor(max_workers=5, thread_name_prefix="tradytics")
        self._lock = threading.RLock()
        self._entries = OrderedDict()
        self._pending = 0
        self._urgent = ThreadPoolExecutor(max_workers=2, thread_name_prefix="flow-bin")
        self._urgent_pending = 0
        self._closed = False

    def close(self):
        with self._lock:
            self._closed = True
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._urgent.shutdown(wait=False, cancel_futures=True)

    def refresh(self, symbol=None):
        with self._lock:
            for (endpoint, params), entry in self._entries.items():
                if symbol and (dict(params).get("symbol") or ("SPX" if endpoint in ("quote","history","daily") else None)) != symbol:
                    continue
                if not symbol or not entry.feed.error:
                    entry.next_due = 0

    def expedite_paper_cash(self, symbol, ready):
        """Advance only successful Schwab cash snapshots. Keep failures on backoff."""
        with self._lock:
            entry = self._entries.get(("quote", (("symbol", symbol),)))
            if entry:
                entry.paper_ready = ready
                if not entry.feed.error and not entry.feed.loading and getattr(entry, "cash_done", None):
                    entry.next_due = min(entry.next_due, entry.cash_done + 1.05)
        self.get("quote", symbol=symbol)

    def get(self, name, *, paused=False, **params):
        if isinstance(self.client, TradyticsClient) and name not in ENDPOINTS:
            return Feed(error=FeedError("UNSUPPORTED", "Retired or unknown Tradytics route.", 86400))
        if not self.client.configured:
            return Feed(error=FeedError("KEY REQUIRED", "Set TRADYTICS_API_KEY in .env."))
        params = {key: value for key, value in params.items() if value is not None}
        key = (name, tuple(sorted(params.items())))
        now = time.monotonic()
        with self._lock:
            entry = self._entries.setdefault(key, _Entry())
            self._entries.move_to_end(key)
            if len(self._entries) > 100:
                removable = next((k for k, e in self._entries.items() if not e.feed.loading and k != key), None)
                if removable is not None:
                    self._entries.pop(removable)
            if not (paused or self._closed or entry.feed.loading or now < entry.next_due):
                urgent = (name == "timeline" and params.get("interval") in ("1m", "5m")
                          and not any(params.get(p) for p in ("date", "from", "to")))
                if (self._urgent_pending >= 12 if urgent else self._pending >= 12):
                    return Feed(entry.feed.snapshot, entry.feed.error or
                                FeedError("BUSY", "Feed queue full. Retry on next poll.", 1))
                entry.feed = replace(entry.feed, loading=True)
                if urgent:
                    self._urgent_pending += 1
                else:
                    self._pending += 1
                pool = self._urgent if urgent else self._pool
                future = pool.submit(self._read, name, params, entry.feed.snapshot, entry.head_at, entry.market_day)
                future.add_done_callback(lambda result: self._finish(name, entry, result, urgent, params.get("interval")))
            return entry.feed

    def _read(self, name, params, previous, head_at, market_day):
        now = time.monotonic()
        day = datetime.now(ET).date().isoformat()
        # Rebase the tape every 75 seconds so final NBBO classifications and
        # cancellations replace provisional rows. Dates use a fresh snapshot.
        tape = name == "flow" and not any(params.get(p) for p in ("date", "from", "to", "cursor", "since"))
        old_rows = Feed(previous).rows if tape and previous and market_day == day else []
        oldest_first_cursor = max((i for row in old_rows if (i := _print_id(row)) is not None), default=None)
        if oldest_first_cursor is None or now - head_at >= 75:
            result = self.client.get(name, **params)
            return result, now, day
        result = self.client.get(name, **params, since=oldest_first_cursor)
        new_rows = list(Feed(result).rows)
        cursor = result.cursor
        seen = set()
        while cursor and cursor not in seen and len(seen) < 2:
            seen.add(cursor)
            page = self.client.get(name, **params, since=oldest_first_cursor, cursor=cursor)
            new_rows.extend(Feed(page).rows)
            cursor = page.cursor
        rows_by_id = {}
        for row in old_rows + new_rows:
            row_id = _print_id(row)
            row_key = row_id if row_id is not None else (row.get("time"), row.get("contract"), row.get("size"), row.get("price"))
            rows_by_id[row_key] = row
        merged = sorted(rows_by_id.values(), key=lambda row: (_print_time(row), _print_id(row) or 0), reverse=True)
        return replace(result, data=merged[:int(params.get("limit", 250))]), head_at, day

    def _finish(self, name, entry, future, urgent=False, interval=None):
        with self._lock:
            if urgent:
                self._urgent_pending -= 1
            else:
                self._pending -= 1
            if future.cancelled():
                entry.feed = replace(entry.feed, loading=False)
                return
            try:
                snapshot, head_at, day = future.result()
            except FeedError as exc:
                previous = entry.feed
                # A later 429 cannot restore a snapshot invalidated by an intervening failure.
                retained = (name in {"quote", "history"} and exc.status == "COOLDOWN"
                            and previous.snapshot is not None and previous.snapshot.meta.get("source") == "Schwab"
                            and (previous.error is None or previous.cooldown_after_success))
                entry.feed = Feed(previous.snapshot, exc, cooldown_after_success=retained)
                entry.next_due = time.monotonic() + max(1, exc.retry_seconds)
            except Exception:
                entry.feed = Feed(entry.feed.snapshot, FeedError("READ ERROR", "This feed could not be decoded. Retrying shortly."))
                entry.next_due = time.monotonic() + 30
            else:
                entry.feed = Feed(snapshot)
                entry.head_at, entry.market_day = head_at, day
                delay = self._cadence(name, snapshot) if self._cadence else ENDPOINTS[name].refresh_seconds
                # A hit in the shared store must not restart the full TTL.
                now = datetime.now(UTC)
                age = max(0., (now - snapshot.received_at).total_seconds()) if snapshot.meta.get("shared_hit") else 0
                scheduled = self.client.refresh_delay(delay)
                wait = max(0., scheduled - age)
                if urgent and scheduled <= delay:
                    wait = _next_timeline_poll(snapshot, interval, now, wait)
                entry.next_due = time.monotonic() + wait
                if name == "quote" and snapshot.meta.get("source") == "Schwab":
                    entry.cash_done = time.monotonic()
                    if getattr(entry, "paper_ready", None):
                        entry.paper_ready.set()
                        entry.paper_ready = None
