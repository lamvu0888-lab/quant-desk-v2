"""Display-only projection of one Market Overview read, with exchange clocks.

Never fetch a chain, refresh the tape, or infer positions from a print. Each
panel is independently usable. Only allowlisted fields reach the browser.
"""

import json
import re
from dataclasses import replace

from cash_pair import cash_quote_feed, feed_issue
from dealer_integrity import validate_exposure
from desk_analytics import FIVE_MINUTES, MINUTE, mark_orders, share_cvd
from instrument_universe import INDEX_SYMBOLS, OCC, root_matches
from market_session import ET, rth_bounds, session_state
from terminal_charts import exposure_figure, price_figure
from terminal_data import (chart_buckets, closed_flow_rows, display_exposure_unit, expiration_date,
                           interval_length, numeric, positive, source_stamp, time_or_none, valid_date)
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
        bars[start] = dict(time_utc=start, open=o, high=h, low=l, close=c,
                           volume=volume if volume is not None and volume >= 0 else None,
                           vwap=positive(row.get("vwap")) if shares else None)
    times = sorted(bars.keys() - duplicates)
    return [bars[at] for at in times], times[-1] + MINUTE if times else None


def price_minutes(ctx, read):
    """Keep historical backscroll and use the same verified session as the tape."""
    opened, closed = rth_bounds(ctx.session)
    current, _ = _candles(ctx, read, opened, closed)
    if not read.get("bars_usable") or not _receipt(ctx, read.get("bars"), cash=True):
        return []
    prior = [row for row in read["candles"] if (stamp := time_or_none(row.get("time_utc")))
             and stamp < opened and _clean(row, ctx) and not row.get("forming") and row.get("closed") is not False]
    return prior + current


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


def _dealer(ctx, feed, expiry):
    if not _receipt(ctx, feed):
        return {}, []
    gamma, _ = validate_exposure(ctx, "gamma", expiry, feed, display=True)
    rows = []
    for r in gamma.get("rows", []):
        if not _clean(r, ctx):
            return {}, []
        strike, net = positive(r.get("strike")), numeric(r.get("net"))
        if strike and net is not None:
            rows.append(dict(strike=strike, net=net, call=numeric(r.get("call")), put=numeric(r.get("put"))))
    return gamma, sorted(rows, key=lambda r: r["strike"])


def _nearest_gamma(ctx, selected):
    """Keep the independent nearest-expiry read separate from the selected scope."""
    empty = dict(dte=None, expiry=None, flip=None, rows=[], time=None)
    if not selected:
        return empty
    dte, expiry, feed = selected
    if not isinstance(dte, int) or dte < 0 or expiry != expiration_date(ctx.session, dte):
        return empty
    gamma, strikes = _dealer(ctx, feed, expiry)
    if not strikes:
        return empty
    walls = gamma.get("levels")
    return dict(dte=dte, expiry=expiry, time=_clock(time_or_none(gamma.get("time"))),
                flip=positive(walls.get("flip")) if isinstance(walls, dict) else None,
                rows=[dict(strike=row["strike"], net=row["net"]) for row in strikes])


def _delta(ctx, symbol, source, unit, rows, note, cutoff=None):
    opened, closed = rth_bounds(ctx.session)
    limit = min(cutoff or ctx.now, ctx.now, closed)
    values, duplicates = {}, set()
    for row in rows:
        at = time_or_none(row.get("time"))
        value = numeric(row.get("cvd"))
        if (not at or not opened < at <= limit or at.second or at.microsecond or value is None
                or row.get("forming") or row.get("closed") is False):
            continue
        if at in values:
            duplicates.add(at)
        values[at] = value
    points = [dict(time=_clock(at, minute=True), value=values[at]) for at in sorted(values.keys() - duplicates)]
    if ctx.paused:
        points, note = [], "Feed requests paused"
    return dict(symbol=symbol, source=source, unit=unit, points=points, note=note)


def _share_delta(ctx, candles):
    if ctx.ticker in INDEX_SYMBOLS:
        return _delta(ctx, ctx.ticker, "", "", [], "No native share volume")
    points = share_cvd(candles, ctx.session)
    note = "Estimated from candle direction" if points else "No verified share volume"
    return _delta(ctx, ctx.ticker, "Preview" if ctx.preview else ctx.price_provider, "shares", points, note)


def spy_delta(ctx, candles, feed, source):
    """The separate comparison pane can use another broker and its own clock."""
    proxy = replace(ctx, ticker="SPY", price_provider=source)
    minutes, _ = _candles(proxy, dict(candles=candles, bars=feed, bars_usable=True), *rth_bounds(ctx.session))
    return _share_delta(proxy, minutes)


def futures_delta(ctx, root, *, leg=None, feed=None, source):
    """Use the existing Schwab sample or an aligned Webull footprint only."""
    schwab = source == "Schwab"
    unit = "sampled contracts" if schwab else "contracts"
    note = "ES sample unavailable" if schwab else f"{root} footprint unavailable"
    rows, cutoff = [], None
    if schwab and leg and root == "ES" and re.fullmatch(r"/ES[HMUZ]\d{2}", str(leg.get("contract"))):
        # fetch_context has already checked the sample coverage and freshness.
        rows = leg["history"]
        note = f"{leg['contract']} · estimated from sampled trades"
    elif source == "Webull" and feed and feed.snapshot and root in ("ES", "MES"):
        contract = feed.obj.get("contract")
        fp_time = time_or_none(feed.obj.get("footprint_received_at"))
        meta = feed.snapshot.meta
        if (re.fullmatch(root + r"[HMUZ]\d{1,2}", str(contract)) and meta.get("symbol") == contract
                and numeric(meta.get("delay_minutes")) == 0 and fp_time and fp_time <= ctx.now):
            proxy = replace(ctx, ticker=contract)
            receipt = _receipt(proxy, feed)
            if receipt:
                cutoff = min(fp_time, receipt)
                rows = [row for row in feed.obj.get("points", []) if _clean(row, proxy)]
                if any(numeric(row.get("cvd")) is not None for row in rows):
                    note = f"{contract} · footprint"
    return _delta(ctx, root, source, unit, rows, note, cutoff)


def _tape(ctx, prints, feed, opened, closed, floor, order_type, candles):
    receipt = _receipt(ctx, feed)
    if not receipt or ctx.expiry_waiting:
        return [], None, None, []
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
        bid, ask = positive(row.get("bid")), positive(row.get("ask"))
        if bid and ask and bid > ask:
            bid = ask = None
        rows.append((at, dict(time=_clock(at), strike=strike, type=right.title(), side=side or "Unknown",
                              checked=checked, premium=premium, expiry=str(expiry), price=positive(row.get("price")),
                              size=positive(row.get("size")), spot=positive(row.get("spot")), bid=bid, ask=ask,
                              bubblePrice=None, bubbleBasis=None, printX=None,
                              classification=str(kind or "Other").title()[:24]), row))
    rows.sort(key=lambda pair: pair[0])
    rows = rows[-250:]
    from smart_flow import annotate
    annotate(ctx.ticker,rows,floor)
    # Match by row index so simultaneous prints retain their own contracts and
    # prices. Only the chart may use a labeled, immediately preceding close.
    # The original spot and time-only tape pins must stay unchanged.
    orders = [dict(print_index=i, stamp=at, spot=row["spot"], premium_usd=row["premium"],
                   type=row["type"].lower(), strike=row["strike"], expiry=row["expiry"],
                   size=row["size"], bid=row["bid"], ask=row["ask"], contract=source.get("contract"),
                   kind=source.get("kind"), condition=source.get("condition"), side_checked=source.get("side_checked"),
                   side_label=source.get("side_label") if row["checked"] and source.get("side_label")
                   in ("Bought", "Sold", "Mid") else "Unknown")
              for i, (at, row, source) in enumerate(rows)]
    marks = mark_orders(orders, candles, len(orders))
    for mark in marks:
        row = rows[mark["print_index"]][1]
        row.update(bubblePrice=mark["spot"], bubbleBasis=mark["spot_basis"])
    return [row for _, row, _ in rows], rows[-1][0] if rows else None, receipt, marks


def _price_chart(ctx, candles, interval, options, tape, marks, labels):
    if options is None:
        if interval == "1D":
            return None  # Never synthesize daily history from intraday snapshots.
        minutes = interval_length(interval) // MINUTE
        options = dict(bars=chart_buckets(candles, minutes), quote=ctx.chart_quote)
    if not options["bars"]:
        return None
    fig = price_figure(ticker=ctx.ticker, timeframe=interval, orders=marks if interval != "1D" else (),
                       order_labels=labels, **options)
    chart = json.loads(fig.to_json())
    # Reuse the figure's exact sub-candle coordinate, including market gaps.
    # Unmatched and daily rows keep their table entries without a chart pin.
    for trace in chart["data"]:
        if trace.get("meta") == "large-orders":
            for x, details in zip(trace["x"], trace["customdata"]):
                tape[details[11]]["printX"] = x
    return chart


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


def workspace_payload(ctx, read, decision, prints, prints_feed, *, premium=None, order_type=None,
                      nearest=None, delta=None, orders_enabled=True, interval="5m",
                      price_options=None, order_labels=False):
    """Project existing snapshots only. Candle labels mark starts, flow labels mark closes."""
    opened, closed = rth_bounds(ctx.session)
    candles, last_close = _candles(ctx, read, opened, closed)
    quote, quote_health = _quote(ctx, candles, last_close, opened, closed)
    flow, flow_close = _flow(ctx, read.get("flow"))
    gamma, strikes = ({}, []) if ctx.expiry_waiting else _dealer(ctx, read.get("gamma_feed"), ctx.expiry)
    walls = gamma.get("levels") if isinstance(gamma.get("levels"), dict) else {}
    floor = positive(premium)
    tape, print_at, tape_received, marks = ([], None, None, [])
    if orders_enabled:
        tape, print_at, tape_received, marks = _tape(ctx, prints, prints_feed, opened, closed, floor, order_type, candles)
    chart = _price_chart(ctx, candles, interval, price_options, tape, marks, order_labels)
    near = _nearest_gamma(ctx, nearest)
    gamma_chart = None
    if near["rows"]:
        fig = exposure_figure(near["rows"], "strike", display_exposure_unit(nearest[2].obj),
                              quote["spot"], near["flip"], compact=True, focus_radius_pct=0.006)
        gamma_chart = json.loads(fig.to_json())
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
    if not orders_enabled:
        health["prints"] = dict(state="Disabled", time=None, detail="Large order markers are off")
    # Derive share CVD from the exact same validated minutes. Index comparisons
    # arrive from the existing comparison pane with their own symbol and source.
    if delta is None:
        delta = _share_delta(ctx, candles)
    for bar in candles:
        bar["time"] = _clock(bar.pop("time_utc"), minute=True)
    from gamma_guide import overview
    guide = overview(ctx, read.get("gamma_feed"), quote, decision if ctx.preview or not display_plan(decision) else {})
    return dict(gammaGuide=guide, nearestGamma=near, gammaFigure=gamma_chart, delta=delta, changes=[],
                priceFigure=chart, interval=interval, orderLabels=order_labels,
                ticker=ctx.ticker, provider="Preview" if ctx.preview else ctx.price_provider,
                mode="Preview" if ctx.preview else "Paused" if ctx.paused else "Live",
                status=session_state(ctx.now)["status"], session=str(ctx.session), scope=ctx.scope,
                time=_clock(ctx.now), opened=_clock(opened, minute=True), closed=_clock(closed, minute=True),
                ivRank=iv_rank, iv30=iv_30, gex=numeric(gamma.get("total")),
                flip=positive(walls.get("flip")), callWall=positive(walls.get("call_wall")),
                putWall=positive(walls.get("put_wall")), maxPain=positive(walls.get("max_pain")),
                levels=levels, candles=candles, gamma=strikes, flow=flow, prints=tape, ordersEnabled=orders_enabled,
                premium=floor, orderType=order_type, decision=_decision(ctx, read, decision), health=health, **quote)
