"""Read-only contract workspace routing. Worker execution uses its own established route."""
from collections import Counter
from datetime import datetime, timezone

from option_quotes import EXECUTION_QUOTE_SECONDS, fresh_option_rows, quote_age, quote_status
from terminal_data import first_listed_dte, numeric, positive, time_or_none, valid_date
from tradytics_feed import Feed, FeedError, Snapshot
from v3_options import contract_spec
from v3_provenance import DISPLAY_SOURCES, display_only, simulated_feed

from instrument_universe import INDEX_SYMBOLS, is_security
from webull_feed import DEFAULT_WORKSPACE_STRIKES


SCHWAB_CHAIN_ISSUES = frozenset({"empty_map", "bucket", "format", "side", "expiry", "provenance",
                                "terms", "deliverable", "conflicting_prices", "specification"})


def _schwab_row(raw, symbol, expiry, right, *, rejected=None):
    def reject(reason):
        if rejected is not None:
            rejected[reason] += 1
        return None

    if not isinstance(raw, dict):
        return reject("format")
    if raw.get("putCall") != right.upper():
        return reject("side")
    expiration = raw.get("expirationDate")
    if isinstance(expiration, (int, float)):
        at = time_or_none(expiration)
        expiration = at.date().isoformat() if at else None
    if str(expiration)[:10] != expiry:
        return reject("expiry")
    if not clean_broker_record(raw, "Schwab"):
        return reject("provenance")
    # Schwab chain variants use either nonStandard/bid/ask or
    # isNonStandard/bidPrice/askPrice. Conflicting fields cannot verify a book.
    nonstandard = raw.get("nonStandard", raw.get("isNonStandard"))
    if (any(type(raw[k]) is not bool for k in ("nonStandard", "isNonStandard") if k in raw)
            or ("isNonStandard" in raw and raw["isNonStandard"] is not nonstandard)):
        return reject("terms")
    if any(k in raw and k + "Price" in raw and numeric(raw[k]) != numeric(raw[k + "Price"])
           for k in ("bid", "ask")):
        return reject("conflicting_prices")
    deliverables = raw.get("optionDeliverablesList") or []
    adjusted = bool(nonstandard or raw.get("isMini") or raw.get("mini"))
    share = deliverables[0] if isinstance(deliverables,list) and len(deliverables)==1 and isinstance(deliverables[0],dict) else {}
    simple = (share.get("assetType") in ("EQUITY","ETF") and share.get("symbol")==symbol
              and positive(share.get("deliverableUnits")) is not None
              and numeric(share["deliverableUnits"])==positive(raw.get("multiplier")))
    cash_index = (symbol in INDEX_SYMBOLS and not adjusted and nonstandard is False
                  and share.get("assetType") in ("CASH", "CURRENCY") and share.get("currencyType", "USD") == "USD")
    if (adjusted or deliverables) and not (simple or cash_index):
        return reject("deliverable")
    if not simple and nonstandard is not False:
        return reject("terms")
    timestamp = positive(raw.get("quoteTimeInLong"))
    at = time_or_none(timestamp) if timestamp else None
    volatility_pct = positive(raw.get("volatility"))
    row = {
        "symbol": symbol, "contract": str(raw.get("symbol", "")).replace(" ", ""),
        "expiry": expiry, "type": right, "strike": positive(raw.get("strikePrice")),
        "standard": simple or nonstandard is False, "adjusted": adjusted,
        "deliverable_symbol": symbol if simple else None, "verified_root": raw.get("optionRoot") if simple else None, "exercise_style": raw.get("exerciseType"),
        "settlement_type": raw.get("settlementType"), "multiplier": numeric(raw.get("multiplier")), "updated_at": at.isoformat() if at else None,
        "bid_size": numeric(raw.get("bidSize")), "ask_size": numeric(raw.get("askSize")),
        "bid": positive(raw.get("bid", raw.get("bidPrice"))), "ask": positive(raw.get("ask", raw.get("askPrice"))),
        "last": positive(raw.get("last", raw.get("lastPrice"))),
        "volume": numeric(raw.get("totalVolume")), "open_interest": numeric(raw.get("openInterest")),
        "iv": volatility_pct / 100 if volatility_pct is not None and volatility_pct <= 500 else None,
    }
    for greek in ("delta", "gamma", "theta", "vega", "rho"):
        val = numeric(raw.get(greek))
        row[greek] = val if val is not None and val != -999 and (greek != "delta" or abs(val) <= 1) else None
    try:
        spec = contract_spec(row, symbol)
    except (TypeError, ValueError):
        return reject("specification")
    row["expiry_utc"] = min(spec.last_trade, spec.expires).isoformat()
    return row


def read_schwab_contracts(client, name, symbol, expiry=None, right=None):
    if not is_security(symbol):
        raise FeedError("UNSUPPORTED", "This asset has no supported equity or index option-chain route.")
    underlying = "$" + symbol if symbol in INDEX_SYMBOLS else symbol
    if name == "option_expirations":
        body = client._get("/expirationchain", {"symbol": underlying})
        items = body.get("expirationList", [])
        if body.get("symbol", underlying) != underlying or not isinstance(items, list):
            raise FeedError("SYMBOL UNVERIFIED", "Schwab listing identity could not be verified.")
        listed = {valid_date(str(row.get("expirationDate", ""))[:10]) for row in items if isinstance(row, dict)}
        dates = sorted(day for day in listed if day is not None)
        return Snapshot([{"symbol": symbol, "expiry": day.isoformat()} for day in dates],
                        {"source": "Schwab", "symbol": symbol}, datetime.now(timezone.utc))

    if name != "option_chain" or not valid_date(expiry) or right not in ("call", "put"):
        raise FeedError("INVALID SELECTION", "Choose a listed expiration and option side.")
    body = client._get("/chains", {"symbol": underlying, "contractType": right.upper(), "strategy": "SINGLE",
                                  "fromDate": expiry, "toDate": expiry, "includeUnderlyingQuote": "true"})
    if body.get("status") != "SUCCESS" or body.get("symbol") != underlying:
        raise FeedError("CHAIN UNAVAILABLE", "Schwab returned no verified chain for this underlying.")
    if body.get("isDelayed") is not False:
        raise FeedError("DELAYED OR UNVERIFIED", "Schwab has not confirmed current option-chain data.")
    meta = {"source": "Schwab", "symbol": symbol, "expiry": expiry, "delay_minutes": 0}
    rate = numeric(body.get("interestRate"))
    if rate is not None and -5 <= rate <= 30:
        meta["risk_free_rate"] = rate / 100
    entries = body.get(right + "ExpDateMap") or {}
    if not isinstance(entries, dict):
        raise FeedError("READ ERROR", "Schwab returned an unrecognized option-chain layout.")
    rows = []
    rejected = Counter()
    if not entries:
        rejected["empty_map"] += 1
    for bucket, strikes in entries.items():
        if str(bucket).split(":")[0] != expiry or not isinstance(strikes, dict):
            rejected["bucket"] += 1
            continue
        for items in strikes.values():
            if isinstance(items, list):
                for raw in items:
                    row = _schwab_row(raw, symbol, expiry, right, rejected=rejected)
                    if row is not None:
                        rows.append(row)
            else:
                rejected["format"] += 1
    if rejected:
        meta["chain_rejections"] = dict(rejected)
    if not rows:
        meta["coverage_note"] = "No verified simple-deliverable contracts for this expiration and side. Adjusted baskets and unverified settlement terms cannot be priced."
    return Snapshot(rows, meta, datetime.now(timezone.utc))


def live_feed(feed):
    if simulated_feed(feed):
        return Feed(error=FeedError("PREVIEW DATA", "Simulated records cannot supply a live contract workspace."))
    return feed


BROKER_SOURCE_MISMATCH = "Reported quote source conflicts with the broker route."
SIMULATED_BROKER_QUOTE = "Simulated broker observation excluded."


def broker_attribution_issue(fields, source):
    if display_only(fields) or fields.get("simulated"):
        return SIMULATED_BROKER_QUOTE
    if fields.get("source") not in (None, source):
        return BROKER_SOURCE_MISMATCH
    return None


def clean_broker_record(row, source):
    """Reject adverse raw fields before normalization drops them. Timing is checked separately."""
    return (isinstance(row, dict) and not broker_attribution_issue(row, source)
            and not any(row.get(key) for key in ("stale", "delayed", "isDelayed"))
            and row.get("realtime", True) is True
            and numeric(row.get("delay_minutes", 0)) == 0)


def clean_option_book(row, source):
    """An exact quote cannot contradict the standard terms of the selected series."""
    return (clean_broker_record(row, source) and row.get("standard", True) is True
            and not any(row.get(key) for key in ("adjusted", "nonStandard", "isNonStandard", "mini", "isMini"))
            and all(numeric(row.get(key, 100)) == 100
                    for key in ("multiplier", "contract_multiplier", "contractMultiplier")))


def reported_quote_source(fields):
    source = fields.get("source")
    if source in (None, "Webull", "Schwab", "Tradytics"):
        return source
    if isinstance(source, str) and source.strip().lower() in DISPLAY_SOURCES:
        return source.strip().lower()
    return "unrecognized"


def native_webull_chain(feed, symbol, expiry):
    if not feed or not feed.snapshot or feed.error:
        return False
    meta = feed.snapshot.meta
    return (meta.get("source") == "Webull" and meta.get("symbol") == symbol and meta.get("expiry") == expiry
            and not broker_attribution_issue(meta, "Webull")
            and all(not broker_attribution_issue(row, "Webull") for row in feed.rows))


def contract_expirations(ctx):
    feed = ctx.get("expirations", symbol=ctx.ticker)
    if ctx.preview:
        return feed
    feed = live_feed(feed)
    if first_listed_dte(feed, ctx.ticker, ctx.session, ctx.now) is not None or not ctx.schwab_store:
        return feed
    return live_feed(ctx.schwab_store.get("option_expirations", symbol=ctx.ticker, paused=ctx.paused))


def reported_realtime(row, feed):
    if not feed.snapshot:
        return False
    values = [numeric(v) for v in (row.get("delay_minutes"), feed.snapshot.meta.get("delay_minutes")) if v is not None]
    return bool(values) and all(v == 0 for v in values)


def broker_route_gate(feed, row, symbol, expiry, right, now, max_age, paused):
    """Same route gates for selecting a broker and explaining discarded books."""
    if not feed.snapshot:
        return "No broker snapshot"
    if feed.snapshot.received_at > now:
        return "Chain was not available at the decision timestamp."
    meta = feed.snapshot.meta
    if (meta.get("symbol") not in (None, symbol) or meta.get("expiry") not in (None, expiry)
            or row.get("symbol") not in (None, symbol) or row.get("expiry") != expiry or row.get("type") != right):
        return "Outside requested symbol, expiry or side."
    quality = quote_status(row, feed, now, max_age=max_age, paused=paused)
    if quality != "Fresh quote":
        return quality
    if not reported_realtime(row, feed):
        return "Option quote delay is unverified or nonzero."
    if quote_age(row.get("updated_at"), now) >= max_age:
        return "Stale quote"
    try:
        spec = contract_spec(row, symbol)
    except (ValueError, TypeError):
        return "Unsupported or mismatched contract specification."
    return "Expired contract" if min(spec.expires, spec.last_trade) <= now else None


def usable_chain(feed, ctx, expiry, right, *, broker_only=False, strike=None):
    max_age = ctx.option_max_age
    if broker_only:
        if not feed.snapshot or feed.snapshot.received_at > ctx.now:
            return False
        max_age = min(max_age, EXECUTION_QUOTE_SECONDS)
        return any(broker_route_gate(feed, row, ctx.ticker, expiry, right, ctx.now, max_age, ctx.paused) is None
                   for row in feed.rows)
    rows = fresh_option_rows(feed, ctx.ticker, expiry, ctx.now, paused=ctx.paused, max_age=max_age)
    for row in rows:
        if row.get("type") != right:
            continue
        try:
            spec = contract_spec(row, ctx.ticker)
        except (ValueError, TypeError):
            continue
        if min(spec.expires, spec.last_trade) > ctx.now:
            return True
    return False


def contract_chain(ctx, expiry, right, *, broker_only=False, browse=False, workspace=False,
                   workspace_strikes=DEFAULT_WORKSPACE_STRIKES, workspace_strike=None, prior_webull=None, observe=None,
                   cache_only=False):
    expiry = str(expiry)
    if ctx.preview:
        return ctx.option_chain(expiry, right=right, near=False)

    candidates = []
    if ctx.has_webull_options:
        can_browse = browse and ctx.ticker == "XSP" and not broker_only
        if cache_only and broker_only:
            # Do not pause quality checks on the decision context. Only suppress
            # new network work on this particular spot-anchored cache key.
            feed = ctx.webull_store.options(ctx.ticker, expiry, ctx.chart_quote["price"], ctx.now, paused=True)
            label = "Webull"
        elif workspace and not broker_only:
            quote = ctx.chart_quote
            feed = ctx.webull_store.options(ctx.ticker, expiry, quote["price"] if quote else None,
                                            ctx.now, paused=ctx.paused, browse=can_browse,
                                            workspace_side=right, workspace_strikes=workspace_strikes,
                                            **({"exact_strike": workspace_strike} if workspace_strike is not None else {}))
            label = "Webull"
        else:
            feed, label = ctx.option_chain(expiry, provider="Webull", right=right, near=False,
                                           **({"browse": True} if can_browse else {}))
        feed = live_feed(feed)
        if (broker_only and label == "Webull" and prior_webull and native_webull_chain(feed, ctx.ticker, expiry)
                and feed.snapshot.received_at > ctx.now and native_webull_chain(prior_webull, ctx.ticker, expiry)):
            pinned_ok = usable_chain(prior_webull, ctx, expiry, right, broker_only=True)
            if observe:
                observe(feed, label, expiry, "broker read", "unusable")
                observe(prior_webull, label, expiry, "retained decision snapshot", "routed" if pinned_ok else "unusable")
            if pinned_ok:
                return prior_webull, label
        else:
            usable = usable_chain(feed, ctx, expiry, right, broker_only=broker_only, strike=workspace_strike)
            if observe:
                observe(feed, label, expiry, "broker read", "routed" if usable else "unusable")
            if usable:
                return feed, label
        candidates.append((feed, label))
    if ctx.schwab_store and is_security(ctx.ticker):
        feed = live_feed(ctx.schwab_store.get("option_chain", symbol=ctx.ticker, expiry=expiry,
                                              right=right, paused=ctx.paused or cache_only))
        usable = usable_chain(feed, ctx, expiry, right, broker_only=broker_only, strike=workspace_strike)
        if observe:
            observe(feed, "Schwab", expiry, "broker read", "routed" if usable else "unusable")
        if usable:
            return feed, "Schwab"
        candidates.append((feed, "Schwab"))
    if broker_only:
        return next(((f, name) for f, name in candidates if f.rows),
                    candidates[0] if candidates else (Feed(error=FeedError("UNAVAILABLE", "Broker option quotes unavailable.")), "Broker"))
    if not candidates:
        return Feed(error=FeedError("UNAVAILABLE", "Connect Webull or Schwab to read exact-expiry quotes.")), "Broker"
    # Preserve the selected provider's explanation when all live requests are unusable.
    for candidate in candidates:
        if candidate[0].rows:
            return candidate
    if browse:
        pending = next((candidate for candidate in candidates if candidate[0].loading), None)
        if pending:
            return pending
    return next((candidate for candidate in candidates if candidate[0].error), candidates[0])
