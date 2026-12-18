"""Background Webull reads for the dashboard and alert worker."""
from __future__ import annotations

from instrument_universe import root_matches
import threading
import time
from cash_pair import first_cash_gap
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

from data_utils import BudgetPause, DataError, records, reported_delay, safe_error
from footprint_policy import DISABLED as FOOTPRINT_DISABLED, footprint_enabled
from futures_proxy import activity, choose_contract, footprint_points, footprint_distribution, merge_footprint, verified_bar_entitlement
from futures_proxy import webull_price_denial
from live_chain import contract_symbol, occ_info, unwrap
from market_session import active_session, ET, rth_bounds, session_state
from my_webull_adapter import WebullSDKAdapter, WebullSymbolUnavailable, category_for, normalize_candles, normalize_quote
from rate_control import RequestBudget
from terminal_data import INDICES, numeric, time_or_none, valid_date
from tradytics_feed import Feed, FeedError, Snapshot

UTC = timezone.utc
OPTION_REFRESH_SECONDS = 15
DEFAULT_WORKSPACE_STRIKES = 10
MAX_WORKSPACE_STRIKES = 50
BAR_RETRY_SECONDS = 5
MINUTE = timedelta(minutes=1)
INDEX_SYMBOLS = INDICES | {"SPXW"}


def price_source(symbol, preference, webull, schwab=False):
    if symbol == "SPX" and (preference == "Schwab" or preference == "Auto" and schwab):
        return "Schwab"
    if preference == "Schwab" or preference == "Auto" and schwab and (symbol in INDEX_SYMBOLS or not webull):
        return "Schwab"
    if (symbol == "SPX" or symbol not in INDEX_SYMBOLS) and (preference == "Webull" or preference == "Auto" and webull):
        return "Webull"
    return "Tradytics"


def supports_options(symbol):
    return symbol not in INDEX_SYMBOLS or symbol in {"SPX", "XSP"}


@dataclass
class _Entry:
    feed: Feed = Feed()
    due: float = 0.0
    started: float = 0.0


def _symbol_in_payload(payload, symbol):
    if isinstance(payload, dict):
        return (payload.get("symbol") == symbol or symbol in payload or
                any(_symbol_in_payload(payload.get(key), symbol) for key in ("data", "result", "rows", "bars")))
    if isinstance(payload, list):
        return any(_symbol_in_payload(row, symbol) for row in payload)
    return False


def _error(exc):
    if isinstance(exc, BudgetPause):
        return FeedError("COOLDOWN", str(exc), exc.seconds)
    if isinstance(exc, WebullSymbolUnavailable):
        return FeedError("SYMBOL UNAVAILABLE", safe_error(exc), 300)
    return FeedError("WEBULL UNAVAILABLE", safe_error(exc), 20)


class WebullFeedStore:
    def __init__(self, settings, app_key=None, app_secret=None, region=None, *, adapter_factory=None):
        self.settings = settings
        self._history_count = max(610, settings.history_count)
        self.budget = RequestBudget(settings.max_requests)
        self._adapter_factory = adapter_factory or (lambda: WebullSDKAdapter(
            settings, app_key=app_key, app_secret=app_secret, region=region))
        self._adapter = None
        self._adapter_error = None
        self._adapter_retry = 0.0
        self._adapter_lock = threading.Lock()
        self._lock = threading.RLock()
        self._closed = False
        self._entries = {kind: OrderedDict() for kind in ("quote", "history", "options", "futures", "futures_footprint", "footprint")}
        self._category_hints = OrderedDict()
        self._pending = {kind: 0 for kind in self._entries}
        self._pools = {kind: ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"webull-{kind}")
                       for kind in self._entries}
        # Only the option worker accesses the discovery cache.
        self._contracts = OrderedDict()
        # Prices discover one contract per root/session; footprint always uses that exact contract.
        self._futures_contracts = OrderedDict()

    def _client(self):
        with self._adapter_lock:
            if self._adapter is None:
                if time.monotonic() < self._adapter_retry:
                    raise DataError(self._adapter_error)
                try:
                    self._adapter = self._adapter_factory()
                    self._adapter_error = None
                except Exception as exc:
                    self._adapter_error = safe_error(exc)
                    self._adapter_retry = time.monotonic() + 30
                    raise DataError(self._adapter_error) from None
            return self._adapter

    def auth_diagnostics(self):
        adapter = self._adapter
        auth = getattr(adapter, "_auth", None)
        error = getattr(adapter, "last_auth_error", None) or self._adapter_error
        expires = getattr(auth, "expires", None)
        return {"Authorization store": "Shared PostgreSQL" if self.settings.webull_auth_dsn else "Local encrypted SQLite",
                "Last successful API request (UTC)": getattr(adapter, "last_success", None),
                "Reported token expiry (UTC)": expires.isoformat() if expires else None,
                "Last authorization validation (UTC)": getattr(adapter, "last_auth_check", None),
                "Authentication error at (UTC)": getattr(adapter, "last_auth_error_at", None),
                "Last authentication error": error,
                "Connection": ("REAUTH REQUIRED" if error and "REAUTH REQUIRED" in error and
                               (adapter is None or getattr(adapter, "_auth_failed", False)) else
                               "Waiting for authorization" if self._adapter_error or getattr(adapter, "_auth_failed", False)
                               else "Authorized request observed" if getattr(adapter, "last_success", None) else "Unverified")}

    def request_diagnostics(self):
        adapter = self._adapter
        return adapter.request_errors() if adapter is not None else []

    def close(self):
        with self._lock:
            self._closed = True
            for pool in self._pools.values():
                pool.shutdown(wait=False, cancel_futures=True)

    def refresh(self, symbol=None):
        with self._lock:
            for entries in self._entries.values():
                for key,entry in entries.items():
                    ticker = key[0] if isinstance(key,tuple) else key
                    if symbol is None or (ticker == symbol and not entry.feed.error):
                        entry.due = 0

    def _entry(self, kind, key):
        entries = self._entries[kind]
        entry = entries.setdefault(key, _Entry())
        entries.move_to_end(key)
        if len(entries) > 48:
            old = next((k for k, e in entries.items() if k != key and not e.feed.loading), None)
            if old is not None:
                entries.pop(old)
        return entry

    def _schedule(self, kind, entries, read, *args):
        started = time.monotonic()
        for entry in entries.values():
            entry.feed = replace(entry.feed, loading=True)
            entry.started = started
        self._pending[kind] += 1
        future = self._pools[kind].submit(read, *args)
        future.add_done_callback(lambda result: self._finish(kind, entries, result))

    def _finish(self, kind, entries, future):
        with self._lock:
            self._pending[kind] -= 1
            try:
                snapshots = future.result()
            except Exception as exc:
                error = _error(exc)
                if kind == "futures" and (stage := webull_price_denial(error)):
                    # Back off this root/session only. Share no cooldown with
                    # cash, options, Schwab, or the other futures contract.
                    error = FeedError("FUTURES ACCESS DENIED", f"Futures {stage}: HTTP 403.", 900)
                snapshots = dict.fromkeys(entries, error)
            for key, entry in entries.items():
                snapshot = snapshots[key]
                if isinstance(snapshot, FeedError):
                    if snapshot.status == "COOLDOWN" and entry.feed.snapshot:
                        entry.feed = replace(entry.feed, loading=False)
                    else:
                        entry.feed = Feed(entry.feed.snapshot, snapshot)
                    delay = snapshot.retry_seconds
                else:
                    entry.feed = Feed(snapshot)
                    delay = self._refresh_delay(kind, snapshot)
                now = time.monotonic()
                # Space successful quote requests from their start. A slow response
                # gets a small recovery interval; failures always wait the full retry.
                if kind == "quote" and isinstance(snapshot, Snapshot):
                    entry.due = max(entry.started + delay, now + .1)
                else:
                    entry.due = now + delay
                if kind == "quote":
                    entry.successful = isinstance(snapshot, Snapshot)
                    entry.completed = now
                    if getattr(entry, "paper_ready", None):
                        entry.paper_ready.set()
                        entry.paper_ready = None

    @property
    def quote_poll_seconds(self):
        minimum = 5 if self.settings.endpoint == "api.sandbox.webull.com" else 2
        return max(minimum, self.settings.quote_seconds)

    def _refresh_delay(self, kind, snapshot):
        now = snapshot.received_at
        opened = session_state(now)["status"] == "OPEN"
        if kind == "options":
            if not opened:
                return 60
            # A wider UI sample can require up to six snapshot calls. Space
            # those refreshes to keep the default sustained request envelope.
            width = snapshot.meta.get("workspace_strikes", DEFAULT_WORKSPACE_STRIKES)
            return OPTION_REFRESH_SECONDS * ((2 * width + 40) // 40)
        if kind == "footprint":
            return 20 if opened else 180
        if kind in ("futures", "futures_footprint"):
            if not opened and not snapshot.meta.get("globex"):
                return 180
            points = snapshot.data.get("points", [])
            last = time_or_none(points[-1].get("time")) if points else None
            if not last:
                return 15
            # Refresh shortly after the next minute closes, not every 65 seconds
            # (which drifts past the exact cash close). Retry an upstream lag.
            return max(BAR_RETRY_SECONDS, (last + MINUTE - now).total_seconds() + 2)
        if kind == "quote":
            return self.quote_poll_seconds if opened else 30
        if not opened:
            return self.settings.candle_seconds
        last = time_or_none(snapshot.data.get("last_bar_utc"))
        next_close = last + 2 * MINUTE if last else now
        return max(BAR_RETRY_SECONDS, (next_close - now).total_seconds() + 1.5)

    def expedite_paper_cash(self, symbols, ready):
        with self._lock:
            for (ticker, _), entry in self._entries["quote"].items():
                if ticker in symbols:
                    entry.paper_ready = ready
                    if getattr(entry, "successful", False) and not entry.feed.loading:
                        entry.due = min(entry.due, max(entry.started + 2, entry.completed + .1))

    def prices(self, symbols, *, paused=False):
        """Return cached observations immediately and batch due symbols by category."""
        now = time.monotonic()
        result = defaultdict(dict)
        with self._lock:
            groups = defaultdict(list)
            for symbol in dict.fromkeys(symbols):
                if symbol == "SPX" or symbol not in INDEX_SYMBOLS:
                    category = self._category_hints.get(symbol) or category_for(symbol, self.settings.category)
                    groups[category].append(symbol)
            for kind in ("quote", "history"):
                for category, tickers in groups.items():
                    entries = {ticker: self._entry(kind, (ticker, category)) for ticker in tickers}
                    due = {ticker: entry for ticker, entry in entries.items()
                           if not entry.feed.loading and now >= entry.due}
                    if due and not (self._closed or paused) and self._pending[kind] < 2:
                        previous = {ticker: entry.feed.obj for ticker, entry in due.items()}
                        self._schedule(kind, due, self._read_prices, kind, category, previous)
                    for ticker, entry in entries.items():
                        result[ticker][kind] = entry.feed
        return result

    def stock_footprint(self, ticker, *, paused=False):
        if not footprint_enabled():
            return Feed(error=FeedError("FOOTPRINT DISABLED", FOOTPRINT_DISABLED, 86400))
        with self._lock:
            entry = self._entry("footprint", ticker)
            if not (paused or self._closed or entry.feed.loading) and time.monotonic() >= entry.due:
                self._schedule("footprint", {ticker: entry}, self._read_footprint, ticker)
            return entry.feed

    def _read_footprint(self, ticker):
        if not footprint_enabled():
            return {ticker: FeedError("FOOTPRINT DISABLED", FOOTPRINT_DISABLED, 86400)}
        client = self._client()
        started = datetime.now(UTC)
        raw = client.request("Stock footprint", client.data.market_data.get_footprint, self.budget,
                             symbols=[ticker], category=self._category_hints.get(ticker) or category_for(ticker, self.settings.category),
                             timespan="M1", count="420", real_time_required=False, trading_sessions="RTH")
        now = datetime.now(UTC)
        if not _symbol_in_payload(raw, ticker) or reported_delay(raw, ticker) != 0:
            raise DataError("Footprint symbol or zero-delay entitlement unverified.")
        points = []
        for row in records(raw, ticker):
            start = time_or_none(row.get("time"))
            buy, sell = numeric(row.get("buy_total")), numeric(row.get("sell_total"))
            if (row.get("closed") is not False and not row.get("forming") and start
                    and row.get("symbol", ticker) == ticker
                    and not start.second and not start.microsecond and start + MINUTE <= started
                    and buy is not None and sell is not None and min(buy, sell) >= 0):
                point = {"time": (start + MINUTE).isoformat(), "delta": buy - sell, "volume": buy + sell}
                if _symbol_in_payload(raw, ticker):
                    distribution = footprint_distribution(row, buy, sell)
                    if distribution:
                        point["volume_at_price"] = distribution
                points.append(point)
        return {ticker: Snapshot({"points": points}, {"symbol": ticker, "delay_minutes": 0, "sandbox": self.settings.endpoint == "api.sandbox.webull.com"}, now)}

    def futures_activity(self, root, now, day, *, paused=False):
        key = (root, str(day))
        with self._lock:
            entry = self._entry("futures", key)
            if not (paused or self._closed or entry.feed.loading) and time.monotonic() >= entry.due:
                self._schedule("futures", {key: entry}, self._read_futures, key)
            feed = entry.feed
            contract = self._futures_contracts.get(key)
            if not contract and feed.snapshot:
                contract = feed.obj.get("contract")
            if not contract:
                return feed
            if not footprint_enabled():
                if feed.snapshot:
                    return replace(feed, snapshot=replace(feed.snapshot, data={
                        **feed.obj, "footprint_status": "FOOTPRINT DISABLED", "footprint_received_at": None,
                    }))
                return feed
            fp_key = (contract, str(day))
            footprint = self._entry("futures_footprint", fp_key)
            if (not (paused or self._closed or footprint.feed.loading) and
                    time.monotonic() >= footprint.due):
                self._schedule("futures_footprint", {fp_key: footprint}, self._read_futures_footprint, fp_key)
            fp = footprint.feed
            if feed.error or not feed.snapshot or feed.obj.get("contract") != contract:
                return feed
            bars = feed.obj["points"]
            points = merge_footprint(bars, fp.obj.get("points", [])) if not fp.error else bars
            status = (fp.error.status if fp.error else "Aligned footprint available"
                      if any(point["delta"] is not None for point in points) else
                      "Waiting for aligned zero-delay footprint")
            return replace(feed, snapshot=replace(feed.snapshot, data={
                **feed.obj, "points": points, "footprint_status": status,
                "footprint_received_at": fp.snapshot.received_at.isoformat() if fp.snapshot and not fp.error else None,
            }))

    def cached_futures_footprint(self, root, day):
        if not footprint_enabled():
            return None, Feed(error=FeedError("FOOTPRINT DISABLED", FOOTPRINT_DISABLED, 86400))
        with self._lock:
            contract = self._futures_contracts.get((root, str(day)))
            cached = self._entries["futures_footprint"].get((contract, str(day)))
            return contract, cached.feed if cached else Feed()

    def globex_activity(self, root, day):
        # A separate key keeps overnight bars out of the SPX cash-session proxy.
        key = (root, str(day), "globex")
        with self._lock:
            entry = self._entry("futures", key)
            if not (self._closed or entry.feed.loading) and time.monotonic() >= entry.due:
                self._schedule("futures", {key: entry}, self._read_futures, key)
            return entry.feed

    def _read_futures(self, key):
        root, day = key[:2]
        extended = len(key) == 3 and key[2] == "globex"
        if extended:
            from datetime import date
            from futures_lab.sessions import bounds
            opened, closed = bounds(date.fromisoformat(day))
        else:
            opened, closed = rth_bounds(day)
        now = datetime.now(UTC)
        client = self._client()
        if not (contract := self._futures_contracts.get(key)):
            instruments = WebullFeedStore._background_request(self,"Futures contracts", client.data.instrument.get_futures_instrument,
                                         category="US_FUTURES", code=root, status="OC")
            contract = choose_contract(records(instruments), root, day)
            self._futures_contracts[key] = contract
            if len(self._futures_contracts) > 16:
                self._futures_contracts.popitem(last=False)
        start = max(opened, min(now, closed) - 419 * MINUTE) if extended else opened
        bars = WebullFeedStore._background_request(self,"Futures candles", client.data.futures_market_data.get_futures_history_bars,
                              symbols=contract, category="US_FUTURES", timespan="M1",
                              count="420", real_time_required=True,
                              start_time=int(start.timestamp() * 1000), end_time=int(min(now, closed).timestamp() * 1000))
        if not _symbol_in_payload(bars, contract):
            raise DataError("Futures candles: the requested contract identity is unverified.")
        # The documented bars response has no delay field. Keep the live entitlement
        # requirement, but obtain its explicit value from the same contract's snapshot.
        if reported_delay(bars, contract) is None:
            quote = WebullFeedStore._background_request(self,"Futures snapshot", client.data.futures_market_data.get_futures_snapshot,
                                   symbols=contract, category="US_FUTURES")
            bars = verified_bar_entitlement(bars, quote, contract, datetime.now(UTC))
        # Use the request start, not receipt, to reject a forming minute even if
        # the download crossed its close. Explicitly unclosed bars stay excluded.
        points = activity(bars, None, contract, now, day, session_bounds=(opened, closed)) if extended else activity(bars, None, contract, now, day)
        return {key: Snapshot({"contract": contract, "points": points},
                              {"symbol": contract, "delay_minutes": 0, **({"globex": True} if extended else {}),
                               "sandbox": self.settings.endpoint == "api.sandbox.webull.com"}, datetime.now(UTC))}

    def _read_futures_footprint(self, key):
        if not footprint_enabled():
            return {key: FeedError("FOOTPRINT DISABLED", FOOTPRINT_DISABLED, 86400)}
        contract, day = key
        now = datetime.now(UTC)
        client = self._client()
        try:
            payload = WebullFeedStore._background_request(self,"Futures footprint", client.data.futures_market_data.get_futures_footprint,
                                     symbols=contract, category="US_FUTURES", timespan="M1",
                                     count="420", real_time_required=False, trading_sessions="RTH")
        except DataError as exc:
            message = safe_error(exc)
            if "HTTP 403" in message or "MARKET_DATA_NOT_SUBSCRIBED" in message:
                return {key: FeedError("FOOTPRINT ACCESS DENIED", "Webull rejected the footprint request.", 300)}
            raise
        if not _symbol_in_payload(payload, contract) or reported_delay(payload, contract) != 0:
            raise DataError("Futures footprint: contract or zero-delay entitlement unverified.")
        points = footprint_points(payload, contract, now, day)
        return {key: Snapshot({"points": points}, {"symbol": contract, "delay_minutes": 0,
                                          "sandbox": self.settings.endpoint == "api.sandbox.webull.com"}, datetime.now(UTC))}

    def _read_prices(self, kind, category, previous):
        client = self._client()
        started = datetime.now(UTC)
        tickers = tuple(previous)
        if kind == "quote":
            raw = client.quote_batch(tickers, category, self.budget)
        else:
            # Keep a warm history and request a short overlapping tail on normal updates.
            recent = all(data and started - time_or_none(data["last_bar_utc"]) < 7 * MINUTE
                         for data in previous.values())
            count = self._history_count
            if recent:
                opened, _ = rth_bounds(active_session(started))
                count = 10
                for previous_data in previous.values():
                    through = time_or_none(previous_data["last_bar_utc"])+MINUTE
                    gap = first_cash_gap(previous_data.get("candles",[]),opened,through)
                    if gap:
                        count = max(count, min(self._history_count, 2+(started-gap)//MINUTE))
            raw = client.history_batch(tickers, category, count, self.budget)
        received = datetime.now(UTC)
        result = {}
        for ticker in tickers:
            try:
                if kind == "quote":
                    if category != "US_INDEX" and self.settings.category == "AUTO" and not _symbol_in_payload(raw, ticker):
                        with self._lock:
                            if ticker not in self._category_hints:
                                self._category_hints[ticker] = "US_ETF" if category == "US_STOCK" else "US_STOCK"
                                if len(self._category_hints) > 48:
                                    self._category_hints.popitem(last=False)
                    data = normalize_quote(raw, ticker, now=received)
                else:
                    if (len(tickers) > 1 or category == "US_INDEX") and not _symbol_in_payload(raw, ticker):
                        raise DataError("Webull returned no bars identified with this ticker")
                    data = normalize_candles(raw, ticker, now=started)
                    if previous[ticker] and data["last_bar_utc"] < previous[ticker]["last_bar_utc"]:
                        raise DataError("Webull candle response is older than the previous update")
                    merged = {bar["time_utc"]: bar for bar in previous[ticker].get("candles", [])}
                    merged.update({bar["time_utc"]: bar for bar in data["candles"]})
                    data["candles"] = [merged[stamp] for stamp in sorted(merged)[-self._history_count:]]
                    # Keep the actual latest market time in this response for freshness checks.
                    data["received_utc"] = received.isoformat()
                result[ticker] = Snapshot(data, {"symbol": ticker, "source": "Webull", "delay_minutes": data["delay_minutes"],
                                                 "sandbox": self.settings.endpoint == "api.sandbox.webull.com"}, received)
            except DataError as exc:
                result[ticker] = _error(exc)
        return result

    def options(self, symbol, expiry, spot, now, *, paused=False, browse=False, workspace_side=None,
                workspace_strikes=DEFAULT_WORKSPACE_STRIKES, exact_strike=None):
        day = valid_date(expiry)
        bounds = rth_bounds(day) if day else None
        unanchored = spot is None
        if (not supports_options(symbol) or not bounds or now >= bounds[1]
                or unanchored and not (browse and symbol == "XSP")):
            return Feed()
        # A display sample must never enter the spot-anchored cache used by analysis.
        key = (symbol, expiry, "browse") if unanchored else (symbol, expiry)
        if exact_strike is not None and workspace_side in ("call", "put"):
            key = (symbol, expiry, "exact", workspace_side, exact_strike)
        elif not unanchored and workspace_side in ("call", "put"):
            # UI-only expanded quotes never replace the existing trading/analysis sample.
            count = max(1, min(MAX_WORKSPACE_STRIKES, int(workspace_strikes)))
            # Bucket reads so small display adjustments can reuse the same quotes.
            width = ((count + 9) // 10) * 10
            key += ("workspace", workspace_side, width)
        with self._lock:
            entry = self._entry("options", key)
            if (not (paused or self._closed or entry.feed.loading) and self._pending["options"] < 2
                    and time.monotonic() >= entry.due):
                self._schedule("options", {key: entry}, self._read_options, key, spot, bounds[1])
            return entry.feed

    def _background_request(self, label, method, **params):
        # Background sequences share pacing and preserve capacity for current prices.
        for attempt in range(3):
            try:
                return self._client().request(label, method, self.budget,
                                              budget_reserve=max(4, getattr(self.settings,"max_requests",45) // 4), **params)
            except BudgetPause as exc:
                if exc.seconds > 1.1 or attempt == 2:
                    raise
                time.sleep(exc.seconds)

    def _option_request(self, label, method, **params):
        return WebullFeedStore._background_request(self,label,method,**params)

    def _discover(self, key, root, spot):
        symbol, expiry = key[:2]
        saved = self._contracts.get(key)
        width = self.settings.strike_width
        if (saved and time.monotonic() - saved[0] < self.settings.discovery_seconds
                and (spot is None and saved[1] is None or spot and saved[1]
                     and abs(spot / saved[1] - 1) < width / 3)):
            return saved[2]
        filters = {}
        if symbol in {"SPX", "XSP"}:
            filters["root_symbol"] = root
        # Apply the paired date filters used by the verified XSP route to every
        # listing. Filtering only after pagination can exhaust the page budget
        # on contracts belonging to other expirations.
        filters["end_date"] = expiry
        if len(key) == 5 and key[2] == "exact":
            low = high = key[4]
            filters.update(strike_price_gte=str(low), strike_price_lte=str(high))
        elif spot is not None:
            low, high = round(spot * (1 - width), 3), round(spot * (1 + width), 3)
            filters.update(strike_price_gte=str(low), strike_price_lte=str(high))
        contracts, seen, cursor = {}, set(), None
        method = self._client().data.instrument.list_option_contracts
        for _ in range(min(4, self.settings.max_pages)):
            raw = self._option_request("Option discovery", method, category="US_OPTION", underlying_symbols=symbol,
                                       status="LISTING", start_date=expiry, pagination_key=cursor, **filters)
            rows, cursor = unwrap(raw)
            for row in rows:
                if not isinstance(row, dict):
                    continue
                code = str(contract_symbol(row) or "").replace(" ", "").upper()
                try:
                    series, expires, right, strike = occ_info(code)
                except DataError:
                    continue
                underlying = row.get("underlying_symbol")
                if symbol == "SPX" and underlying in ("SPX", "SPXW"):
                    underlying = symbol
                standard = row.get("def_type") == "STANDARD"
                if (symbol == "SPX" and series != root or not root_matches(series, symbol,
                        {"symbol": underlying, "standard": standard}) or expires.isoformat() != expiry
                        or spot is not None and not low <= strike <= high or underlying not in (None, symbol)
                        or row.get("def_type") not in (None, "STANDARD") or not (numeric(row.get("multiplier")) or 0) > 0):
                    continue
                multiplier = numeric(row["multiplier"])
                style = row.get("exercise_style") or row.get("style")
                settlement = row.get("settlement_type")
                if symbol == "XSP":
                    if (series != "XSP" or row.get("root_symbol") not in (None, "XSP")
                            or underlying != "XSP" or not standard or multiplier != 100
                            or style not in ("E", "EUROPEAN")
                            or row.get("settlement_method") != "CASH"
                            or settlement not in (None, "P", "PM")):
                        continue
                    settlement = "PM"  # exact XSP root, confirmed cash; see Cboe specs
                contracts[code] = {"contract": code, "symbol": symbol, "root": series, "expiry": expiry,
                                   "type": "call" if right == "C" else "put", "strike": strike,
                                   "multiplier": multiplier, "standard": standard or multiplier == 100,
                                   "exercise_style": style, "settlement_type": settlement}
            if not cursor:
                break
            if cursor in seen or not rows:
                raise DataError("Webull option discovery returned an invalid cursor")
            seen.add(cursor)
        else:
            # The browse path intentionally shows a sample, never an exhaustive listing.
            if spot is not None:
                raise DataError("Webull option discovery exceeded the page limit")
        if not contracts:
            raise DataError(f"Webull returned no standard {root} contracts for {expiry}")
        self._contracts[key] = (time.monotonic(), spot, contracts)
        self._contracts.move_to_end(key)
        if len(self._contracts) > 48:
            self._contracts.popitem(last=False)
        return contracts

    def _read_options(self, key, spot, expires_at):
        symbol, expiry = key[:2]
        root = "SPXW" if symbol == "SPX" else symbol
        workspace_side, width = key[3:] if len(key) == 5 and key[2] == "workspace" else (None, None)
        exact = len(key) == 5 and key[2] == "exact"
        contracts = self._discover(key[:2] if workspace_side else key, root, key[4] if exact else spot)
        # Without spot, show a bounded sample spread across listed strikes, not a synthetic ATM.
        selected = []
        for right in (workspace_side,) if workspace_side else ("call", "put"):
            rows = [row for row in contracts.values() if row["type"] == right]
            if exact:
                rows = [row for row in rows if row["strike"] == key[4] and right == key[3]]
            elif workspace_side:
                # Nearest distinct strikes on each side of spot, with exact ATM separate.
                ordered = sorted(rows, key=lambda row: (abs(row["strike"] - spot), row["contract"]))
                above = {row["strike"]: row for row in reversed(ordered) if row["strike"] > spot}
                below = {row["strike"]: row for row in reversed(ordered) if row["strike"] < spot}
                atm = next((row for row in ordered if row["strike"] == spot), None)
                rows = ([above[strike] for strike in sorted(above)[:width]]
                        + [below[strike] for strike in sorted(below, reverse=True)[:width]]
                        + ([atm] if atm else []))
            elif spot is not None:
                rows = sorted(rows, key=lambda row: (abs(row["strike"] - spot), row["strike"]))[:10]
            else:
                rows.sort(key=lambda row: (row["strike"], row["contract"]))
                if len(rows) > 10:
                    rows = [rows[round(i * (len(rows)-1) / 9)] for i in range(10)]
            selected.extend(row["contract"] for row in rows)
        rows, batch_delays = [], []
        # Keep the existing per-request maximum even for a wider workspace sample.
        for offset in range(0, len(selected), 20):
            raw = self._option_request("Option snapshots", self._client().data.option_market_data.get_option_snapshot,
                                       category="US_OPTION", symbols=",".join(selected[offset:offset + 20]))
            batch, _ = unwrap(raw)
            rows.extend(batch)
            batch_delays.append(reported_delay(raw))
        received = datetime.now(UTC)
        delay = max((item for item in batch_delays if item is not None), default=None)
        if delay == 0 and None in batch_delays:
            delay = None
        parsed = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            code = str(contract_symbol(row) or "").replace(" ", "").upper()
            if code not in selected:
                continue
            if code in parsed:
                raise DataError("Webull returned a duplicate option snapshot")
            stamp = time_or_none(row.get("quote_time"))
            parsed[code] = {**contracts[code], "expiry_utc": expires_at.isoformat(),
                            "bid": numeric(row.get("bid")), "ask": numeric(row.get("ask")),
                            "bid_size": numeric(row.get("bid_size")), "ask_size": numeric(row.get("ask_size")),
                            "iv": numeric(row.get("imp_vol")), "volume": numeric(row.get("volume")),
                            "open_interest": numeric(row.get("open_interest")),
                            **{field: numeric(row.get(field)) for field in ("delta", "gamma", "vega", "theta")},
                            "updated_at": stamp.isoformat() if stamp else None,
                            "delay_minutes": reported_delay(row, code)}
        meta = {"symbol": symbol, "root": root, "expiry": expiry, "discovered": len(contracts),
                "requested": len(selected), "source": "Webull", "delay_minutes": delay,
                "sandbox": self.settings.endpoint == "api.sandbox.webull.com"}
        if workspace_side:
            meta["workspace_strikes"] = width
        if spot is None:
            meta["coverage_note"] = ("Without an XSP index quote, Webull shows a sample of up to "
                                     "10 strikes per side from a limited set of listing pages.")
        return {key: Snapshot(list(parsed.values()), meta, received)}


def webull_price_quality(quote, bars, settings, now, *, paused=False, ticker=None):
    """Use observed market times. Missing delay metadata is reported separately."""
    q, h = quote.obj, bars.obj
    day = now.astimezone(ET).date()
    stamp = time_or_none(q.get("price_time_utc"))
    bid_ask = time_or_none(q.get("quote_time_utc"))
    price, kind = q.get("last_price"), "Index value" if q.get("ticker") == "SPX" else "Last trade"
    if ((ticker or q.get("ticker")) != "SPX" and (stamp is None or now - stamp > timedelta(seconds=settings.quote_max_age))
            and bid_ask and q.get("midpoint") and 0 <= (now - bid_ask).total_seconds() <= settings.quote_max_age):
        stamp, price, kind = bid_ask, q["midpoint"], "Bid/ask midpoint"
    last = time_or_none(h.get("last_bar_utc"))
    bar_close = last + MINUTE if last else None
    price_age = (now - stamp).total_seconds() if stamp else None
    bar_age = (now - bar_close).total_seconds() if bar_close else None
    allowed = not paused and settings.endpoint == "api.webull.com"
    # An index snapshot may omit the delay field. Require the same-symbol M1
    # response to explicitly report zero delay before using an SPX quote.
    index_delay_verified = ((ticker or q.get("ticker")) != "SPX" or
                            (h.get("delay_minutes") == 0 and bar_close is not None and
                             bar_close.astimezone(ET).date() == day and bar_age is not None and 0 <= bar_age <= 120))
    quote_ok = bool(allowed and not quote.error and price and stamp and stamp.astimezone(ET).date() == day
                    and 0 <= price_age <= settings.quote_max_age and q.get("delay_minutes") in (None, 0)
                    and index_delay_verified)
    bars_ok = bool(allowed and not bars.error and bar_close and bar_close.astimezone(ET).date() == day
                   and 0 <= bar_age <= 120 and h.get("delay_minutes") in (None, 0) and index_delay_verified)
    reasons = []
    if not allowed:
        reasons.append("Webull polling is paused." if paused else "Webull sandbox data is for testing.")
    if not quote_ok:
        reasons.append(str(quote.error) if quote.error else "Waiting for a fresh Webull price timestamp.")
    if not index_delay_verified:
        reasons.append("Waiting for explicit zero-delay SPX candle entitlement from Webull.")
    if not bars_ok:
        reasons.append(str(bars.error) if bars.error else "Waiting for a recent completed Webull 1-minute candle.")
    if len(h.get("candles", [])) < 121:
        reasons.append("At least 121 completed one-minute candles are needed for forecasts.")
    regular = session_state(now)["status"] == "OPEN"
    if not regular:
        reasons.append("Waiting for the regular session.")
    return {"quote_ready": quote_ok and regular, "bars_ready": bars_ok, "forecast_ready": not reasons,
            "price": price, "price_kind": kind, "price_time_utc": stamp.isoformat() if stamp else None,
            "price_age_seconds": price_age, "candle_age_seconds": bar_age, "delay_minutes": q.get("delay_minutes"),
            "status": "Fresh" if quote_ok and regular else "Waiting for quote", "reasons": reasons}
