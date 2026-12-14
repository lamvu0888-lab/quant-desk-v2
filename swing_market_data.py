"""Read-only Swing inputs from the worker's existing market-data clients."""
from datetime import datetime, timedelta, timezone

from data_utils import DataError, reported_delay
from focus_universe import FOCUS_SYMBOLS
from instrument_universe import INDEX_SYMBOLS, is_security
from market_session import ET, calendar, rth_bounds
from my_webull_adapter import aggregate_candles, category_for, normalize_candles
from schwab_feed import SchwabMarketData
from terminal_data import numeric, positive, time_or_none
from tradytics_feed import FeedError, Snapshot
from v3_provenance import display_only
from webull_feed import _symbol_in_payload

UTC = timezone.utc
MINUTE = timedelta(minutes=1)
QUARTER = 15 * MINUTE


def _clean(row, symbol):
    return (isinstance(row, dict) and row.get("symbol", symbol) == symbol
            and not display_only(row) and row.get("realtime") is not False
            and not any(row.get(k) for k in ("forming", "stale", "delayed"))
            and numeric(row.get("delay_minutes", 0)) == 0)


def _clean_webull(payload, symbol):
    """Check the response wrappers and bar flags before normalization drops them."""
    if isinstance(payload, list):
        return all(_clean_webull(item, symbol) for item in payload)
    if not isinstance(payload, dict):
        return False
    if payload.get("forming") is True or payload.get("closed") is False:
        return True  # normalize_candles excludes these minutes
    return _clean(payload, symbol) and all(
        _clean_webull(payload[key], symbol)
        for key in (symbol, "result", "data", "bars", "items", "list", "rows")
        if isinstance(payload.get(key), (list, dict)))


def _weekly_closes(rows, scan_day):
    """Use the final exchange session of each prior week, including holiday weeks."""
    monday = scan_day - timedelta(days=scan_day.weekday())
    dates = {}
    for row in rows:
        at = time_or_none(row.get("time_utc"))
        if not at or at.date() >= monday:
            continue
        if at.date() in dates:
            raise FeedError("AMBIGUOUS DAILY BARS", "Duplicate daily bars.")
        dates[at.date()] = positive(row.get("close"))
    closes = []
    for i in range(1, 22):
        week = monday - timedelta(weeks=i)
        last = calendar().date_to_session(str(week + timedelta(days=4)), direction="previous").date()
        if last < week or not dates.get(last):
            break
        closes.append(dict(time=datetime.combine(week, datetime.min.time(), UTC).isoformat(),
                           close=dates[last]))
    if len(closes) < 20:
        raise FeedError("INCOMPLETE WEEKLY BARS", "Prior weekly closes unavailable.")
    return list(reversed(closes))


def _quarters(rows, symbol, opening, cutoff, source, received):
    valid = []
    for row in rows:
        if not isinstance(row, dict):
            raise FeedError("UNVERIFIED BARS", "Invalid minute record.")
        at = time_or_none(row.get("time_utc"))
        if not at or at < opening or at + MINUTE > cutoff:
            continue
        if not _clean(row, symbol) or row.get("closed") is not True:
            raise FeedError("UNVERIFIED BARS", "The session contains an unverified minute.")
        values = [positive(row.get(key)) for key in ("open", "high", "low", "close")]
        if (not all(values) or not values[2] <= min(values[0], values[3])
                <= max(values[0], values[3]) <= values[1]):
            raise FeedError("INVALID BARS", "Invalid minute prices.")
        valid.append(dict(time_utc=at.isoformat(), open=values[0], high=values[1], low=values[2],
                          close=values[3], volume=numeric(row.get("volume"))))
    grouped = aggregate_candles(valid, 15)
    # Do not manufacture a confirmation from a partial bar, stale tail, or
    # segments spliced across brokers. A gap may hide an earlier trigger.
    if len(grouped) != (cutoff - opening) // QUARTER or not grouped:
        raise FeedError("INCOMPLETE 15M BARS", "Waiting for a complete session through the latest 15m close.")
    return Snapshot([dict(row, time=row["time_utc"]) for row in grouped],
                    dict(symbol=symbol, source=source), received)


class SwingMarketData:
    """Keep screener/news on Tradytics. Never dispatch retired price or chain products."""

    universe = FOCUS_SYMBOLS

    def __init__(self, client, schwab, webull, *, clock=None):
        self.client = client
        self.schwab = schwab
        self.webull = webull
        self.clock = clock or (lambda: datetime.now(UTC))

    def get(self, name, **params):
        if name not in ("screener", "signals", "swing_news", "swing_earnings"):
            raise FeedError("UNSUPPORTED", "Not a supported Swing research input.")
        return self.client.get(name, **params)

    def research_calls(self, symbol, scan_day, trigger, mode):
        from swing_contracts import research_calls
        return research_calls(self.schwab, self.webull, symbol, scan_day, trigger, mode,
                              listings=self.client, now=self.clock)

    def _schwab_history(self, symbol, cutoff, *, session=None):
        if not self.schwab or not is_security(symbol) or symbol in INDEX_SYMBOLS:
            raise FeedError("HISTORY UNAVAILABLE", "Schwab equity history unavailable.")
        # Synchronous, ticker-scoped read on the existing background lane.
        # The dashboard's asynchronous cache may still hold a previous session.
        client = self.schwab.client
        # Only the raw Schwab reader needs to preserve evidence before normalization.
        options = {"verify_history": True} if isinstance(client, SchwabMarketData) else {}
        snap = (client.get("daily", symbol=symbol, **options) if session is None else
                client.get("history", symbol=symbol, session=session, **options))
        received = time_or_none(snap.received_at)
        if (snap.meta.get("source") != "Schwab" or snap.meta.get("symbol") != symbol
                or snap.meta.get("session") != session or not _clean(snap.meta, symbol)
                or not received or not cutoff <= received <= self.clock()
                or not isinstance(snap.data, dict) or not isinstance(snap.data.get("candles"), list)):
            raise FeedError("UNVERIFIED BARS", "Schwab could not verify this session.")
        return snap.data["candles"], received

    def weekly_bars(self, symbol, scan_day):
        rows, received = self._schwab_history(symbol, rth_bounds(scan_day)[1])
        closed = [r for r in rows if _clean(r, symbol) and r.get("closed") is True]
        return Snapshot(_weekly_closes(closed, scan_day), dict(symbol=symbol, source="Schwab"), received)

    def bars_15m(self, symbol, opening, close, now):
        session = opening.astimezone(ET).date()
        if (not is_security(symbol) or symbol in INDEX_SYMBOLS or (opening, close) != rth_bounds(session)
                or not opening + QUARTER <= now <= close):
            raise FeedError("INVALID SESSION", "No completed regular-session interval.")
        cutoff = opening + ((now - opening) // QUARTER) * QUARTER
        try:
            rows, received = self._schwab_history(symbol, cutoff, session=str(session))
            return _quarters(rows, symbol, opening, cutoff, "Schwab", received)
        except DataError:
            if not self.webull or self.webull.settings.endpoint != "api.webull.com":
                raise
        try:
            # Reserve Webull budget for the existing intraday path.
            reader = self.webull._client().data.market_data.get_batch_history_bar
            raw = self.webull._background_request(
                "Swing minute context", reader, symbols=[symbol], category=category_for(symbol),
                timespan="M1", count=str((now - opening) // MINUTE + 1),
                trading_sessions="RTH", real_time_required=True)
            if (not _symbol_in_payload(raw, symbol) or reported_delay(raw, symbol) != 0
                    or not _clean_webull(raw, symbol)):
                raise FeedError("UNVERIFIED BARS", "Webull ticker or real-time entitlement unavailable.")
            bars = normalize_candles(raw, symbol, now=now)["candles"]
            return _quarters(bars, symbol, opening, cutoff, "Webull", self.clock())
        except FeedError:
            raise
        except DataError as exc:
            raise FeedError("WEBULL UNAVAILABLE", "Unable to verify Webull history.") from exc
