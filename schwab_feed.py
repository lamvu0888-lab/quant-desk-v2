"""Identity-checked underlying quotes and candles from Schwab Market Data Production."""
from collections import OrderedDict
from dataclasses import replace
from threading import Lock
from instrument_universe import INDEX_SYMBOLS, is_security
from datetime import datetime, timedelta, timezone
import time

import requests

from cash_pair import feed_issue, first_cash_gap
from market_session import ET, active_session, rth_bounds, session_state
from schwab_auth import SchwabTokens
from terminal_data import numeric, positive, price_bars, time_or_none
from tradytics_feed import Feed, FeedError, FeedStore, Snapshot
from v3_provenance import simulated_feed

UTC = timezone.utc
BASE = "https://api.schwabapi.com/marketdata/v1"
SYMBOL = "$SPX"
MINUTE = timedelta(minutes=1)
QUOTE_AGE = 30


def quote_status(feed, now, paused=False):
    if paused:
        return "PAUSED"
    if feed.error:
        return feed.error.status
    if not feed.snapshot:
        return "LOADING"
    quote = feed.obj
    if quote.get("realtime") is not True:
        return "DELAYED" if quote.get("realtime") is False else "ENTITLEMENT UNKNOWN"
    at = time_or_none(quote.get("price_at"))
    if not at or at > now or not positive(quote.get("price")):
        return "QUOTE UNVERIFIED"
    session = active_session(now)
    opened, closed = rth_bounds(session)
    if at < opened:
        return "PRIOR SESSION"
    if at.astimezone(ET).date() != session:
        return "OUTSIDE SESSION"
    if opened <= now < closed:
        return "FRESH QUOTE" if (now - at).total_seconds() <= QUOTE_AGE else "AGED"
    return "SESSION CLOSE" if at >= closed - 2 * MINUTE else "AGED"


def verified_spx_quote_view(quote, now):
    """Read the original Schwab snapshot only while its broker and receipt clocks are valid."""
    if (not quote or not quote.snapshot or simulated_feed(quote)
            or quote.snapshot.meta.get("source") != "Schwab" or quote.snapshot.meta.get("symbol") != "SPX"
            or (quote.error and (quote.error.status != "COOLDOWN" or not quote.cooldown_after_success))):
        return None
    view = replace(quote, error=None)
    row = view.obj
    if (row.get("asset_type") == "INDEX" and row.get("provider_symbol") == "$SPX" and row.get("symbol") == "SPX"
            and quote_status(view, now) == "FRESH QUOTE"
            and not feed_issue(view, "SPX", now, "Schwab", time_or_none(row.get("price_at")))):
        return view
    return None


def current_spx_pair_during_cooldown(quote, history, now):
    """Return decision-local views of verified cash data at its original broker and receipt clocks."""
    feeds = (quote, history)
    if not any(feed.error for feed in feeds):
        return None
    quote_view = verified_spx_quote_view(quote, now)
    if (not quote_view or not history.snapshot or simulated_feed(history)
            or history.snapshot.meta.get("source") != "Schwab" or history.snapshot.meta.get("symbol") != "SPX"
            or (history.error and (history.error.status != "COOLDOWN" or not history.cooldown_after_success))):
        return None
    quote_at = time_or_none(quote_view.obj.get("price_at"))
    candles = history.obj.get("candles") or []
    if not candles or history.snapshot.meta.get("session") is not None:
        return None
    latest = candles[-1]
    current_close = now.replace(second=0, microsecond=0)
    if (latest.get("closed") is not True or time_or_none(latest.get("time_utc")) != current_close - MINUTE
            or quote_at < current_close
            or feed_issue(history, "SPX", now, "Schwab", current_close)):
        return None
    return quote_view, replace(history, error=None)


def broker_symbol(symbol):
    if not is_security(symbol):
        raise FeedError("UNSUPPORTED", "This asset does not have a Schwab underlying route.")
    return "$" + symbol if symbol in INDEX_SYMBOLS else symbol


def normalize_quote(body, now, symbol="SPX"):
    requested = broker_symbol(symbol)
    obj = body.get(requested)
    if (not isinstance(obj, dict) or obj.get("assetMainType") not in (("INDEX",) if symbol in INDEX_SYMBOLS else ("EQUITY","ETF","MUTUAL_FUND"))
            or obj.get("symbol", requested) != requested):
        raise FeedError("SYMBOL UNAVAILABLE", f"Schwab did not return the requested {requested} asset.")
    raw = obj.get("quote")
    if not isinstance(raw, dict) or positive(raw.get("lastPrice")) is None:
        raise FeedError("NO QUOTE", f"Schwab returned no last price for {symbol}.")
    # A recently received response or a newer quote update cannot refresh an old last price.
    stamp = time_or_none(raw["tradeTime"]) if positive(raw.get("tradeTime")) else None
    if stamp is None and positive(raw.get("quoteTime")):
        stamp = time_or_none(raw["quoteTime"])
    stamp = stamp.isoformat() if stamp else None
    price, previous = positive(raw["lastPrice"]), positive(raw.get("closePrice"))
    realtime = obj.get("realtime") if isinstance(obj.get("realtime"), bool) else None
    change = numeric(raw.get("netPercentChange"))
    quote = {"symbol": symbol, "provider_symbol": requested, "name": (obj.get("reference") or {}).get("description") or symbol, "asset_type": obj["assetMainType"], "price": price, "price_at": stamp,
             "previous_close": previous, "realtime": realtime,
             "change_pct": change if change is not None else (100 * (price / previous - 1) if previous else None)}
    return Snapshot(quote, {"symbol": symbol, "source": "Schwab"}, now)


def normalize_history(body, now, *, daily=False, symbol="SPX", verify_history=False):
    requested = broker_symbol(symbol)
    identity = body.get("symbol")
    index = symbol in INDEX_SYMBOLS
    if ((identity != requested and not (index and identity == symbol and body.get("isIndex") is True))
            or body.get("isIndex") is not None and body["isIndex"] != index):
        raise FeedError("SYMBOL UNAVAILABLE", f"Schwab history did not identify the requested {requested} series.")
    if body.get("realtime") is False or (numeric(body.get("delay_minutes")) or 0) > 0:
        raise FeedError("DELAYED", f"Schwab marked {symbol} history as delayed.")
    raw = body.get("candles")
    if not isinstance(raw, list) or body.get("empty") is True or not raw:
        raise FeedError("NO CANDLES", f"Schwab returned no {symbol} candles for this request.", 15)
    if verify_history:
        # The chart normalizer coalesces repeated timestamps and discards raw
        # provider flags. A Swing confirmation must survive both checks first.
        from contract_sources import clean_broker_record
        if not clean_broker_record(body, "Schwab"):
            raise FeedError("UNVERIFIED BARS", "Schwab history failed source validation.")
        seen = set()
        for row in raw:
            if not clean_broker_record(row, "Schwab") or row.get("symbol", requested) != requested:
                raise FeedError("UNVERIFIED BARS", "Schwab history contains an unverified candle.")
            stamp = time_or_none(row.get("datetime"))
            if stamp is None or stamp in seen:
                raise FeedError("AMBIGUOUS BARS", "Missing or repeated Schwab candle time.")
            seen.add(stamp)
    rows = [{**r, "symbol": symbol, "time": r.get("datetime")} for r in raw
            if isinstance(r, dict) and r.get("symbol", requested) == requested]
    meta = {"symbol": symbol, "source": "Schwab"}
    return price_bars(Feed(Snapshot(rows, meta, now)), symbol, now, daily=daily)


class SchwabMarketData:
    configured = True  # constructed only with an app key and secret
    supports_futures_proxy = True

    def __init__(self, tokens):
        self.tokens = tokens
        from schwab_futures import SampledFutures
        self._futures = SampledFutures()
        self._history = OrderedDict()
        self._state_lock = Lock()
        self._cooldown_until = 0.

    @staticmethod
    def refresh_delay(seconds):
        # FeedStore also serves Tradytics, whose client can apply extra quota throttling.
        return seconds

    def _get(self, endpoint, params):
        with self._state_lock:
            remaining = self._cooldown_until - time.monotonic()
        if remaining > 0:
            raise FeedError("COOLDOWN", "Schwab market data is rate limited.", remaining)
        token = self.tokens.access_token()
        for attempt in range(2):
            try:
                response = requests.get(BASE + endpoint, params=params, timeout=(4, 8), allow_redirects=False,
                                        headers={"Authorization": "Bearer " + token, "Accept": "application/json"})
            except requests.RequestException:
                raise FeedError("UNAVAILABLE", "Schwab market data could not be reached.") from None
            if response.status_code == 401 and attempt == 0:
                token = self.tokens.access_token(rejected=token)
                continue
            break
        if response.status_code == 401:
            raise FeedError("AUTH REQUIRED", "Schwab rejected the access token. Renew local authorization.", 60)
        if response.status_code == 403:
            raise FeedError("ACCESS DENIED", "Check Schwab Market Data Production access and index entitlements.", 60)
        if response.status_code == 429:
            wait = numeric(response.headers.get("Retry-After"))
            delay = max(5, wait or 60)
            with self._state_lock:
                self._cooldown_until = max(self._cooldown_until, time.monotonic()+delay)
            raise FeedError("COOLDOWN", "Schwab market data is rate limited.", delay)
        if response.status_code != 200:
            raise FeedError("UNAVAILABLE", f"Schwab market data returned HTTP {response.status_code}.")
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise FeedError("READ ERROR", "Schwab returned an unrecognized market-data response.")
        return body

    def get(self, name, *, session=None, symbol=None, expiry=None, right=None, verify_history=False):
        if name == "paper_option_quotes":
            from contract_sources import clean_option_book
            from instrument_universe import OCC
            codes = symbol.split(",")
            if not 1 <= len(codes) <= 20 or not all(OCC.fullmatch(code) for code in codes):
                raise FeedError("INVALID CONTRACT", "Invalid batch of option identifiers.")
            padded = [code[:-15].ljust(6) + code[-15:] for code in codes]
            payload = self._get("/quotes", {"symbols": ",".join(padded), "fields":"quote"})
            received = datetime.now(UTC)
            entries, seen, duplicates = [], set(), set()
            for key, record in payload.items():
                code = str(key).replace(" ", "")
                if code in seen:
                    duplicates.add(code)
                seen.add(code)
                if (code not in codes or not clean_option_book(record, "Schwab") or record.get("assetMainType") != "OPTION"
                        or record.get("realtime") is not True or str(record.get("symbol",key)).replace(" ","") != code):
                    continue
                quote = record.get("quote")
                if not clean_option_book(quote, "Schwab") or not clean_option_book(record.get("reference", {}), "Schwab"):
                    continue
                stamp = time_or_none(quote.get("quoteTime"))
                if stamp:
                    entries.append(dict(contract=code, at=stamp, bid=positive(quote.get("bidPrice")),
                                        ask=positive(quote.get("askPrice")), bid_size=numeric(quote.get("bidSize")),
                                        ask_size=numeric(quote.get("askSize"))))
            entries = [item for item in entries if item["contract"] not in duplicates]
            return Snapshot(entries, {"source":"Schwab","delay_minutes":0}, received)
        if name == "instrument_search":
            body = self._get("/instruments", {"symbol": symbol, "projection": "desc-search"})
            matches = {}
            for row in body.get("instruments") or []:
                code = row.get("symbol") if isinstance(row, dict) else None
                if isinstance(code, str) and code.startswith("$") and code[1:] in INDEX_SYMBOLS:
                    code = code[1:]
                if is_security(code) and row.get("assetType") in ("EQUITY","ETF","INDEX"):
                    matches[code] = dict(symbol=code,name=str(row.get("description") or code))
            return Snapshot(list(matches.values())[:12], {"source":"Schwab","query":symbol},datetime.now(UTC))
        if name == "futures_proxy":
            raw = self._get("/quotes", {"symbols": "/ES,/MES", "fields": "quote,reference"})
            received = datetime.now(UTC)
            issues = {}
            observed = self._futures.observe(raw, received, issues=issues)
            meta = {"source": "Schwab", "delay_minutes": 0 if observed else None}
            if issues:
                meta["futures_issues"] = issues
            return Snapshot(observed, meta, received)
        if name in ("option_expirations", "option_chain"):
            from contract_sources import read_schwab_contracts
            return read_schwab_contracts(self,name,symbol,expiry,right)
        symbol = symbol or "SPX"
        requested = broker_symbol(symbol)
        if name == "quote":
            raw = self._get("/quotes", {"symbols": requested, "fields": "quote"})
            return normalize_quote(raw, datetime.now(UTC), symbol)
        if name not in {"history", "daily"}:
            raise ValueError("Unknown Schwab market-data feed")
        now = datetime.now(UTC)
        params = {"symbol": requested, "frequency": 1, "needExtendedHoursData": "false"}
        daily = name == "daily"
        rolling = not daily and session is None
        with self._state_lock:
            history, full_read = self._history.get(symbol, ([], 0))
        incremental = rolling and bool(history) and time.monotonic() - full_read < 1800
        if daily:
            params.update(periodType="year", period=1, frequencyType="daily")
        else:
            if session:
                bounds = rth_bounds(session)
                if not bounds or bounds[0] > now:
                    raise FeedError("NO SESSION", "No completed cash SPX session for that date.")
                start, end = bounds[0], min(now, bounds[1])
            else:
                end = now
                start = now - timedelta(days=8)
                if incremental:
                    latest = time_or_none(history[-1]["time_utc"])
                    # Repair missing decision-window bars with the normal incremental request.
                    # A two-minute tail alone never revisited a gap once it fell behind that tail.
                    opened, _ = rth_bounds(active_session(now))
                    gap = first_cash_gap(history,opened,latest+MINUTE)
                    start = max(start,min(latest-2*MINUTE,gap) if gap else latest-2*MINUTE)
            params.update(periodType="day", frequencyType="minute",
                          startDate=int(start.timestamp() * 1000), endDate=int(end.timestamp() * 1000))
        raw = self._get("/pricehistory", params)
        received = datetime.now(UTC)
        # A minute forming when the request began may appear closed when the HTTP call returns.
        rows = normalize_history(raw, now, daily=daily, symbol=symbol, verify_history=verify_history)
        if not daily:
            rows = [r for r in rows if start <= time_or_none(r["time_utc"]) < end]
        if rolling:
            if incremental:
                cutoff = (now - timedelta(days=8)).isoformat()
                merged = {r["time_utc"]: r for r in history if r["time_utc"] >= cutoff}
                merged.update((r["time_utc"], r) for r in rows)
                rows = [merged[t] for t in sorted(merged)]
            else:
                full_read = time.monotonic()
            with self._state_lock:
                self._history[symbol] = rows, full_read
                self._history.move_to_end(symbol)
                if len(self._history) > 32:
                    self._history.popitem(last=False)
        return Snapshot({"candles": rows}, {"symbol": symbol, "source": "Schwab", "session": session}, received)


def cadence(name, snapshot):
    if name == "instrument_search":
        return 3600
    if name == "futures_proxy":
        return 3 if session_state(snapshot.received_at)["status"] == "OPEN" else 60
    if name in ("daily", "option_expirations") or snapshot.meta.get("session"):
        return 300
    state = session_state(snapshot.received_at)
    opened = time_or_none(state["open_utc"])
    if state["status"] == "OPEN" or (opened and 0 <= (opened - snapshot.received_at).total_seconds() <= 60):
        if name == "history":
            candles = snapshot.data.get("candles", []) if isinstance(snapshot.data, dict) else []
            last = time_or_none(candles[-1].get("time_utc")) if candles else None
            # Ask shortly after the next close. Retry an upstream lag without
            # waiting a full receipt-based period.
            return max(3, (last + 2*MINUTE - snapshot.received_at).total_seconds() + 1.5) if last else 3
        return 5 if name in ("quote", "paper_option_quotes") else 15
    return 60


def feed_store(config):
    tokens = SchwabTokens.from_config(config)
    return FeedStore(SchwabMarketData(tokens), cadence=cadence) if tokens else None
