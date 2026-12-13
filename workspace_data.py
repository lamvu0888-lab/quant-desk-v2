"""Display-only projection of one Market Overview read, with exchange clocks.

Never fetch a chain, refresh the tape, or infer positions from a print. Each
panel is independently usable. Only allowlisted fields reach the browser.
"""

from cash_pair import cash_quote_feed, feed_issue
from dealer_integrity import validate_exposure
from desk_analytics import FIVE_MINUTES, MINUTE
from instrument_universe import INDEX_SYMBOLS, OCC, root_matches
from market_session import ET, rth_bounds, session_state
from terminal_data import (closed_flow_rows, numeric, positive, source_stamp,
                           time_or_none, valid_date)
from v3_provenance import display_only, display_plan


def _clock(at, *, minute=False):
    return at.astimezone(ET).strftime("%H:%M" if minute else "%H:%M:%S") if at else None


def _clean(row, ctx):
    return (isinstance(row, dict) and row.get("symbol") in (None, ctx.ticker)
            and row.get("ticker") in (None, ctx.ticker)
            and (ctx.preview or not display_only(row))
            and not row.get("delayed") and not row.get("stale") and row.get("realtime") is not False
            and (row.get("delay_minutes") is None or numeric(row["delay_minutes"]) == 0))


def _receipt(ctx, feed, *, cash=False):
    if not feed or feed.error or not feed.snapshot or ctx.paused:
        return None
    at = time_or_none(feed.snapshot.received_at)
    if (not at or at > ctx.now or not _clean(feed.snapshot.meta, ctx) or not _clean(feed.obj, ctx)
            or cash and feed_issue(feed, ctx.ticker, ctx.now, ctx.price_provider)):
        return None
    return at


def _health(ctx, available, at, detail, *, late=False):
    if ctx.paused:
        state, detail = "Paused", "Feed requests paused"
    elif late:
        state = "Delayed"
    elif not available:
        state = "Unavailable"
    elif ctx.preview:
        state = "Preview"
    elif ctx.now >= rth_bounds(ctx.session)[1]:
        state = "Historical"
    else:
        state = "Live"
    return dict(state=state, time=_clock(at), detail=detail)


def _candles(ctx, read, opened, closed):
    receipt = _receipt(ctx, read.get("bars"), cash=True)
    if not receipt or not read.get("bars_usable"):
        return [], None
    bars, duplicates = {}, set()
    for row in read["candles"]:
        start = time_or_none(row.get("time_utc"))
        if (not start or start < opened or start + MINUTE > min(receipt, closed) or start.second
                or start.microsecond or row.get("closed") is False or row.get("forming") or not _clean(row, ctx)):
            continue
        o, h, l, c = (positive(row.get(k)) for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c) or not l <= min(o, c) <= max(o, c) <= h:
            continue
        if start in bars:
            duplicates.add(start)
        shares = ctx.ticker not in INDEX_SYMBOLS
        volume = numeric(row.get("volume")) if shares else None
        bars[start] = dict(time=_clock(start, minute=True), open=o, high=h, low=l, close=c,
                           volume=volume if volume is not None and volume >= 0 else None,
                           vwap=positive(row.get("vwap")) if shares else None)
    times = sorted(bars.keys() - duplicates)
    return [bars[at] for at in times], times[-1] + MINUTE if times else None


def _quote(ctx, candles, last_close, opened, closed):
    quote = ctx.quote()
    receipt = _receipt(ctx, cash_quote_feed(ctx), cash=True)
    at = time_or_none(quote.get("price_at") or quote.get("time"))
    valid = (receipt and at and opened <= at <= receipt and at.astimezone(ET).date() == ctx.session
             and _clean(quote, ctx) and positive(quote.get("price")))
    previous = positive(quote.get("previous_close")) if valid else None
    spot = positive(quote.get("price")) if valid and at <= closed else None
    basis = "Quote"
    if ctx.now >= closed and candles and (not spot or at < last_close):
        # Overnight the latest broker quote can be an extended-hours trade.
        spot, at, basis = candles[-1]["close"], last_close, "Last bar close"
    elif spot and ctx.now < closed and not ctx.chart_quote:
        spot = None
    if not spot:
        at = None
    change = numeric(quote.get("change_pct")) if spot and basis == "Quote" else None
    if change is None and previous and spot:
        change = numeric(100 * (spot / previous - 1))
    info = dict(spot=spot, priceBasis=basis if spot else None, previousClose=previous if spot else None,
                changePct=change, name=str(quote.get("name") or ctx.ticker)[:100] if valid else ctx.ticker,
                quoteTime=_clock(at), quoteDate=str(ctx.session) if at else None,
                quoteAge=int((ctx.now - at).total_seconds()) if at else None)
    health = _health(ctx, spot, at, basis if spot else "No verified regular-session quote",
                     late=bool(valid and not spot and ctx.now < closed))
    return info, health


def _flow(ctx, feed):
    receipt = _receipt(ctx, feed)
    if (not receipt or ctx.expiry_waiting or feed.snapshot.meta.get("interval") not in (None, "5m")):
        return [], None
    scoped = [r for r in feed.rows if _clean(r, ctx) and r.get("interval") in (None, "5m")
              and r.get("expiry") in (None, ctx.expiry)]
    rows = closed_flow_rows(scoped, ctx.session, receipt, "5m")
    points, close = [], None
    for row in rows:
        close = time_or_none(row["time"]) + FIVE_MINUTES
        points.append(dict(time=_clock(close, minute=True), net=numeric(row["net_premium_usd"]),
                           call=numeric(row.get("call_premium_usd")), put=numeric(row.get("put_premium_usd"))))
    return points, close


def _dealer(ctx, feed):
    if not _receipt(ctx, feed) or ctx.expiry_waiting:
        return {}, []
    gamma, _ = validate_exposure(ctx, "gamma", ctx.expiry, feed, display=True)
    rows = []
    for r in gamma.get("rows", []):
        if not _clean(r, ctx):
            return {}, []
        strike, net = positive(r.get("strike")), numeric(r.get("net"))
        if strike and net is not None:
            rows.append(dict(strike=strike, net=net, call=numeric(r.get("call")), put=numeric(r.get("put"))))
    return gamma, sorted(rows, key=lambda r: r["strike"])


def _tape(ctx, prints, feed, opened, closed, floor, order_type):
    receipt = _receipt(ctx, feed)
    if not receipt or ctx.expiry_waiting:
        return [], None, None
    selected = {"Calls": "call", "Puts": "put"}.get(order_type)
    rows = []
    for row in prints:
        at = time_or_none(row.get("stamp") or row.get("time"))
        expiry = valid_date(row.get("expiry"))
        right, strike = row.get("type"), positive(row.get("strike"))
        premium = positive(row.get("premium_usd"))
        if (not at or not opened <= at <= min(receipt, closed) or row.get("symbol") != ctx.ticker
                or not _clean(row, ctx) or not expiry or expiry < ctx.session or not strike
                or ctx.expiry and str(expiry) != ctx.expiry or not premium or premium < (floor or 0)
                or right not in ("call", "put") or selected and selected != right):
            continue
        code = OCC.fullmatch(str(row.get("contract") or "").replace(" ", ""))
        if code and (not root_matches(code[1], ctx.ticker, row) or code[2] != expiry.strftime("%y%m%d")
                     or code[3] != right[0].upper() or int(code[4]) / 1000 != strike):
            continue
        checked = row.get("side_checked") is True
        side = {"Bought": "Buy", "Sold": "Sell"}.get(row.get("side_label")) if checked else None
        kind = row.get("condition") if row.get("condition") in ("spread", "complex") else row.get("kind")
        rows.append((at, dict(time=_clock(at), strike=strike, type=right.title(), side=side or "Unknown",
                              checked=checked, premium=premium, expiry=str(expiry), price=positive(row.get("price")),
                              size=positive(row.get("size")), spot=positive(row.get("spot")),
                              classification=str(kind or "Other").title()[:24])))
    rows.sort(key=lambda pair: pair[0])
    return [r for _, r in rows[-250:]], rows[-1][0] if rows else None, receipt


def _decision(ctx, read, decision):
    if not ctx.preview and display_plan(decision):
        decision = {}
    watch = decision.get("movement_v3") or {}
    reasons = (decision.get("blocks") or decision.get("data_reasons")
               or decision.get("missing") or decision.get("evidence"))
    reason = reasons[0] if reasons else watch.get("reason") or "Waiting for a qualified setup."
    return dict(status=decision.get("status") or "WAIT", setup=decision.get("setup") or "No active setup",
                score=numeric(decision.get("score")), reason=str(reason),
                movement=str(watch.get("state") or "Unavailable").replace("_", " ").title(),
                regime=(read.get("regime") or {}).get("label") or "Unavailable")


def workspace_payload(ctx, read, decision, prints, prints_feed, *, premium=None, order_type=None):
    """Project existing snapshots only. Candle labels mark starts, flow labels mark closes."""
    opened, closed = rth_bounds(ctx.session)
    candles, last_close = _candles(ctx, read, opened, closed)
    quote, quote_health = _quote(ctx, candles, last_close, opened, closed)
    flow, flow_close = _flow(ctx, read.get("flow"))
    gamma, strikes = _dealer(ctx, read.get("gamma_feed"))
    walls = gamma.get("levels") if isinstance(gamma.get("levels"), dict) else {}
    floor = positive(premium)
    tape, print_at, tape_received = _tape(ctx, prints, prints_feed, opened, closed, floor, order_type)
    vol = read.get("vol")
    surface = (vol.obj if _receipt(ctx, vol) and source_stamp("volatility", vol) == ctx.session else {})
    iv_rank, iv_30 = numeric(surface.get("iv_rank")), positive(surface.get("atm_iv_30d"))
    if iv_rank is not None and not 0 <= iv_rank <= 1:
        iv_rank = None
    levels = []
    for level in read.get("levels", []):
        at = time_or_none(level.as_of)
        if candles and positive(level.price) and (not level.as_of or at and at <= last_close):
            levels.append(dict(name=level.label, price=positive(level.price)))
    now = min(ctx.now, closed)
    missing = max(0, (now - opened) // MINUTE - len(candles))
    bars_info = f"{len(candles)} completed minutes" + (f" · {missing} missing" if missing else "")
    # An old print can be the newest trade above the premium filter on a healthy
    # tape. Age the source receipt independently of the execution timestamp.
    tape_info = (f"{len(tape)} matching prints · received {_clock(tape_received)} ET"
                 if tape_received else "No verified tape")
    flow_info = read.get("flow_state")
    if not flow and flow_info in (None, "Aligned"):
        flow_info = "No verified 5m intervals"
    health = dict(
        quote=quote_health,
        bars=_health(ctx, candles, last_close, bars_info if candles else "No verified candles",
                     late=bool(last_close and now - last_close > 2 * MINUTE)),
        flow=_health(ctx, flow, flow_close, flow_info or "Completed 5m intervals",
                     late=bool(flow_close and now - flow_close >= FIVE_MINUTES)),
        gamma=_health(ctx, gamma, time_or_none(gamma.get("time")),
                      "Modeled gamma" if gamma else read.get("gamma_issue") or "No verified model"),
        prints=_health(ctx, tape, print_at, tape_info,
                       late=bool(tape_received and now - tape_received > 2 * MINUTE)),
        vol=_health(ctx, iv_rank is not None or iv_30 is not None, None,
                    "Session surface" if surface else "No verified surface"))
    return dict(ticker=ctx.ticker, provider="Preview" if ctx.preview else ctx.price_provider,
                mode="Preview" if ctx.preview else "Paused" if ctx.paused else "Live",
                status=session_state(ctx.now)["status"], session=str(ctx.session), scope=ctx.scope,
                time=_clock(ctx.now), opened=_clock(opened, minute=True), closed=_clock(closed, minute=True),
                ivRank=iv_rank, iv30=iv_30, gex=numeric(gamma.get("total")),
                flip=positive(walls.get("flip")), callWall=positive(walls.get("call_wall")),
                putWall=positive(walls.get("put_wall")), maxPain=positive(walls.get("max_pain")),
                levels=levels, candles=candles, gamma=strikes, flow=flow, prints=tape,
                premium=floor, orderType=order_type, decision=_decision(ctx, read, decision), health=health, **quote)
