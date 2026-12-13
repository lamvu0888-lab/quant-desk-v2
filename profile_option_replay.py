"""Passive profile study. Only recorded quotes enter the hypothetical markout.

No orders, fills, broker requests or journal writes. The same book checks apply
on capture and replay. An absent observation cannot establish a missed trade.
"""
from collections import Counter
from datetime import timedelta

from cash_pair import CASH_SOURCES
from contract_recommendation import MAX_RELATIVE_SPREAD, MAX_SYNC_GAP, _near_money_strike
from contract_sources import broker_attribution_issue, broker_route_gate
from instrument_universe import OCC
from market_session import rth_bounds
from option_quotes import EXECUTION_QUOTE_SECONDS, spread_fraction
from target_room_ai import FLOOR
from terminal_data import numeric, positive, time_or_none
from tradytics_feed import Feed, Snapshot
from v3_provenance import display_only

MINUTE = timedelta(minutes=1)
SYMBOLS = ("SPX", "SPY", "QQQ")
BROKERS = ("Webull", "Schwab")
SLIPPAGE = .01  # additional stress per share per side, beyond crossing the spread
HOLD = 15


def _peek(store, key, webull=False):
    # Both public getters allocate and reorder cache entries even when paused.
    # Only read the immutable Feed reference while holding the store's lock.
    lock = getattr(store, "_lock", None)
    if lock is None:
        return None
    with lock:
        if getattr(store, "_closed", False):
            return None
        entries = getattr(store, "_entries", {})
        if webull:
            entries = entries.get("options", {})
        return getattr(entries.get(key), "feed", None)


def _book(feed, row, source, symbol, expiry, right, opened, now, max_age):
    if not feed or not feed.snapshot or feed.error or source not in BROKERS:
        return None
    meta = feed.snapshot.meta
    received, quote = time_or_none(feed.snapshot.received_at), time_or_none(row.get("updated_at"))
    if (not received or not quote or not opened <= quote <= received <= now
            or meta.get("source") != source or meta.get("expiry") != expiry
            or any(fields.get("symbol") != symbol or fields.get("delayed") or fields.get("stale")
                   or fields.get("realtime") is False or broker_attribution_issue(fields, source)
                   for fields in (meta, row))):
        return None
    code = str(row.get("contract", "")).replace(" ", "").upper()
    match = OCC.fullmatch(code)
    sizes = [positive(row.get(k)) for k in ("bid_size", "ask_size")]
    if (not match or match[1] not in (("SPXW", "SPX") if symbol == "SPX" else (symbol,))
            or any(obj.get("root") not in (None, match[1]) for obj in (row, meta))
            or row.get("verified_root") not in (None, match[1])
            or row.get("deliverable_symbol") not in (None, symbol)
            or not isinstance(row.get("exercise_style") or "", str)
            or row.get("standard") is not True or row.get("adjusted") or numeric(row.get("multiplier")) != 100
            or not all(size and size.is_integer() for size in sizes)
            or broker_route_gate(feed, row, symbol, expiry, right, now, max_age, False)
            or spread_fraction(row) > MAX_RELATIVE_SPREAD):
        return None
    return dict(symbol=symbol, contract=code, source=source, type=right, expiry=expiry, max_age=max_age,
                strike=float(row["strike"]), standard=True, multiplier=100, delay_minutes=0,
                updated_at=quote.isoformat(), received_at=received.isoformat(),
                bid=float(row["bid"]), ask=float(row["ask"]), bid_size=int(sizes[0]), ask_size=int(sizes[1]))


def cached_books(ctx, spot):
    """At most six nearby strikes per side and broker, including potential exit books."""
    symbol, spot = ctx.ticker, positive(spot)
    if (symbol not in SYMBOLS or not spot or getattr(ctx, "preview", False)
            or getattr(ctx, "paused", False) or not ctx.expiry):
        return []
    bounds = rth_bounds(ctx.session)
    if not bounds or not bounds[0] <= ctx.now < bounds[1]:
        return []
    expiry = ctx.expiry
    max_age = min(EXECUTION_QUOTE_SECONDS, positive(getattr(ctx, "option_max_age", EXECUTION_QUOTE_SECONDS)) or 0)
    radius = 15 if symbol == "SPX" else 3
    webull = _peek(getattr(ctx, "webull_store", None), (symbol, expiry), webull=True)
    result = []
    for right in ("call", "put"):
        params = dict(symbol=symbol, expiry=expiry, right=right)
        key = ("option_chain", tuple(sorted(params.items())))
        schwab = _peek(getattr(ctx, "schwab_store", None), key)
        for source, feed in zip(BROKERS, (webull, schwab)):
            if not feed or not feed.snapshot or feed.error:
                continue
            raw = feed.rows
            counts = Counter(str(r.get("contract")).replace(" ", "").upper() for r in raw)
            rows = [r for r in raw if r.get("type") == right and positive(r.get("strike"))
                    and abs(float(r["strike"]) - spot) <= radius]
            nearest = sorted(rows, key=lambda r: abs(float(r["strike"]) - spot))[:6]
            for row in nearest:
                book = _book(feed, row, source, symbol, expiry, right, bounds[0], ctx.now, max_age)
                if book and counts[book["contract"]] == 1:
                    result.append(book)
    return result


def _select(obs, symbol, side, opened, now, after=None, selected=None):
    """Lock venue and series at the decision. Never choose based on a later price."""
    right = "call" if side == 1 else "put"
    spot = positive(obs.get("spot"))
    books = []
    for row in obs.get("books") or ():
        if not isinstance(row, dict) or row.get("type") != right:
            continue
        source = row.get("source")
        if selected and (row.get("contract"), source) != (selected["contract"], selected["source"]):
            continue
        received = time_or_none(row.get("received_at"))
        if not received or received > time_or_none(obs["at"]):
            continue
        feed = Feed(Snapshot([row], dict(symbol=symbol, source=source, expiry=row.get("expiry")), received))
        max_age = min(EXECUTION_QUOTE_SECONDS, positive(row.get("max_age", EXECUTION_QUOTE_SECONDS)) or 0)
        book = _book(feed, row, source, symbol, row.get("expiry"), right, opened, now, max_age)
        if not book:
            continue
        at = time_or_none(book["updated_at"])
        if after and at <= after:
            continue
        if selected is None and not _near_money_strike(symbol, spot, book["strike"], side):
            continue
        if abs((at - time_or_none(obs["cash_at"])).total_seconds()) > MAX_SYNC_GAP:
            continue
        books.append(book)
    counts = Counter((b["contract"], b["source"]) for b in books)
    choices = [b for b in books if counts[b["contract"], b["source"]] == 1]
    return min(choices, key=lambda b: (b["expiry"], abs(b["strike"] - spot), -side * b["strike"],
                                       spread_fraction(b), b["contract"], BROKERS.index(b["source"])), default=None)


def _sample(obs, symbol, source, opened, closed):
    if (not isinstance(obs, dict) or display_only(obs) or obs.get("simulated")
            or not isinstance(source, str) or source not in CASH_SOURCES or obs.get("source") != source
            or obs.get("symbol", symbol) != symbol):
        return None
    at, end, cash, received = (time_or_none(obs.get(k)) for k in ("at", "through", "cash_at", "cash_received_at"))
    now = time_or_none(obs.get("decided_at") or obs.get("at"))
    bar, spot = obs.get("bar"), positive(obs.get("spot"))
    if (not all((at, now, end, cash, received, spot)) or end.second or end.microsecond
            or not opened + MINUTE <= end <= cash <= received <= at <= now < min(end + MINUTE, closed)
            or (now - cash).total_seconds() > 45 or not isinstance(bar, dict)):
        return None
    if "bar_received_at" in obs:
        receipt = time_or_none(obs["bar_received_at"])
        if not receipt or not end <= receipt <= at:
            return None
    prices = tuple(positive(bar.get(k)) for k in ("open", "high", "low", "close"))
    first, high, low, last = prices
    if not all(prices) or not low <= min(first, last) <= max(first, last) <= high:
        return None
    return now, end, cash, spot, prices


def _touch(prices, side, stop, target):
    _, high, low, _ = prices
    hit_stop = (low <= stop if side == 1 else high >= stop)
    hit_target = (high >= target if side == 1 else low <= target)
    return "Both" if hit_stop and hit_target else "Stop" if hit_stop else "TP1" if hit_target else None


def replay(symbol, session, observations, signal_index, signal):
    """A one-lot ask-to-bid comparison with independent post-decision evidence.

    Observe TP1 or the fixed stop on completed cash bars only. Never impute
    intrabar ordering. A timed exit is knowable at the outset. For a bar exit
    the first eligible book must follow the scan that actually saw that bar.
    """
    from paper_engine import ENTRY_WINDOW, FEE, ceil_minute

    result = dict(contract=None, venue=None, entry_at=None, exit_at=None, entry_ask=None,
                  exit_bid=None, net_pnl=None, hypothetical=True)

    def finish(reason, state="unverified"):
        return dict(result, state=state, reason=reason)

    if (symbol not in SYMBOLS or not isinstance(signal_index, int)
            or not 0 <= signal_index < len(observations) or not isinstance(signal, dict)
            or display_only(signal) or not isinstance(observations[signal_index], dict)):
        return finish("Missing decision evidence")
    side = signal.get("side")
    entry, stop, target = (positive(signal.get(k)) for k in ("entry", "stop", "tp1"))
    if (isinstance(side, bool) or side not in (-1, 1) or not all((entry, stop, target))
            or min(side * (entry - stop), side * (target - entry)) <= 0):
        return finish("Invalid cash setup", "rejected")
    bounds = rth_bounds(session)
    if not bounds:
        return finish("No regular session")
    opened, closed = bounds
    source = observations[signal_index].get("source")
    previous = decision = selected = entered = exit_trigger = None
    waiting = "Missing decision book"
    for i in range(signal_index, len(observations)):
        obs = observations[i]
        current = _sample(obs, symbol, source, opened, closed)
        if not current:
            return finish("Cash price, source, candle or receipt time unverified")
        now, end, cash, spot, prices = current
        if previous:
            last_scan, last_end, last_cash, last_spot, last_prices = previous
            if (now <= last_scan or cash < last_cash or (cash == last_cash and spot != last_spot)
                    or end - last_end not in (timedelta(0), MINUTE) or end == last_end and prices != last_prices):
                return finish("Cash history gap, clock reversal or candle revision")
        new_bar = previous and end != previous[1]
        previous = current

        if decision is None:
            if abs(prices[3] - entry) >= 1e-7:
                return finish("Signal does not match its completed candle")
            decision = now
            deadline = min(ceil_minute(now) + HOLD * MINUTE, closed - timedelta(seconds=30))
            entry_end = min(now + timedelta(seconds=ENTRY_WINDOW), deadline)
            result.update(decision_at=now.isoformat(), deadline=deadline.isoformat())
        if entered is None:
            if now >= entry_end:
                return finish("Entry window elapsed. " + waiting)
            if new_bar and _touch(prices, side, stop, target):
                return finish("Stop or TP1 already touched before entry", "rejected")
            if selected and cash <= decision:
                continue
            if side * (spot - entry) < 0 or side * (target - spot) <= 0:
                return finish("Cash price no longer inside the setup", "rejected")
            if side * (target - spot) + 1e-8 < FLOOR * side * (spot - stop):
                return finish(f"Cash target room below {FLOOR:g}R", "rejected")
            if selected is None:
                selected = _select(obs, symbol, side, opened, now)
                if not selected:
                    return finish("No verified two-sided ATM or adjacent OTM decision book with size")
                result.update(contract=selected["contract"], venue=selected["source"], decision_book=selected)
                waiting = "No new same-venue book and cash quote after decision"
                continue
            book = _select(obs, symbol, side, opened, now, decision, selected)
            if not book:
                continue
            if book["ask"] > selected["ask"]:
                waiting = "Observed ask above the decision limit"
                continue
            entered = now
            result.update(entry_at=now.isoformat(), entry_ask=book["ask"], entry_book=book)
            waiting = "No verified stop, TP1 or time exit yet"
            continue

        if exit_trigger is None:
            hit = _touch(prices, side, stop, target) if new_bar and end <= deadline else None
            if hit and (hit == "Both" or end - MINUTE < entered):
                return finish("Ambiguous stop or TP1 sequence within a candle")
            if hit and now < deadline:
                exit_trigger, reason = now, hit
            elif now >= deadline:
                exit_trigger, reason = deadline, "Session" if deadline == closed - timedelta(seconds=30) else "Time"
            else:
                continue
            waiting = "No new same-venue exit bid with size"
            result.update(exit_trigger_at=exit_trigger.isoformat(), exit_reason=reason)
        if (now - exit_trigger).total_seconds() > ENTRY_WINDOW:
            return finish("Exit book window elapsed")
        book = _select(obs, symbol, side, opened, now, exit_trigger, selected)
        if book:
            gross = (book["bid"] - result["entry_ask"]) * book["multiplier"]
            slippage = 2 * SLIPPAGE * book["multiplier"]
            result.update(exit_at=now.isoformat(), exit_bid=book["bid"], exit_book=book,
                          fees=2 * FEE, slippage=slippage, net_pnl=round(gross - 2 * FEE - slippage, 2))
            return finish(result["exit_reason"], "priced")
    return finish(waiting)
