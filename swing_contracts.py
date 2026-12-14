"""Bounded Swing and LEAPS research reads. Execution always needs a separate book."""
from datetime import date, datetime, timezone
import time

from contract_sources import broker_attribution_issue, reported_realtime
from data_utils import DataError
from instrument_universe import INDEX_SYMBOLS, OCC, is_security, root_matches
from market_session import active_session, rth_bounds
from option_quotes import MAX_QUOTE_AGE
from terminal_data import numeric, positive, time_or_none, valid_date
from tradytics_feed import Feed, FeedError
from v3_options import contract_spec

MAX_EXPIRIES = 3


def _clean(item, source):
    return (not broker_attribution_issue(item, source) and not item.get("stale")
            and not item.get("delayed") and item.get("realtime") is not False
            and (item.get("delay_minutes") is None or numeric(item["delay_minutes"]) == 0))


def _expiries(schwab, listings, symbol, scan_day, window, clock):
    # Only exact listed dates. Tradytics can supply dates, never a broker chain.
    routes = [(schwab.client, "option_expirations", "Schwab")] if schwab else []
    if listings:
        routes.append((listings, "expirations", "Tradytics"))
    for client, endpoint, source in routes:
        try:
            snapshot = client.get(endpoint, symbol=symbol)
        except DataError:
            continue
        received = time_or_none(getattr(snapshot, "received_at", None))
        if not received or not 0 <= (clock()-received).total_seconds() <= 600:
            continue
        meta = snapshot.meta
        if (not _clean(meta, source) or meta.get("symbol") not in (symbol, None)
                or source == "Schwab" and (meta.get("symbol") != symbol or meta.get("source") != source)):
            continue
        valid = set()
        for row in Feed(snapshot).rows:
            expiry = valid_date(row.get("expiry"))
            if (expiry and _clean(row, source) and row.get("symbol") in (None, symbol)
                    and window[0] <= (expiry-scan_day).days <= window[1] and rth_bounds(expiry)):
                valid.add(expiry.isoformat())
        if valid:
            return sorted(valid)[:MAX_EXPIRIES]
    raise FeedError("NO LISTED EXPIRY", "No verified listing for this horizon.")


def _webull_feed(webull, symbol, expiry, trigger, now):
    # Use the existing paced queue. Recheck only the local cache while it fills.
    feed = webull.options(symbol, expiry, trigger, now, workspace_side="call")
    deadline = time.monotonic() + 2
    while feed.loading and time.monotonic() < deadline:
        time.sleep(.05)
        feed = webull.options(symbol, expiry, trigger, now, workspace_side="call", paused=True)
    return feed


def _chain_rows(feed, source, symbol, expiry, bounds, now):
    if not feed or not feed.snapshot or feed.error:
        return []
    meta = feed.snapshot.meta
    received = time_or_none(feed.snapshot.received_at)
    if (not received or not 0 <= (now-received).total_seconds() <= MAX_QUOTE_AGE
            or not _clean(meta, source) or meta.get("source") != source
            or meta.get("symbol") != symbol or meta.get("expiry") != expiry):
        return []
    opened, closed = bounds
    # A closing scan runs 15+ minutes after the bell. Judge closing research
    # against that session's close, never against a more recent receipt stamp.
    cutoff = min(now, closed)
    checked = {}
    for row in feed.rows:
        code = str(row.get("contract") or "").replace(" ", "")
        root = OCC.fullmatch(code)
        at = time_or_none(row.get("updated_at"))
        bid, ask = positive(row.get("bid")), positive(row.get("ask"))
        if (not _clean(row, source) or not reported_realtime(row, feed)
                or not root or not root_matches(root[1], symbol, row) or row.get("symbol") != symbol
                or row.get("expiry") != expiry or row.get("type") != "call"
                or row.get("standard") is not True or row.get("adjusted") or numeric(row.get("multiplier")) != 100
                or not at or not opened <= at <= received or not 0 <= (cutoff-at).total_seconds() < MAX_QUOTE_AGE
                or not bid or not ask or bid > ask):
            continue
        try:
            spec = contract_spec(row, symbol)
            if row.get("expiry_utc") and time_or_none(row["expiry_utc"]) != spec.expires:
                continue
        except (ValueError, TypeError, AttributeError, DataError):
            continue
        if code in checked:
            return []  # Ambiguous duplicate. Let the other broker supply the book.
        checked[code] = dict(row, contract=code, source=source, received_at=received.isoformat(),
                             updated_at=at.isoformat(), bid=bid, ask=ask)
    return list(checked.values())


def research_calls(schwab, webull, symbol, scan_day, trigger, mode, *, now=None, listings=None):
    """Read a sample of listed calls for the existing, unchanged option_ideas ranking."""
    from swing_leaps import OPTION_WINDOW, option_ideas

    def clock():
        value = now() if callable(now) else now
        return datetime.now(timezone.utc) if value is None else time_or_none(value)

    instant = clock()
    bounds = rth_bounds(scan_day) if type(scan_day) is date else None
    if (not instant or not bounds or active_session(instant) != scan_day
            or not is_security(symbol) or symbol in INDEX_SYMBOLS or not positive(trigger)
            or mode not in OPTION_WINDOW or not (schwab or webull)):
        raise FeedError("UNSUPPORTED", "No verified equity contract route for this session.")
    dates = _expiries(schwab, listings, symbol, scan_day, OPTION_WINDOW[mode], clock)
    covered = False
    # Stop on the first usable venue per expiry. Do not blend two brokers'
    # sides or derive a quote from a last trade, midpoint or model.
    result = []
    for expiry in dates:
        for source, store in (("Schwab", schwab), ("Webull", webull)):
            if not store:
                continue
            try:
                if source == "Schwab":
                    feed = Feed(store.client.get("option_chain", symbol=symbol, expiry=expiry, right="call"))
                else:
                    feed = _webull_feed(store, symbol, expiry, trigger, clock())
                rows = _chain_rows(feed, source, symbol, expiry, bounds, clock())
            except DataError:
                continue
            covered |= bool(rows)
            if option_ideas(rows, symbol, scan_day, trigger, mode):
                result.extend(rows)
                break
    if not covered:
        raise FeedError("CHAIN UNAVAILABLE", "No verified call quotes for this horizon.")
    return result
