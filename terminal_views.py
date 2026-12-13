"""Terminal views. Fetch only the feeds needed by the page on screen."""
from __future__ import annotations

from ticker_workspace import selectable_table
from cash_pair import feed_issue
from instrument_universe import is_security
import json
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import cached_property

import pandas as pd
import streamlit as st

from chart_studies import ANCHOR, BANDS, MACD, MTF, OPENING, PIVOTS, RSI, completed_five_minute_ema, intraday_levels, trend_strip
from v3_views import contracts as contracts_v3, learning as learning_v3, movement_panel
from v3_movement import enabled as v3_enabled
from data_utils import DataError, field, utc
from decision_flow import price_quote_issues, usable_exposure
from dealer_integrity import validate_exposure
from decision_ui import (command_panel, dashboard_decision, dealer_center, iv_center, journal_panel, option_entry_panel,
                         probability_center, validation_view)
from desk_analytics import (FIVE_MINUTES, MINUTE, candles_on, flow_read, mark_orders, order_rows, price_levels,
                            realized_regime, replay_setups, session_window, setup_read, share_cvd, signed_moves)
from dealer_heatmap import heatmap_view, level_name, nearby_levels, read_column, spot_reference
from ema_trend import ema_trend
from price_viewport import render_price_chart
from market_session import ET, active_session, rth_bounds, session_state
from movement_detector import early_price_move
from movement_ui import nav_button
from monte_carlo import forecast, walk_forward
from option_quotes import age_text, option_rows, quote_age, quote_status, sample_exposure, spread_fraction
from schwab_feed import quote_status as schwab_quote_status
from terminal_charts import (bubble_figure, cvd_figure, dark_figure, exposure_figure, flow_desk_figure, flow_figure,
                             forecast_figure, futures_activity_figure, money_map_figure, price_figure, series_figure)
from terminal_data import closed_dark_flow, eastern_display, eastern_timestamp
from terminal_data import (INDICES, chart_buckets, completed_boundary, display_exposure_unit, et_time, expiration_date,
                           feed_has_delay, filter_expiration, first_listed_dte, interval_length, numeric, positive, price_bars, quote_row,
                           same_ticker, scope_timeline, session_rows, snapshot_forecast_gate, source_stamp, status,
                           ticker_symbol, time_or_none)
from terminal_style import (AMBER, BLUE, RED, TEAL, VIOLET, amount, chart_quote_caption, compact, empty, esc, feed_stamp, kpis,
                            panel_header, plot, ratio_pct, signed_pct)
from tradytics_feed import ENDPOINTS, Feed, FeedError
from monitor_storage import SharedStore
from signal_explain import describe
from tradingview_levels import (PINE_COLORS, dark_levels, dealer_levels, expected_levels, export_payload, pine_script)
from webull_feed import INDEX_SYMBOLS, supports_options, webull_price_quality

LEVELS = (("put_wall", "Put wall", "down", RED), ("flip", "Gamma flip", "gold", AMBER),
          ("call_wall", "Call wall", "up", TEAL), ("max_pain", "Max pain", "purple", VIOLET))
SIGNAL_PATTERNS = ("repeat-flow", "opening-calls", "heavy-calls", "etf-repeat-calls", "itm-puts", "burst-calls", "index-tide-calls")


@dataclass
class Desk:
    ticker: str
    now: datetime
    store: object
    preview: bool
    paused: bool
    dte: int | None
    configured: bool
    price_provider: str = "Tradytics"
    config_error: str | None = None
    journal: object | None = None
    shared: object | None = None
    webull_store: object | None = None
    webull_prices: dict | None = None
    expiry_waiting: bool = False
    price_fallback: str | None = None
    schwab_store: object | None = None
    ai_plans_enabled: bool = False

    def offers(self, name):
        """Use the live client's capabilities. Demo and archive stores can still serve original records."""
        catalog = getattr(getattr(self.store, "client", None), "endpoints", None)
        return self.store is not None and (not isinstance(catalog, dict) or name in catalog)

    def get(self, name, **params):
        params = {key: value for key, value in params.items() if value is not None}
        if self.preview:
            return self.store.get(name, **params)
        if self.store:
            if not self.offers(name):
                return Feed(error=FeedError("UNSUPPORTED", "Use Webull or Schwab for cash candles and broker quotes."))
            return self.store.get(name, paused=self.paused, **params)
        return Feed(error=FeedError("CONFIG", self.config_error or "Tradytics setup is required."))

    @property
    def day(self):
        return self.now.astimezone(ET).date()

    @cached_property
    def session(self):
        return active_session(self.now)

    @property
    def expiry(self):
        return expiration_date(self.session, self.dte)

    @property
    def scope(self):
        if self.expiry_waiting:
            return "Waiting for listed expiry"
        return f"{self.dte} DTE · {self.expiry}" if self.expiry else "All DTE"

    @property
    def quote_endpoint(self):
        return "indices" if self.ticker in INDEX_SYMBOLS else "quotes"

    @cached_property
    def _quote_feed(self):
        return self.get("indices") if self.quote_endpoint == "indices" else self.get("quotes", symbol=self.ticker, limit=10)

    def quote_feed(self):
        return self._quote_feed

    def schwab_feed(self, name, **params):
        if self.preview or not self.schwab_store:
            return Feed(error=FeedError("NOT CONFIGURED", "Configure Schwab market data in the private app settings."))
        return self.schwab_store.get(name, symbol=self.ticker, paused=self.paused, **params)

    @cached_property
    def schwab_quote(self):
        return self.schwab_feed("quote")

    @cached_property
    def schwab_bars(self):
        return self.schwab_feed("history")

    @cached_property
    def schwab_quote_state(self):
        return schwab_quote_status(self.schwab_quote, self.now, self.paused)

    @cached_property
    def webull_quality(self):
        if not self.webull_store or (self.ticker in INDEX_SYMBOLS and self.ticker != "SPX"):
            return {}
        return webull_price_quality(self.webull_price_feed("quote"), self.webull_price_feed("history"),
                                    self.webull_store.settings, self.now, paused=self.paused, ticker=self.ticker)

    def webull_price_feed(self, kind):
        return (self.webull_prices or {}).get(kind, Feed())

    def quote(self):
        if self.price_provider == "Schwab":
            return self.schwab_quote.obj
        if self.price_provider == "Webull":
            q = self.webull_price_feed("quote").obj
            price = self.webull_quality.get("price")
            previous = positive(q.get("pre_close"))
            return {"price": price, "name": self.ticker,
                    "previous_close": previous, "price_at": self.webull_quality.get("price_time_utc"),
                    "change_pct": 100 * (price / previous - 1) if price and previous else None}
        return quote_row(self.quote_feed(), self.ticker)

    @cached_property
    def chart_quote(self):
        """A same-session, fresh underlying observation for display between closes."""
        quote = self.quote()
        price = positive(quote.get("price"))
        observed = time_or_none(field(quote, "price_at", "time"))
        market = session_state(self.now)
        opened = time_or_none(market["open_utc"])
        if (market["status"] != "OPEN" or not opened or not observed or observed < opened
                or price is None or price_quote_issues(self, quote)):
            return None
        if self.price_provider == "Webull" and feed_has_delay(self.webull_price_feed("quote")):
            return None
        source = "Preview" if self.preview else self.price_provider
        basis = self.webull_quality["price_kind"] if self.price_provider == "Webull" else "Reported price"
        return {"price": price, "at": observed, "source": source, "basis": basis}

    @cached_property
    def _current_history(self):
        if self.price_provider == "Schwab":
            return self.schwab_bars.obj.get("candles", []), self.schwab_bars
        if self.price_provider == "Webull":
            feed = self.webull_price_feed("history")
            return feed.obj.get("candles", []), feed
        return self._tradytics_history()

    def history(self, daily=False, *, session=None, symbol=None):
        # Never pair a different provider's bars with the current execution quote.
        ticker = symbol or self.ticker
        if ticker == self.ticker and not daily and session in (None, self.session):
            return self._current_history
        if self.preview:
            return self._tradytics_history(daily=daily, session=session, symbol=ticker)
        # Separate historical charts and SPY comparison panes may use a broker
        # independently of the decision source. The returned feed owns the label.
        if self.schwab_store:
            params = {"session": str(session)} if not daily and session else {}
            feed = self.schwab_store.get("daily" if daily else "history", symbol=ticker, paused=self.paused, **params)
            if feed.snapshot and feed.snapshot.meta.get("symbol") not in (None, ticker):
                return [], Feed(error=FeedError("SYMBOL UNVERIFIED", "History returned a different symbol."))
            return feed.obj.get("candles", []), feed
        if not daily and self.webull_store and (ticker not in INDEX_SYMBOLS or ticker == "SPX"):
            prices = self.webull_prices if ticker == self.ticker else self.webull_store.prices([ticker], paused=self.paused).get(ticker)
            feed = (prices or {}).get("history", Feed())
            candles = feed.obj.get("candles", [])
            return (candles_on(candles, session) if session else candles), feed
        return self._tradytics_history(daily=daily, session=session, symbol=ticker)

    def _tradytics_history(self, daily=False, *, session=None, symbol=None):
        ticker = symbol or self.ticker
        result = self.get("bars", symbol=ticker, timeframe="1d" if daily else "1m", limit=180 if daily else 5000,
                          to=str(session) if session else None,
                          **{"from": str((session or self.day) - timedelta(days=280 if daily else 8))})
        return price_bars(result, ticker, self.now, daily=daily), result

    @property
    def has_webull_options(self):
        return not self.preview and bool(self.webull_store) and supports_options(self.ticker)

    @property
    def option_max_age(self):
        return min(120, self.webull_store.settings.option_max_age) if self.webull_store else 120

    def option_chain(self, expiry, *, provider=None, right=None, near=True, browse=False):
        if browse and self.ticker == "XSP":
            spot = self.chart_quote["price"] if self.chart_quote else None
        else:
            spot = positive(self.quote().get("price"))
        if provider == "Webull" or (provider is None and expiry and self.has_webull_options):
            feed = self.webull_store.options(self.ticker, expiry, spot, self.now, paused=self.paused,
                                             **({"browse": True} if browse and self.ticker == "XSP" else {})) if self.has_webull_options else Feed()
            return feed, "Webull"
        if not self.offers("chain"):
            return Feed(error=FeedError("UNAVAILABLE", "Use a configured broker for exact-expiry option quotes.")), "Broker"
        # Stable query bounds for replay and preview data.
        anchor = None
        if near and spot:
            step = max(.25, 10 ** (len(str(int(spot))) - 2) / 2)
            anchor = max(step, step * round(spot / step))
        return self.get("chain", symbol=self.ticker, limit=250, expiry=expiry, type=right,
                        min_strike=round(anchor * .97, 3) if anchor else None,
                        max_strike=round(anchor * 1.03, 3) if anchor else None), "Preview" if self.preview else "Tradytics"

    def dark_flow(self, min_notional=1_000_000):
        if self.ticker in INDICES:
            return Feed(error=FeedError("UNSUPPORTED", "Cash indices have no stock block flow."))
        feed = self.get("dark_flow", symbol=self.ticker, date=str(self.session), interval="5m",
                        venue="dark_pool", min_notional=min_notional)
        return closed_dark_flow(feed, self.ticker, self.session, self.now)

    def exposure(self, greek="gamma", by="strike"):
        return self.get("exposure", symbol=self.ticker, greek=greek, by=by, expiry=self.expiry)

    def timeline(self, *, interval="5m", session=None, market=False, symbol=None):
        first = None
        if self.dte and session is None and not market and symbol in (None, self.ticker):
            first = first_listed_dte(self.get("expirations", symbol=self.ticker), self.ticker, self.session, self.now)
        return scope_timeline(self.get, self.now, self.dte, symbol=None if market else symbol or self.ticker,
                              interval=interval, session=session, first_dte=first)

    def tape(self, *, session=None, limit=250, **filters):
        day = session or self.session
        # A premarket workspace displays the previous completed session.  An
        # undated tape request would instead fetch today's (empty) prints.
        feed = self.get("flow", symbol=self.ticker, date=str(day) if day != self.day or session else None,
                        expiry=expiration_date(day, self.dte), limit=limit, **filters)
        rows = filter_expiration(feed.rows, day, self.dte)
        return order_rows(rows, self.ticker, self.now, session=day), feed

    def title(self, filename):
        return ("demo_" if self.preview else "") + self.ticker + "_" + filename


def tone(value):
    value = numeric(value)
    return "" if value is None or value == 0 else "up" if value > 0 else "down"


def metric(label, value, subtitle="", direction=None):
    return label, value, subtitle, tone(direction)


def table(rows, *, height=285, config=None):
    if rows:
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True, height=height, column_config=config)


def csv_export(rows, name, key):
    if not rows:
        return
    safe = [{k: ("'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v)
             for k, v in row.items()} for row in rows]
    st.download_button("Download CSV", pd.DataFrame(safe).to_csv(index=False), file_name=name, mime="text/csv", key=key)


def option_levels(gamma):
    levels = gamma.get("levels")
    return levels if isinstance(levels, dict) else {}


def level_list(gamma, spot=None):
    levels = option_levels(gamma)
    for key, label, color, _ in LEVELS:
        price = positive(levels.get(key))
        distance = f" · {(price / spot - 1) * 100:+.2f}%" if price is not None and spot else ""
        st.markdown(f'<div class="qd-level"><span><i class="qd-dot {color}"></i>{label}</span>'
                    f'<strong>{amount(price)}<small>{esc(distance)}</small></strong></div>', unsafe_allow_html=True)


def flow_rows(ctx, feed, market=False):
    return session_rows(feed.rows if market else same_ticker(feed.rows, ctx.ticker))


def net_sum(rows, field_name):
    values = [n for row in rows if (n := numeric(row.get(field_name))) is not None]
    return sum(values) if values else None


def render_chart(fig, key, feed=None, message="No observations returned for these filters."):
    if fig is not None:
        plot(fig, key)
    else:
        empty(feed, message)


def default_premium(ticker):
    if ticker in INDICES:
        return 500_000
    if ticker in {"SPY", "QQQ", "IWM", "DIA"}:
        return 250_000
    return 100_000


def read_price(ctx):
    candles, bars = ctx.history()
    # Providers return completed RTH candles. Trim a newer cache update
    # if it arrived after this scan's evaluation time.
    end = len(candles)
    while end and utc(candles[end - 1]["time_utc"]) + MINUTE > ctx.now:
        end -= 1
    if end < len(candles):
        candles = candles[:end]
    close = utc(candles[-1]["time_utc"]) + MINUTE if candles else None
    usable = bool(not ctx.paused and not bars.error and not feed_has_delay(bars) and candles
                  and not feed_issue(bars, ctx.ticker, ctx.now, ctx.price_provider, close)
                  and not (bars.snapshot and bars.snapshot.meta.get("sandbox")))
    if ctx.price_provider == "Webull" and ctx.ticker == "SPX":
        usable = usable and bars.obj.get("delay_minutes") == 0
    if ctx.price_provider == "Schwab":
        usable = usable and not ctx.schwab_quote.error and ctx.schwab_quote.obj.get("realtime") is True
    ready = bool(usable and close
                 and close.astimezone(ET).date() == ctx.session and 0 <= (ctx.now - close).total_seconds() <= 120)
    if ctx.price_provider == "Webull":
        ready = ready and ctx.webull_quality.get("bars_ready", False)
    elif ctx.price_provider == "Schwab":
        ready = ready and ctx.schwab_quote_state == "FRESH QUOTE"
    return {"candles": candles, "bars": bars, "minute_close": close, "bars_ready": ready, "bars_usable": usable}


def _current_cash_pair(ctx, prices):
    return prices["bars_ready"] and not price_quote_issues(ctx, ctx.quote(), setup_close=prices["minute_close"])


def route_price(ctx, preference):
    """Share Auto price selection between the dashboard and the Discord worker."""
    prices = read_price(ctx)
    if ctx.price_provider == "Schwab" and preference == "Auto" and not ctx.preview and not ctx.paused:
        return route_schwab(ctx, prices)
    regular = session_state(ctx.now)["status"] == "OPEN"
    if (ctx.price_provider != "Webull" or preference != "Auto" or ctx.preview or ctx.paused
            or (_current_cash_pair(ctx, prices) if regular else prices["bars_ready"])):
        return ctx, prices
    if ctx.schwab_store:
        broker = replace(ctx, price_provider="Schwab")
        candidate = read_price(broker)
        _, closed = rth_bounds(ctx.session)
        if _current_cash_pair(broker, candidate) or (candidate["bars_usable"] and candidate["minute_close"] == closed
                                                  and broker.schwab_quote_state == "SESSION CLOSE"):
            broker.price_fallback = f"Waiting for current Webull {ctx.ticker} candles."
            return broker, candidate
    if not ctx.offers("bars"):
        return ctx, prices
    fallback = replace(ctx, price_provider="Tradytics")
    alternate = read_price(fallback)
    if session_state(ctx.now)["status"] == "OPEN":
        usable = _current_cash_pair(fallback, alternate)
        # Price-only chart/EMA consumers can display explicitly unpaired candles when no pair exists.
        if not usable and not prices["bars_ready"] and alternate["bars_ready"]:
            usable = True
    else:
        usable = alternate["bars_usable"] and (not prices["bars_usable"] or
                                               alternate["minute_close"] > prices["minute_close"])
    if not usable:
        return ctx, prices
    bars = ctx.webull_price_feed("history")
    if bars.error:
        fallback.price_fallback = str(bars.error)
    elif ctx.webull_store and ctx.webull_store.settings.endpoint == "api.sandbox.webull.com":
        fallback.price_fallback = "Webull PaperTrade is configured for testing."
    else:
        fallback.price_fallback = "Waiting for current Webull minute candles."
    return fallback, alternate


def route_schwab(ctx, prices):
    opened, closed = rth_bounds(ctx.session)
    regular = opened <= ctx.now < closed
    first_minute = regular and ctx.now < opened + MINUTE
    if regular:
        if _current_cash_pair(ctx, prices) or first_minute and ctx.chart_quote:
            return ctx, prices
    elif prices["bars_usable"] and prices["minute_close"] == closed and ctx.schwab_quote_state == "SESSION CLOSE":
        return ctx, prices

    # Check a whole alternate pair. A Schwab quote and another provider's candles must
    # never be published as one Schwab observation or stored under its journal scope.
    for source, store in (("Webull", ctx.webull_store), ("Tradytics", ctx.store)):
        if not store or (source == "Tradytics" and not ctx.offers("bars")):
            continue
        fallback = replace(ctx, price_provider=source)
        if source == "Webull" and fallback.webull_prices is None:
            fallback.webull_prices = store.prices([ctx.ticker]).get(ctx.ticker)
        alternate = read_price(fallback)
        if regular:
            valid = _current_cash_pair(fallback, alternate) or first_minute and fallback.chart_quote
        else:
            quote = fallback.quote()
            at = time_or_none(field(quote, "price_at", "time"))
            feed = fallback.webull_price_feed("quote") if source == "Webull" else fallback.quote_feed()
            valid = (alternate["bars_usable"] and alternate["minute_close"] == closed and positive(quote.get("price"))
                     and at and at.astimezone(ET).date() == ctx.session and closed - 2 * MINUTE <= at <= ctx.now
                     and not feed.error and not feed_has_delay(feed) and not quote.get("stale")
                     and (numeric(feed.obj.get("delay_minutes")) or 0) <= 0
                     and (numeric(quote.get("delay_minutes")) or 0) <= 0)
        if valid:
            issue = ctx.schwab_quote.error or ctx.schwab_bars.error
            if issue:
                reason = str(issue)
            elif ctx.schwab_quote_state not in ("FRESH QUOTE", "SESSION CLOSE"):
                reason = "Quote status · " + ctx.schwab_quote_state
            else:
                reason = "Waiting for a current completed one-minute candle."
            fallback.price_fallback = f"Schwab {ctx.ticker} · {reason}"
            return fallback, alternate
    return ctx, prices


def read_workspace(ctx, *, include_flow=True, prices=None, timeline=None):
    # Start independent provider reads before working on the candles.
    timeline = timeline if timeline is not None else ctx.timeline() if include_flow else Feed()
    gamma_feed = ctx.exposure()
    vol_feed = ctx.get("volatility", symbol=ctx.ticker)
    prices = read_price(ctx) if prices is None else prices
    candles, bars = prices["candles"], prices["bars"]
    buckets = chart_buckets(candles, 5)
    gamma, gamma_issue = validate_exposure(ctx, "gamma", ctx.expiry, gamma_feed, display=True)
    day_bars = candles_on(buckets, ctx.session)
    regime = realized_regime(buckets)
    price_stamp = utc(day_bars[-1]["time_utc"]) + FIVE_MINUTES if day_bars else None
    flow_stamp = utc(timeline.rows[-1]["time"]) + FIVE_MINUTES if timeline.rows else None
    expected_close = completed_boundary(ctx.now, ctx.session, FIVE_MINUTES)
    reasons = []
    regular = session_state(ctx.now)["status"] == "OPEN"
    gex = numeric(gamma.get("total")) if regular else None
    if not regular:
        reasons.append("Regular session is closed.")
    if not prices["bars_ready"]:
        opened, _ = rth_bounds(ctx.session)
        if opened <= ctx.now < opened + MINUTE:
            reasons.append(f"Waiting for the first completed {ctx.price_provider} minute at {et_time(opened + MINUTE, short=True)} ET.")
        else:
            reasons.append(f"Waiting for fresh completed {ctx.price_provider} candles.")
    if ctx.expiry_waiting:
        reasons.append("Waiting for the nearest listed expiration.")
    if ctx.paused:
        flow_state = "Paused"
    elif not regular:
        flow_state = "Session closed"
    elif timeline.error or feed_has_delay(timeline):
        flow_state = "Feed unavailable" if timeline.error else "Reported delay"
    elif not flow_stamp:
        flow_state = "Waiting for flow"
    elif expected_close and flow_stamp < expected_close:
        flow_state = "Flow late"
    elif price_stamp != expected_close or price_stamp != flow_stamp:
        flow_state = "Waiting for matching price close"
    else:
        flow_state = "Aligned"
    if flow_state != "Aligned":
        reasons.append(f"Tradytics flow: {flow_state.lower()}. A matching completed 5-minute close is required.")
    if not flow_read(timeline.rows) or not regime.get("atr"):
        reasons.append("Need 30 minutes of session flow and enough recent candles.")
    levels = price_levels(buckets, ctx.session)
    plan = setup_read(buckets, timeline.rows, ctx.session, regime, levels, gex=gex, ready=not reasons)
    price_watch = early_price_move(candles, ctx.session, ctx.now) if regular and prices["bars_ready"] else None
    price_trend = ema_trend(candles, ctx.session, ctx.now) if regular and prices["bars_ready"] else None
    return {**prices, "buckets": buckets, "gamma_feed": gamma_feed,
            "gamma": gamma, "gamma_issue": gamma_issue, "flow": timeline, "vol": vol_feed, "price_stamp": price_stamp, "price_trend": price_trend,
            "flow_stamp": flow_stamp, "flow_state": flow_state, "price_watch": price_watch,
            "regime": regime, "plan": plan, "levels": levels, "reasons": reasons}


def chart_exposure(ctx, read):
    """Allow a same-session snapshot after the close and require fresh GEX during trading."""
    return validate_exposure(ctx, "gamma", ctx.expiry, read["gamma_feed"], display=True)[0]


def level_inputs(ctx, read, *, strikes=0, dark_count=3, show_expected=False):
    """Keep a late or missing provider snapshot out of today's chart layers."""
    spot = positive(ctx.quote().get("price")) or (read["buckets"][-1]["close"] if read["buckets"] else None)
    gamma = chart_exposure(ctx, read)
    dark = ctx.get("dark_levels", symbol=ctx.ticker, window=5, limit=30) if ctx.ticker not in INDICES and dark_count else Feed()
    dark_day = source_stamp("dark_levels", dark, ctx.ticker)
    dark_ok = dark.snapshot and not dark.error and (dark_day is None or dark_day == ctx.session)
    dark_rows = dark_levels(same_ticker(dark.rows, ctx.ticker), dark.snapshot.received_at.isoformat(), dark_count) if dark_ok else []
    vol_feed = read["vol"]
    vol_day = source_stamp("volatility", vol_feed, ctx.ticker)
    expected = expected_levels(vol_feed.obj, spot) if show_expected and vol_day == ctx.session and not vol_feed.error else []
    return read["levels"] + dealer_levels(gamma, spot, strikes) + dark_rows + expected, dark


def nearest_chart_levels(levels, rows, show_all):
    if not rows:
        return []
    visible = rows[-105:]
    price = visible[-1]["close"]
    low, high = min(b["low"] for b in visible), max(b["high"] for b in visible)
    pad = max((high - low) * .25, price * .0005)
    candidates = sorted((level for level in levels if low - pad <= level.price <= high + pad),
                        key=lambda level: (abs(level.price - price), level.label))
    selected = []
    for level in candidates:
        if any(abs(other.price - level.price) < price * .00015 for other in selected):
            continue
        selected.append(level)
        if len(selected) == (12 if show_all else 3):
            break
    return [(level.label, level.price, PINE_COLORS[level.kind]) for level in selected]


def price_panel(ctx, read):
    with st.container(border=True):
        panel_header("Price & large orders", "price", "overview_price", "Completed candles · New York time")
        timeframe = st.segmented_control("Candle timeframe", ["1m", "3m", "5m", "15m", "1h", "1D"], default="5m",
                                           key="overview_timeframe", label_visibility="collapsed") or "5m"
        daily = timeframe == "1D"
        with st.expander("Price chart filters"):
            overlays = st.toggle("Levels & VWAP", value=True, key="overview_overlays", disabled=daily)
            a, b, c = st.columns(3)
            show_orders = a.toggle("Large order markers", value=True, key="price_show_orders")
            premium = b.number_input("Minimum premium ($)", min_value=25_000, max_value=100_000_000,
                                     value=default_premium(ctx.ticker), step=25_000, key=f"price_min_{ctx.ticker}")
            option_type = c.selectbox("Show contracts", ["Calls & puts", "Calls", "Puts"], key="price_order_type")
            a, b, c = st.columns(3)
            labels = a.toggle("Show strike and premium labels", key="price_order_labels", disabled=daily)
            more_levels = b.toggle("Show more levels", key="price_more_levels", disabled=daily)
            show_ema = c.toggle("EMA 9 and 21", value=True, key="price_ema")
            show_gamma = a.toggle("Gamma brake / amplifier", value=True, key="price_gamma_markers", disabled=daily)
            show_kli = a.toggle("Key Level Intelligence", value=True, key="price_kli_zones", disabled=daily)
            chart_type = st.selectbox("Price chart style", ["Candles", "Hollow up candles", "OHLC bars", "Close line", "Heikin-Ashi"],
                                      key="chart_price_style")
            options = [BANDS, PIVOTS] if daily else [OPENING, ANCHOR, PIVOTS, BANDS]
            if timeframe in ("1m", "3m"):
                options.append(MTF)
            studies = st.multiselect("Price overlays", options,
                                     key="chart_daily_studies" if daily else "chart_session_studies")
            oscillator = st.selectbox("Momentum pane", ["Off", RSI, MACD], key="chart_oscillator")
        candles, feed = ctx.history(daily=True) if daily else (read["candles"], read["bars"])
        using_webull = ctx.price_provider == "Webull" and not daily
        rows = candles if daily else chart_buckets(candles, {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "1h": 60}[timeframe],
                                                   estimate_vwap=using_webull)
        levels, _ = level_inputs(ctx, read, show_expected=more_levels) if overlays and not daily else ([], Feed())
        prints, prints_feed = ([], Feed())
        # The Overview stays intraday when the optional chart shows daily bars.
        # Both views consume this one filtered tape.
        if show_orders:
            prints, prints_feed = ctx.tape(min_premium=premium, type={"Calls": "call", "Puts": "put"}.get(option_type))
        marks = []
        if not daily and rows and prints:
            visible = rows[-105:]
            start = utc(visible[0]["time_utc"])
            end = utc(visible[-1]["time_utc"]) + interval_length(timeframe)
            marks = mark_orders([order for order in prints if start <= order["stamp"] < end],
                                candles_on(candles, ctx.session), 14 if labels else 32)
        chart_levels = nearest_chart_levels(levels, rows, more_levels)
        if show_gamma and not daily and not ctx.expiry_waiting and rows:
            column = read_column(ctx, "gamma", ctx.expiry, read["gamma_feed"])
            spot, _ = spot_reference(ctx, column)
            for strike, net in nearby_levels(column.values, spot):
                label = f"{level_name(net)} {strike:g}"
                # Keep an existing wall label when the two indicators occupy the same strike.
                same = next((i for i, level in enumerate(chart_levels) if level[1] == strike), None)
                if same is not None:
                    label = f"{chart_levels.pop(same)[0]} · {label}"
                chart_levels.append((label, strike, TEAL if net > 0 else VIOLET))
        levels_by_close = intraday_levels(candles, ctx.session, ctx.now) if OPENING in studies or ANCHOR in studies else {}
        from contract_plan_view import pinned_positions
        paper_positions = pinned_positions(ctx, all_tracks=True) if not daily and not ctx.preview else ()
        if paper_positions is None:
            st.caption("Paper position markers unavailable from this journal.")
        kli_zones = []
        if show_kli and not daily and rows:
            from kli_reference import closed_context
            reference = closed_context(ctx, read)
            if reference is not None:
                kli_zones = reference["zones"]
            elif read["bars_ready"]:
                from kli_levels import discover_levels
                kli_zones = discover_levels(ctx, read, spot=ctx.quote().get("price"))
        fig = (price_figure(rows, ctx.ticker, timeframe, levels=chart_levels, studies=studies, kli_zones=kli_zones,
                            oscillator=oscillator, levels_by_close=levels_by_close, chart_type=chart_type,
                            five_minute_ema=completed_five_minute_ema(candles, ctx.session, ctx.now) if MTF in studies else None,
                            overlays=overlays and not daily, orders=marks, order_labels=labels, paper_positions=paper_positions or (),
                            quote=ctx.chart_quote if not daily else None, show_ema=show_ema) if rows else None)
        if not daily:
            chart_quote_caption(ctx)
        if fig is None:
            empty(feed, "Waiting for completed candles in this timeframe.")
        else:
            render_price_chart(fig, ctx.ticker, timeframe, preview=ctx.preview, provider=ctx.price_provider)
        with st.expander("Chart sources, studies and candle download"):
            if not daily:
                if ctx.paused or feed.error or feed_has_delay(feed):
                    st.caption("Timeframe trends unavailable · price feed paused, delayed or reporting an error.")
                else:
                    trends = trend_strip(candles, ctx.session, ctx.now)
                    st.markdown("**EMA trend**  " + "  ·  ".join(f"{m}m **{v}**" for m, v in trends))
            if chart_type == "Heikin-Ashi":
                st.caption("Heikin-Ashi candles show smoothed prices. Studies and trade checks use the underlying’s observed prices.")
            if ANCHOR in studies:
                if ctx.ticker in INDICES or not levels_by_close or next(reversed(levels_by_close.values()))[2] is None:
                    st.caption("Anchored VWAP unavailable at the latest minute · requires continuous regular-session share volume.")
                else:
                    st.caption("Anchored VWAP estimate · volume-weighted typical minute prices since the highest-volume minute observed so far.")
            if OPENING in studies and not any(v[0] is not None for v in levels_by_close.values()):
                st.caption("Opening range needs all 15 completed one-minute bars from the regular-session open.")
            if show_gamma and not daily and not ctx.expiry_waiting:
                st.caption(f"Gamma markers · {ctx.scope} · latest usable exposure snapshot. Brake may slow a move; "
                           "amplifier may extend it in either direction. See Dealer Positioning → Heat map for all levels.")
            if daily and feed.snapshot and feed.snapshot.meta.get("source") == "Schwab":
                last = time_or_none(rows[-1]["time_utc"]).date() if rows else "—"
                st.caption(f"Schwab {ctx.ticker} · latest completed daily candle {last}")
            elif using_webull or ctx.price_provider == "Schwab":
                close = read["minute_close"]
                st.caption(f"{ctx.price_provider} · latest completed minute {et_time(close)} · {age_text(quote_age(close, ctx.now))} old.")
            else:
                feed_stamp("bars", feed, ctx)
            if show_orders and not daily:
                st.caption(f"Orders · session {ctx.session} · {ctx.scope} · {compact(premium, currency=True)}+ · {len(marks)} matched prints")
                if not marks:
                    st.info("No large option prints match this chart and filter. Check the session, select All DTE, or lower Minimum premium in Price chart filters. The options feed may also be empty before the open.")
                feed_stamp("flow", prints_feed, ctx)
            if rows:
                csv_export(rows, ctx.title(f"{timeframe}_candles.csv"), "export_price_candles")
        return prints, prints_feed


def show_session_changes(ctx, read, prints, prints_feed, payload):
    session_key = (ctx.ticker, ctx.scope, ctx.preview, ctx.price_provider, ctx.session, ctx.paused)
    snap = {}
    # Compare only observations used by the board, keeping the expiry scope
    # separate from the independent nearest-expiration gamma chart.
    if payload["flow"]:
        snap["Net premium"] = (payload["flow"][-1]["time"], net_sum(payload["flow"], "net"), True)
    gamma_stamp = payload["health"]["gamma"]["time"]
    if gamma_stamp:
        for field_name, label in (("putWall", "Put wall"), ("flip", "Gamma flip"), ("callWall", "Call wall")):
            snap[label] = (gamma_stamp, payload[field_name], False)
        snap["Net GEX"] = (gamma_stamp, payload["gex"], True)
    iv_stamp = time_or_none(field(read["vol"].obj, "time", "updated_at"))
    if iv_stamp and iv_stamp <= ctx.now and payload["iv30"] is not None:
        snap["30D IV"] = (iv_stamp.isoformat(), payload["iv30"], False)
    state_key = "qd_last_observation"
    previous_key, prior, previous_changes = st.session_state.get(state_key, (None, {}, []))
    if session_key != previous_key:
        prior, previous_changes = {}, []
    changes = []
    for name, (stamp, value, dollars) in snap.items():
        old_stamp, old, _ = prior.get(name, (None, None, None))
        if old is not None and value is not None and stamp != old_stamp and value != old:
            change = (f"{(value - old) * 100:+.2f} pts" if name == "30D IV" else compact(value - old, currency=dollars, signed=True)
                      if dollars else f"{amount(old)} → {amount(value)}")
            changes.append(f"{name} {change}")
    bias = read["plan"]["bias"]
    if bias != "Waiting":
        previous_bias = prior.get("bias")
        if previous_bias and bias != previous_bias:
            changes.append(f"Bias {previous_bias} → {bias}")
        snap["bias"] = bias
    # Compare the same print filter only; toggling the filter should never count as new activity.
    if prints_feed.snapshot and not prints_feed.error and len(payload["prints"]) == len(prints):
        filter_key = (st.session_state.get(f"price_min_{ctx.ticker}"), st.session_state.get("price_order_type"))
        stamp = prints_feed.snapshot.received_at
        current_ids = {str(row["id"]) for row in prints if row.get("id") is not None}
        last_key, last_stamp, last_ids = prior.get("prints", (None, None, set()))
        if last_key == filter_key and stamp != last_stamp and last_ids is not None and current_ids - last_ids:
            changes.append(f"{len(current_ids - last_ids)} new large prints in view")
        snap["prints"] = (filter_key, stamp, current_ids)
    previous_changes = changes or previous_changes
    st.session_state[state_key] = (session_key, {**prior, **snap}, previous_changes)
    with st.container(border=True):
        if previous_changes:
            for change in previous_changes:
                st.write(change)
            st.caption("Compared with the previous observation for this ticker and expiry scope.")
        else:
            st.caption("Changes will appear here as new observations arrive on this page.")
    return previous_changes


def cvd_panel(ctx, candles, feed):
    from workspace_data import futures_delta, spy_delta

    with st.container(border=True):
        panel_header("Cumulative volume delta", "cvd", "overview_cvd", "Session volume delta")
        source, name = ctx.price_provider, ctx.ticker
        if ctx.ticker in INDICES:
            schwab_es = "ES · Charles Schwab"
            choices = [schwab_es, "SPY", "ES", "MES", "Off"] if ctx.ticker == "SPX" else ["Off", "SPY"]
            proxy = st.selectbox("Volume comparison", choices, key=f"cvd_proxy_{ctx.ticker}",
                                 format_func=lambda value: f"{value} · Webull" if value in ("ES", "MES") else value)
            if proxy == "Off":
                st.caption(f"{ctx.ticker} has no traded share volume. Choose a separate comparison above.")
                return
            if proxy == schwab_es:
                if ctx.preview or not ctx.schwab_store:
                    st.caption("Schwab ES volume delta requires a configured live Schwab feed.")
                    return futures_delta(ctx, "ES", source="Schwab")
                from schwab_futures import fetch_context
                target = ctx.now.replace(second=0, microsecond=0)
                sampled = fetch_context(ctx, target, include_history=True)
                es = (sampled or {}).get("legs", {}).get("ES")
                if not es:
                    st.caption("Waiting for a completed ES minute with fresh Schwab trades and usable coverage.")
                    return futures_delta(ctx, "ES", source="Schwab")
                plot(cvd_figure(es["history"], unit="sampled contracts"), "overview_schwab_es_cvd")
                st.caption(f"Schwab {es['contract']} · Estimated CVD from sampled trades · "
                           f"{es['coverage']:.0%} classified volume in measured intervals · {et_time(es['time'])}")
                return futures_delta(ctx, "ES", source="Schwab", leg=es)
            if proxy in ("ES", "MES"):
                if not ctx.webull_store:
                    st.caption("Webull futures data is needed for this view.")
                    return futures_delta(ctx, proxy, source="Webull")
                futures = ctx.webull_store.futures_activity(proxy, ctx.now, ctx.session, paused=ctx.paused)
                points = futures.obj.get("points", [])
                contract = futures.obj.get("contract", proxy)
                render_chart(futures_activity_figure(points, contract), "futures_activity", futures,
                             "Waiting for completed futures candles.")
                if points:
                    st.caption(f"Webull {contract} · Contract volume through {et_time(points[-1]['time'])}. "
                               "Compare volume and the slope of CVD with SPX price.")
                    if not any(p["cvd"] is not None for p in points):
                        st.caption("Footprint CVD unavailable. It requires buy and sell contract totals from Webull.")
                return futures_delta(ctx, proxy, source="Webull", feed=futures)
            candles, feed = ctx.history(symbol="SPY")
            source = (feed.snapshot.meta.get("source") if feed.snapshot else None) or ("Preview" if ctx.preview else "Broker")
            name = "SPY"
        points = share_cvd(candles, ctx.session)
        if points:
            plot(cvd_figure(points), "underlying_cvd")
            opened, closed = rth_bounds(ctx.session)
            expected = int((min(closed, ctx.now) - opened).total_seconds() // 60)
            st.caption(f"{name} · {source} · {len(points)} of {expected} closed minutes · as of {et_time(points[-1]['time'])}")
            if len(points) < expected:
                st.caption("The total covers the available minutes. Some minutes are missing or still arriving.")
        else:
            empty(feed, "Share volume is unavailable for this ticker and session.")
        if source == "Tradytics":
            feed_stamp("bars", feed, ctx)
        if name != ctx.ticker:
            return spy_delta(ctx, candles, feed, source)


def overview(ctx):
    from market_board import render_market_board
    from workspace_data import workspace_payload

    read = read_workspace(ctx)
    decision, iv = dashboard_decision(ctx, read)
    quote = ctx.quote()
    flow = read["flow"]
    gamma, vol = read["gamma"], read["vol"]
    spot, change = positive(quote.get("price")), numeric(quote.get("change_pct"))
    net = net_sum(flow.rows, "net_premium_usd")

    # Reserve the top slot. The full studies supply the same snapshots to
    # the compact grid, including the separate nearest expiry and CVD proxy.
    board = st.container(key="qd_workspace_slot")
    with st.container(horizontal=True, gap="small"):
        nav_button("Open Trade Plan", "Trade Plan", "overview_open_plan")
        nav_button("Open Movement Intelligence", "Movement Detector", "overview_open_movement")
    with st.expander("Advanced chart & filters", expanded=False, key="overview_price_study"):
        prints, prints_feed = price_panel(ctx, read)
    with st.expander("Gamma & levels", expanded=True, key="overview_gamma_study"):
        nearest = overview_gamma(ctx, read, spot)
        with st.container(border=True):
            st.subheader("Dealer levels")
            if read.get("gamma_issue"):
                st.caption(f'Dealer levels unavailable · {read["gamma_issue"]}')
            elif session_state(ctx.now)["status"] != "OPEN":
                st.caption(f"Historical dealer levels · {ctx.session}")
            level_list(gamma, spot)
            feed_stamp("exposure", read["gamma_feed"], ctx)
    with st.expander("Options flow", expanded=True, key="overview_flow_study"):
        panel_header("Cumulative flow & momentum", "net_flow", "overview_momentum", ctx.scope)
        render_chart(flow_desk_figure(flow.rows, "5m"), "overview_flow_chart", flow)
        feed_stamp("timeline", flow, ctx)
        with st.container(border=True):
            panel_header("Session net flow", "net_flow", "overview_flow", "Cumulative directional premium")
            render_chart(flow_figure(flow.rows, compact=True), "overview_flow_spark", flow)
            feed_stamp("timeline", flow, ctx)
    with st.expander("Volume delta", expanded=True, key="overview_delta_study"):
        delta = cvd_panel(ctx, read["candles"], read["bars"])
    payload = workspace_payload(
        ctx, read, decision, prints, prints_feed, nearest=nearest, delta=delta,
        premium=st.session_state.get(f"price_min_{ctx.ticker}"),
        order_type=st.session_state.get("price_order_type"),
        orders_enabled=st.session_state.get("price_show_orders", True),
    )
    with st.expander("Session changes", expanded=True, key="overview_changes_study"):
        payload["changes"] = show_session_changes(ctx, read, prints, prints_feed, payload)
    with board:
        render_market_board(payload)

    with st.expander("Decision details", key="overview_decision_detail"):
        summary = payload["decision"]
        status = summary["status"]
        stance = "long" if status == "ENTER LONG" else "short" if status == "ENTER SHORT" else ""
        st.markdown(
            f'<section class="qd-command"><div class="qd-command-head"><div>'
            f'<h2>{esc(summary["setup"])}</h2><p>{esc(summary["reason"])}</p></div>'
            f'<strong class="qd-status {stance}">{esc(status)}</strong></div>'
            f'<div class="qd-timeframes"><span>Movement <b>{esc(summary["movement"])}</b></span>'
            f'<span>Volatility regime <b>{esc(summary["regime"])}</b></span></div></section>',
            unsafe_allow_html=True)
    with st.expander("Entry evidence and risk details", key="overview_entry_detail", on_change="rerun") as detail:
        if detail.open:
            command_panel(ctx, decision, iv, read["candles"], key="overview")
    with st.expander("Market internals", key="overview_market_detail", on_change="rerun") as detail:
        if detail.open:
            kpis([metric("Underlying", amount(spot), f"{signed_pct(change)} · {ctx.price_provider}", change),
                  metric("5m EMA 9/21", {1: "Up", -1: "Down", 0: "Neutral"}[decision["direction"]], "Completed price trend"),
                  metric("Net GEX", compact(gamma.get("total"), currency=True, signed=True), "$ per 1% move", gamma.get("total")),
                  metric("Options net flow", compact(net, currency=True, signed=True), "Completed intervals", net),
                  metric("IV rank", ratio_pct(vol.obj.get("iv_rank")), f"30D ATM IV {ratio_pct(vol.obj.get('atm_iv_30d'))}")])


def overview_gamma(ctx, read, spot):
    # Independently request 0DTE; fall forward only when the current expiry
    # has no usable, fresh gamma data. Do not alter the workspace DTE setting.
    with st.container(border=True):
        panel_header("Nearest-expiry gamma exposure by strike", "gamma", "overview_0dte_gex",
                     f"{ctx.ticker} · 0DTE preferred · Net GEX")
        selected = None
        from contract_sources import contract_expirations
        from terminal_data import listed_dtes
        listing = contract_expirations(ctx)
        dtes = listed_dtes(listing, ctx.session) if first_listed_dte(listing, ctx.ticker, ctx.session, ctx.now) is not None else []
        for dte in dtes[:3]:
            requested_expiry = expiration_date(ctx.session, dte)
            candidate_feed = ctx.get("exposure", symbol=ctx.ticker, greek="gamma",
                                     by="strike", expiry=requested_expiry)
            candidate, _ = validate_exposure(ctx, "gamma", requested_expiry, candidate_feed, display=True)
            rows = candidate.get("rows", [])
            usable = [r for r in (rows or []) if isinstance(r, dict)
                      and numeric(r.get("strike")) is not None and numeric(r.get("net")) is not None]
            # A fetch in progress is not evidence that 0DTE is absent. Allow
            # the preferred request to finish before labeling a later expiry.
            if candidate_feed.loading and not candidate_feed.snapshot:
                break
            if usable:
                selected = (dte, requested_expiry, candidate_feed, candidate, usable)
                break
        if selected:
            dte, selected_expiry, zero_feed, zero, zero_rows = selected
            if session_state(ctx.now)["status"] == "OPEN":
                st.caption(f"Showing {dte}DTE · expiration {selected_expiry} · "
                           + ("0DTE available" if dte == 0 else "0DTE unavailable · nearest valid expiration"))
            else:
                st.caption(f"Historical gamma · {ctx.session} · {dte}DTE · expiration {selected_expiry}")
            chart = exposure_figure(zero_rows, "strike", display_exposure_unit(zero), spot,
                                    positive((zero.get("levels") or {}).get("flip")), split=False,
                                    focus_radius_pct=0.006)
            render_chart(chart, "overview_0dte_gex_chart", zero_feed)
            st.caption("Nearby strikes around spot (±0.6%). Net gamma exposure is a provider model estimate, "
                       "not observed dealer inventory. Open Dealer Positioning for the wider view.")
            feed_stamp("exposure", zero_feed, ctx)
            return dte, selected_expiry, zero_feed
        else:
            st.info("No fresh gamma exposure found for 0DTE or the next seven calendar days.")


def tape_table(rows, threshold=None):
    recent = defaultdict(deque)
    result = []
    for row in rows:
        key = (row.get("contract"), row["side_label"])
        prior = recent[key]
        stamp = row["stamp"]
        while prior and stamp - prior[0] > timedelta(minutes=15):
            prior.popleft()
        checks = (row.get("side_checked") is True and row["side_label"] in ("Bought", "Sold"),
                  row.get("condition") not in ("spread", "complex"), bool(prior),
                  threshold is not None and row["premium_usd"] >= 2 * threshold)
        result.append({
            "Time (ET)": et_time(stamp, short=True), "Ticker": row.get("symbol"), "Type": row.get("type"),
            "Strike": numeric(row.get("strike")), "Expiry": row.get("expiry"), "DTE": numeric(row.get("dte")),
            "Side": row["side_label"], "Side check": "Checked" if row.get("side_checked") is True else "Pending",
            "Kind": row.get("kind"), "Premium": row["premium_usd"], "Size": numeric(row.get("size")),
            "Similar prints in prior 15m": len(prior) if key[0] else None,
            **({"Review points": sum(weight for condition, weight in zip(checks, (35, 25, 20, 20)) if condition)}
               if threshold is not None else {}),
            "Condition": row.get("condition"), "Opening flag": row.get("opening"),
        })
        if key[0]:
            prior.append(stamp)
    return list(reversed(result))


def contract_volume_delta(prints):
    groups = {}
    for row in prints:
        size = positive(row.get("size"))
        side = {"Bought": 1, "Sold": -1}.get(row["side_label"])
        if size is None or side is None or row.get("side_checked") is not True:
            continue
        stamp = row["stamp"].replace(second=0, microsecond=0) + MINUTE
        groups[stamp] = groups.get(stamp, 0) + side * size
    total = 0
    points = []
    for stamp, delta in sorted(groups.items()):
        total += delta
        points.append({"time": stamp.isoformat(), "delta": delta, "cvd": total})
    return points


def premium_sample(orders, day):
    opened, closed = rth_bounds(day)
    rows = {}
    for order in orders:
        if (not opened <= order["stamp"] < closed or order.get("side_checked") is not True or
                order.get("condition") in ("spread", "complex") or not order["directional"]):
            continue
        stamp = order["stamp"].replace(second=0, microsecond=0)
        row = rows.setdefault(stamp, {"time": stamp.isoformat(), "bullish": 0, "bearish": 0})
        row["bullish" if order["directional"] > 0 else "bearish"] += order["premium_usd"]
    bullish = bearish = 0
    for stamp in sorted(rows):
        row = rows[stamp]
        bullish += row["bullish"]
        bearish += row["bearish"]
        row.update(bullish=bullish, bearish=-bearish, net=bullish - bearish)
    return sorted(rows.values(), key=lambda row: row["time"])


def options_flow(ctx):
    a, b, c = st.columns([1, 1, 1])
    market = a.selectbox("Flow universe", [ctx.ticker, "Market · single-stock net flow"], key="flow_universe") != ctx.ticker
    interval = b.selectbox("Aggregation", ["1m", "5m", "15m", "1h"], index=1, key="flow_interval")
    day = c.date_input("Session (blank = latest)", value=None, max_value=ctx.session, key="flow_date")
    if day and not rth_bounds(day):
        st.info("Choose a regular market session.")
        return
    tape_day = day or ctx.session
    expiry = expiration_date(tape_day, ctx.dte)
    scope = f"{ctx.dte} DTE · {expiry}" if expiry else "All DTE"
    timeline = ctx.timeline(interval=interval, session=day, market=market)
    rows = timeline.rows
    totals = [net_sum(rows, key) for key in ("net_premium_usd", "call_premium_usd", "put_premium_usd", "prints")]
    kpis([metric(label, compact(total, currency=True, signed=True), "Loaded session intervals", total)
          for label, total in zip(("Directional net", "Net calls", "Net puts"), totals)] +
         [metric("Net options delta", compact(net_sum(rows, "net_delta_usd"), currency=True, signed=True), "Stock-equivalent dollars"),
          metric("Print count", amount(totals[-1], 0), "Provider aggregate")], small=True)
    with st.container(border=True):
        panel_header("Cumulative flow & momentum", "net_flow", "flow_timeline",
                     f"{scope} · {'market-wide single stocks with SPY price' if market else ctx.ticker}")
        components = st.toggle("Show net calls and net puts", value=True, key="flow_components")
        render_chart(flow_desk_figure(rows, interval, components=components), "full_flow_timeline", timeline,
                     "No completed intervals are available for this session and expiry.")
        if timeline.snapshot and ctx.dte and timeline.snapshot.meta.get("source_intervals", 0) > len(rows):
            st.caption("Only intervals present in both DTE totals are shown. The cumulative line covers that matched sample.")
        feed_stamp("timeline", timeline, ctx)
        csv_export(rows, ctx.title("net_flow.csv"), "export_net_flow")
    with st.container(border=True):
        panel_header(f"{ctx.ticker} flow bubbles", "bubbles", "flow_bubbles", f"Large executed options trades · {scope}")
        x, y, z, w = st.columns(4)
        min_premium = x.number_input("Minimum premium ($)", min_value=25_000, max_value=100_000_000,
                                     value=default_premium(ctx.ticker), step=25_000, key=f"flow_min_{ctx.ticker}")
        option_type = y.selectbox("Contract", ["All", "Call", "Put"], key="flow_type")
        kind = z.selectbox("Print kind", ["All", "Sweep", "Block", "Split", "Single"], key="flow_kind")
        side = w.selectbox("Inferred side", ["All", "Bought", "Sold", "Mid", "At or above ask"], key="flow_side")
        a, b, c = st.columns(3)
        opening = a.toggle("Opening-size flag only", key="flow_opening")
        window = b.selectbox("Tape window", ["Full session", "Last 60m", "Last 30m"], key="flow_window")
        rank = c.selectbox("Bubble density", ["Largest 45", "Top 2% of loaded prints"], key="bubble_rank")
        orders, tape = ctx.tape(session=day, min_premium=min_premium, limit=500,
                                type=None if option_type == "All" else option_type.lower(),
                                kind=None if kind == "All" else kind.lower(), opening=True if opening else None,
                                side="bought" if side == "At or above ask" else None if side == "All" else side.lower())
        if side == "At or above ask":
            orders = [row for row in orders if (numeric(row.get("aggression")) or 0) >= 2]
        if window != "Full session":
            _, close = rth_bounds(tape_day)
            cutoff = min(close, ctx.now) - timedelta(minutes=60 if window == "Last 60m" else 30)
            orders = [row for row in orders if row["stamp"] >= cutoff]
        candles, bar_feed = ctx.history(session=day)
        bars = candles_on(candles, tape_day)
        count = max(1, (len(orders) + 49) // 50) if rank == "Top 2% of loaded prints" else 45
        marks = mark_orders(orders, bars, count)
        render_chart(bubble_figure(bars, marks, ctx.ticker), "option_bubble_chart", bar_feed,
                     "Waiting for completed underlying price candles for this session.")
        st.caption(f"{len(marks)} bubbles from {len(orders)} loaded prints · size by premium · filled bought, hollow sold · C / P is the contract type")
        if not marks:
            st.info(f"No bubbles matched session {tape_day} and {scope}. Try All DTE, reduce Minimum premium, set Tape window to Full session, and clear the other filters. If the tape is empty, check Data Health for options access.")
        if tape.snapshot and (tape.snapshot.cursor or len(tape.rows) >= 500):
            st.caption("The tape is a recent sample. Earlier matching prints may exist.")
        feed_stamp("flow", tape, ctx)
    with st.container(border=True):
        panel_header("Executed order tape", "tape", "flow_tape", f"{ctx.ticker} · latest matching prints")
        display = tape_table(orders, min_premium)
        if display:
            table(display, height=365, config={"Premium": st.column_config.NumberColumn(format="dollar")})
        else:
            empty(tape, "No options prints match these filters.")
        csv_export(display, ctx.title("options_tape.csv"), "export_options_tape")
        with st.expander("How the review points work"):
            st.write("Trades get 35 points for a checked buy or sell side and 25 if Tradytics did not flag a spread or complex trade. An earlier matching trade adds 20. Premium at twice your filter adds 20.")
        if st.toggle("Show directional premium for this tape", value=not rows, key="tape_directional_premium"):
            sample = premium_sample(orders, tape_day)
            points = [{**row, "time_et": utc(row["time"]).astimezone(ET).replace(tzinfo=None)} for row in sample]
            panel_header("Directional premium in this tape", "net_flow", "sample_premium", "Loaded prints with checked sides · chart filters apply")
            render_chart(series_figure(points, "time_et", [("Bullish premium", "bullish", TEAL, 1),
                         ("Bearish premium", "bearish", RED, 1), ("Net", "net", BLUE, 1)], x_time=True, y_format="~s"),
                         "options_premium_sample", tape)
        if st.toggle("Show contract-volume delta", key="flow_contract_cvd"):
            points = contract_volume_delta(orders)
            panel_header("Contract-volume delta", "contract_cvd", "options_cvd", "Bought minus sold contracts · loaded sample")
            render_chart(cvd_figure(points, unit="contracts"), "options_contract_cvd", tape,
                         "Waiting for prints with a checked buy or sell side.")


def chain_panel(ctx):
    with st.container(border=True):
        panel_header("Option chain", "chain", "chain", "Bid and ask with the age of each contract quote.")
        if not ctx.preview and not ctx.expiry:
            st.caption("Choose an exact expiration in the sidebar for broker quotes.")
            return
        if not ctx.preview and not (ctx.has_webull_options or ctx.schwab_store):
            st.caption("Connect Webull or Schwab to view exact-expiry option quotes.")
            return
        right = st.segmented_control("Contract type", ["Call", "Put"], default="Call", key="chain_side") or "Call"
        if ctx.preview:
            chain, source = ctx.option_chain(ctx.expiry, right=right.lower())
        else:
            from contract_sources import contract_chain
            chain, source = contract_chain(ctx, ctx.expiry, right.lower(), browse=True)
        display = [{"Contract": row.get("contract"), "Type": row.get("type"), "Expiry": row.get("expiry"), "Strike": numeric(row.get("strike")),
                    "Bid": numeric(row.get("bid")), "Ask": numeric(row.get("ask")), "Spread": ratio_pct(spread_fraction(row)),
                    "Bid size": numeric(row.get("bid_size")), "Ask size": numeric(row.get("ask_size")),
                    "Quote age": age_text(quote_age(row.get("updated_at"), ctx.now)),
                    "Status": quote_status(row, chain, ctx.now, max_age=ctx.option_max_age, paused=ctx.paused),
                    "Volume": numeric(row.get("volume")),
                    "OI": numeric(row.get("open_interest")), "IV": ratio_pct(row.get("iv")), "Delta": numeric(row.get("delta")),
                    "Gamma": numeric(row.get("gamma")), "Vega": numeric(row.get("vega")), "Theta": numeric(row.get("theta")),
                    "Quote (ET)": et_time(row.get("updated_at"))}
                   for row in option_rows(chain, ctx.ticker, ctx.expiry) if row.get("type") == right.lower()]
        if source == "Webull":
            root = chain.snapshot.meta.get("root") if chain.snapshot else "SPXW" if ctx.ticker == "SPX" else ctx.ticker
            st.caption(f"Webull · {root} · {ctx.expiry} · up to 20 near-spot contracts.")
        else:
            st.caption(f"{source} · {ctx.expiry or 'all preview expirations'}")
        if display:
            table(display, height=440)
            csv_export(display, ctx.title("option_chain.csv"), "export_chain")
        else:
            empty(chain, "No contracts match the selected window.")
        feed_stamp("chain", chain, ctx, source=source)


def comparison_panel(ctx, greek, feed):
    obj, issue = validate_exposure(ctx, greek, ctx.expiry, feed, display=True)
    chain, _ = ctx.option_chain(ctx.expiry, provider="Webull") if ctx.has_webull_options and ctx.expiry else (Feed(), None)
    webull_exp = sample_exposure(chain, ctx.ticker, ctx.expiry, positive(ctx.quote().get("price")), ctx.now,
                                 ctx.webull_store.settings, paused=ctx.paused) if chain.snapshot else {}
    coverage = webull_exp.get("coverage") or {}
    field_name, local_unit = {
        "gamma": ("net_gex_usd_per_1pct", "$ per 1% spot move"),
        "delta": ("net_delta_proxy_shares", "shares"),
        "vanna": ("net_vex_delta_shares_per_vol_point", "shares per IV point"),
        "charm": ("net_charm_delta_shares_per_day", "shares per day"),
    }[greek]
    with st.container(border=True):
        panel_header("Source comparison", "compare", "compare", "Each source keeps its own model scope and units")
        webull_scope = (f"{coverage['root']} · {coverage['expiry']} · {coverage['contracts_modeled']} contracts · "
                        f"strikes {amount(coverage['lowest_strike'])}–{amount(coverage['highest_strike'])}") if coverage else "—"
        dealer_stamp = status("exposure", feed, ctx.now, ctx.ticker, preview=ctx.preview, paused=ctx.paused)
        rows = [{"Source": "Illustrative data" if ctx.preview else "Tradytics", "Exposure": compact(obj.get("total"), signed=True),
                 "Unit": display_exposure_unit(obj), "Scope": ctx.scope, "As of": dealer_stamp[1], "Status": issue or dealer_stamp[0]},
                {"Source": "Webull sample model", "Exposure": compact(webull_exp.get(field_name), signed=True), "Unit": local_unit,
                 "Scope": webull_scope if coverage else "—", "As of": et_time(coverage.get("oldest_option_quote_utc")),
                 "Status": "FRESH SAMPLE" if webull_exp else "UNAVAILABLE"}]
        table(rows, height=143)
        if not webull_exp:
            st.caption(str(chain.error or ("Choose an exact expiration and configure Webull OpenAPI for this comparison."
                       if not ctx.expiry or not ctx.has_webull_options else
                       "Waiting for enough fresh calls and puts with IV and open interest across spot.")))
        st.caption("Webull totals cover the quoted strike sample. Tradytics totals cover its selected expiry scope. Both use modeled exposure and Webull’s open interest timestamp is unavailable.")
    if webull_exp.get("by_strike"):
        with st.container(border=True):
            panel_header(f"Webull modeled {greek.title()} by strike", "compare", "webull_profile", local_unit)
            exposure_key = {"gamma": "gex", "vanna": "vex", "charm": "charm", "delta": "delta"}[greek]
            strikes = [{"strike": row.get("strike"), "net": row.get(exposure_key)} for row in webull_exp["by_strike"]]
            render_chart(exposure_figure(strikes, "strike", local_unit, positive(webull_exp.get("spot")),
                                         positive(webull_exp.get("nearest_gamma_flip")) if greek == "gamma" else None),
                         "webull_profile_chart")


def positioning(ctx):
    view = st.segmented_control("Positioning view", ["Hedge context", "Heat map", "Exposure", "Option chain", "Compare sources"], default="Hedge context",
                                key="positioning_view", label_visibility="collapsed") or "Hedge context"
    if view == "Heat map":
        heatmap_view(ctx)
        return
    if view == "Option chain":
        chain_panel(ctx)
        return
    if view == "Hedge context":
        dealer_center(ctx)
        return
    left, middle = st.columns([1.5, 1])
    greek = (left.segmented_control("Greek", ["Gamma", "Vanna", "Charm", "Delta"], default="Gamma", key="positioning_greek") or "Gamma").lower()
    if view == "Compare sources":
        comparison_panel(ctx, greek, ctx.exposure(greek))
        return
    by = middle.selectbox("Group by", ["Strike", "Expiry"], key="positioning_by").lower()
    feed = ctx.exposure(greek, by=by)
    obj, issue = validate_exposure(ctx, greek, ctx.expiry, feed, by=by, display=True)
    if issue:
        st.caption(f"Exposure unavailable · {issue}")
    elif session_state(ctx.now)["status"] != "OPEN":
        st.caption(f"Historical exposure · {ctx.session}")
    level_feed = feed if greek == "gamma" and by == "strike" else ctx.exposure("gamma")
    level_obj, _ = validate_exposure(ctx, "gamma", ctx.expiry, level_feed, display=True)
    levels = option_levels(level_obj)
    spot = positive(obj.get("spot")) or positive(ctx.quote().get("price"))
    scope = ctx.scope
    unit = display_exposure_unit(obj)
    kpis([metric("Net " + greek, compact(obj.get("total"), signed=True), unit, obj.get("total")),
          metric("Model spot", amount(spot), scope),
          metric("Gamma flip", amount(levels.get("flip")), "Same expiry scope"),
          metric("Max pain", amount(levels.get("max_pain")), "Provider expiry reference")], small=True)
    a, b = st.columns([2.7, 1], gap="medium")
    with a.container(border=True):
        panel_header(f"{greek.title()} by {by}", greek, "exposure_profile", f"{scope} · {unit}")
        c, d = st.columns(2)
        near = c.toggle("Focus near spot (±3%)", value=True, disabled=by != "strike", key="exposure_near")
        split = d.toggle("Call / put components", value=False, disabled=greek in ("vanna", "charm"), key="exposure_split")
        rows = feed.rows if obj else []
        if near and by == "strike" and spot:
            rows = [row for row in rows if (strike := positive(row.get("strike"))) and abs(strike / spot - 1) <= .03]
        render_chart(exposure_figure(rows, by, unit, spot, positive(levels.get("flip")) if greek == "gamma" else None,
                                     split=split and greek not in ("vanna", "charm")), "positioning_profile_chart", feed)
        feed_stamp("exposure", feed, ctx)
        csv_export(rows, ctx.title(f"{greek}_by_{by}.csv"), "export_exposure")
    with b.container(border=True):
        panel_header("Key levels", "levels", "positioning_levels", scope)
        level_list(level_obj, spot)
        feed_stamp("exposure", level_feed, ctx)
        if obj.get("model"):
            st.caption(str(obj["model"])[:280])
        total = numeric(obj.get("total"))
        if greek == "vanna" and total is not None:
            st.markdown("**Local IV scenario**")
            st.caption(f"+1 IV point: {compact(total, signed=True)} · −1 IV point: {compact(-total, signed=True)} ({unit}).")
        elif greek == "charm" and total is not None:
            st.markdown("**Local time sensitivity**")
            st.caption(f"{compact(total, signed=True)} shares/day at this snapshot. Sensitivity changes as expiry approaches.")


def volatility_page(ctx):
    candles, bar_feed = ctx.history()
    regime = realized_regime(chart_buckets(candles, 5))
    vol = ctx.get("volatility", symbol=ctx.ticker)
    iv_center(ctx, vol, regime, positive(ctx.quote().get("price")))
    with st.expander("Advanced Analysis", on_change="rerun", key="qd25_iv_advanced") as advanced:
        if advanced.open:
            detailed_volatility(ctx, candles, bar_feed, regime, vol)


def detailed_volatility(ctx, candles, bar_feed, regime, vol):
    with st.container(border=True):
        panel_header("Volatility regime", "regime", "market_regime", "Recent completed 5-minute price bars")
        rv = numeric(regime.get("realized_vol_annual_pct"))
        volume = numeric(regime.get("volume_ratio"))
        kpis([metric("Regime", regime["label"]),
              metric("Recent volatility", f"{rv:.1f}%" if rv is not None else "—", "Annualized from recent 5m bars"),
              metric("Range width rank", amount(regime.get("bb_width_percentile"), 0), "0–100 relative to recent widths"),
              metric("5m relative volume", f"{volume:.2f}×" if volume is not None else "—", "Versus prior 20 five-minute bars")], small=True)
        if ctx.price_provider == "Tradytics":
            feed_stamp("bars", bar_feed, ctx)
        st.caption(f"Last completed 5m bar started {et_time(regime.get('last_closed_candle_utc'))}")
        window = session_window(candles, ctx.now, ctx.session)
        typical = window["typical_move"]
        if typical is not None:
            st.caption(f"{window['phase']} · median absolute 30m move at this time {typical:.2%} · {window['sample']} prior sessions")
    obj = vol.obj
    move = obj.get("expected_move") if isinstance(obj.get("expected_move"), dict) else {}
    move_amount = numeric(move.get("move_usd"))
    kpis([metric("30D ATM IV", ratio_pct(obj.get("atm_iv_30d")), "Annualized"),
          metric("IV rank", ratio_pct(obj.get("iv_rank")), f"Percentile {ratio_pct(obj.get('iv_percentile'))}"),
          metric("Realized vol", ratio_pct(obj.get("realized_vol_20d")), "20-session close-to-close"),
          metric("Expected move", f"±{amount(move_amount)}" if move_amount is not None else "—", f"Expiry {move.get('expiry', '—')}")], small=True)
    left, right = st.columns(2, gap="medium")
    with left.container(border=True):
        panel_header("ATM term structure", "volatility", "iv_term", "Implied volatility by expiry")
        render_chart(series_figure(obj.get("term") or [], "expiry", [("ATM IV", "atm_iv", TEAL, 100)], ticksuffix="%"), "iv_term_chart", vol)
        feed_stamp("volatility", vol, ctx)
    with right.container(border=True):
        panel_header("25-delta skew", "volatility", "iv_skew", "Put IV and call IV at matched absolute delta")
        render_chart(series_figure(obj.get("skew") or [], "expiry",
                                   [("Put IV", "put_25d_iv", RED, 100), ("Call IV", "call_25d_iv", TEAL, 100)], ticksuffix="%"), "iv_skew_chart", vol)
        feed_stamp("volatility", vol, ctx)
    with st.container(border=True):
        panel_header("IV against realized volatility", "volatility", "iv_history", "Daily history · last 90 calendar days")
        history = ctx.get("volatility_history", symbol=ctx.ticker, **{"from": str(ctx.day-timedelta(days=90))})
        render_chart(series_figure(history.rows, "date", [("30D ATM IV", "atm_iv_30d", TEAL, 100),
            ("20D realized", "realized_vol_20d", BLUE, 100)], ticksuffix="%"), "iv_history_chart", history)
        feed_stamp("volatility_history", history, ctx)
    with st.container(border=True):
        breadth = ctx.get("breadth")
        panel_header("Market participation", "breadth", "regime_breadth", "Liquid US stocks")
        kpis([metric("Advancing", amount(breadth.obj.get("up"), 0)), metric("Declining", amount(breadth.obj.get("down"), 0)),
              metric("Equal-weight S&P 500", signed_pct(breadth.obj.get("equal_weight_change_pct"))),
              metric("Cap-weight S&P 500", signed_pct(breadth.obj.get("cap_weight_change_pct")))], small=True)
        feed_stamp("breadth", breadth, ctx)


def dark_pool(ctx):
    if ctx.ticker in INDICES:
        st.info(f"{ctx.ticker} is an index and has no off-exchange share prints. Open an ETF such as SPY or QQQ to see its own levels.")
        return
    a, b = st.columns(2)
    window = a.selectbox("Level lookback (sessions)", [1, 5, 10, 20], index=1, key="dark_window")
    min_notional = b.number_input("Minimum print notional ($)", min_value=250000, max_value=2_000_000_000, value=1_000_000,
                                  step=250000, key="dark_notional")
    levels = ctx.get("dark_levels", symbol=ctx.ticker, window=window, limit=30)
    blocks = ctx.dark_flow(min_notional)
    left, right = st.columns([1, 1.6], gap="medium")
    with left.container(border=True):
        panel_header("Dark-pool price levels", "dark", "dark_levels", f"Top notional bins · {window} sessions")
        render_chart(dark_figure(levels.rows), "dark_price_profile", levels)
        feed_stamp("dark_levels", levels, ctx)
    with right.container(border=True):
        panel_header("Off-exchange block flow", "dark", "dark_flow", f"{ctx.session} · completed 5-minute intervals")
        st.caption("Net flow estimates buying minus selling from reported blocks. Individual prices and sizes are unavailable.")
        display = [{"Start (ET)": et_time(row["time"]), "Blocks": row["dark_prints"],
                    "Notional": row["dark_notional_usd"], "Inferred net": row["net_notional_usd"]}
                   for row in reversed(blocks.rows)]
        if display:
            table(display, height=372, config={key: st.column_config.NumberColumn(format="dollar")
                                              for key in ("Notional", "Inferred net")})
            csv_export(display, ctx.title("dark_pool_flow.csv"), "export_dark")
        else:
            empty(blocks, "No completed off-exchange block intervals match this symbol and threshold.")
        feed_stamp("dark_flow", blocks, ctx)


def signals_page(ctx):
    a, b, c = st.columns(3)
    source = a.selectbox("Pattern", ["All patterns", *SIGNAL_PATTERNS], key="signals_source")
    state = b.selectbox("Contract status", ["Any", "Open", "Settled"], key="signals_status")
    session = c.date_input("Fired on (empty = latest)", value=None, max_value=ctx.day, key="signal_date")
    result = ctx.get("signals", symbol=ctx.ticker, source=None if source == "All patterns" else source,
                     status=None if state == "Any" else state.lower(), date=str(session) if session else None, limit=100)
    rows = filter_expiration(same_ticker(result.rows, ctx.ticker), session or ctx.session, ctx.dte)
    with st.container(border=True):
        panel_header("Pattern signals", "signals", "signals_list", f"{ctx.ticker} · filter applied to the loaded provider alerts")
        display = [{"Fired (ET)": et_time(row.get("fired_at")), "Pattern": field(row, "pattern", "source"), "Contract": row.get("contract"),
                    "Strike": numeric(row.get("strike")), "Expiry": row.get("expiry"), "Ask entry": numeric(row.get("ask")),
                    "Mark / settlement return": ratio_pct(row.get("return")), "Status": row.get("status"), "Premium": numeric(row.get("premium_usd"))}
                   for row in rows]
        if display:
            table(display, config={"Premium": st.column_config.NumberColumn(format="dollar")})
        else:
            empty(result, "No signals match this ticker, session and pattern.")
        feed_stamp("signals", result, ctx)
        csv_export(display, ctx.title("signals.csv"), "export_signals")
        ids = {str(row["id"]): row for row in rows if str(row.get("id")).isdecimal()}
        if ids:
            selected = st.selectbox("Inspect a signal", ["", *ids], key="selected_signal",
                                    format_func=lambda sid: (f"{field(ids[sid], 'pattern', 'source')} · {ids[sid].get('contract')} · {et_time(ids[sid].get('fired_at'), short=True)}" if sid else "Choose a signal"))
            if selected:
                detail = ctx.get("signal", id=int(selected))
                obj = detail.obj if detail.obj.get("symbol") in (ctx.ticker, None) else {}
                if obj:
                    st.write(str(obj.get("title") or "Signal detail")[:300])
                    st.text(str(obj.get("body") or "")[:3000])
                    marks = [{"time_et": ts.astimezone(ET).replace(tzinfo=None), "value": row.get("value")}
                             for row in obj.get("marks") or [] if (ts := time_or_none(row.get("time")))]
                    panel_header("Contract marks", "signals", "signal_marks", "Provider mid marks, then settlement")
                    render_chart(series_figure(marks, "time_et", [("Contract mark", "value", TEAL, 1)], x_time=True), "signal_marks_chart",
                                 detail, "This signal has no marks yet.")
                    if isinstance(obj.get("prints"), list):
                        panel_header("Supporting prints", "tape", "signal_prints")
                        table(tape_table(order_rows(obj["prints"], ctx.ticker, ctx.now)), height=220)
                else:
                    empty(detail)
    with st.container(border=True):
        panel_header("Pattern performance", "performance", "signal_performance", "Provider universe · grouped by pattern across tickers")
        left, right = st.columns(2)
        window = left.segmented_control("Lookback", ["7d", "30d", "90d", "all"], default="30d", key="signal_window") or "30d"
        settled = right.toggle("Settled only", value=True, key="signal_settled")
        perf = ctx.get("performance", window=window, status="settled" if settled else None,
                       source=None if source == "All patterns" else source)
        display = [{"Pattern": field(row, "pattern", "source"), "Signals": numeric(row.get("signals")), "Settled": numeric(row.get("settled")),
                    "Win rate": ratio_pct(row.get("win_rate")), "Average": ratio_pct(row.get("average_return")), "Median": ratio_pct(row.get("median_return")),
                    "Best": ratio_pct(row.get("best_return")), "Worst": ratio_pct(row.get("worst_return"))} for row in perf.rows]
        if display:
            table(display, height=245)
        else:
            empty(perf)
        feed_stamp("performance", perf, ctx)


@st.cache_data(show_spinner=False, max_entries=8, ttl=180)
def forecast_result(candles, spot, horizons, paths, model, drift, band, levels, origin):
    return forecast(candles, spot, horizons=horizons, paths=paths, model=model, drift_mode=drift, deadband_bps=band,
                    levels=levels, asof=origin)


@st.cache_data(show_spinner=False, max_entries=6, ttl=300)
def calibration(candles, horizon, model, drift):
    return walk_forward(candles, horizon=horizon, model=model, drift_mode=drift)


def forecast_page(ctx):
    view = st.segmented_control("Monte Carlo workspace", ["Trade probability", "Validation", "Price forecast"],
                                default="Trade probability", key="qd25_mc_page") or "Trade probability"
    if view == "Price forecast":
        price_forecast_page(ctx)
        return
    read = read_workspace(ctx)
    plan, _ = dashboard_decision(ctx, read)
    if view == "Validation":
        validation_view(ctx, plan)
    else:
        probability_center(ctx, read, plan)


def price_forecast_page(ctx):
    quote = ctx.quote()
    spot = positive(quote.get("price"))
    candles, bar_feed = ctx.history()
    if ctx.price_provider == "Webull":
        session = session_state(ctx.now)
        reasons = [] if ctx.webull_quality.get("forecast_ready") else ctx.webull_quality.get("reasons") or ["Waiting for a fresh Webull quote and candles."]
    elif ctx.price_provider == "Schwab":
        session = session_state(ctx.now)
        reasons = price_quote_issues(ctx, quote)
        if not read_price(ctx)["bars_ready"]:
            reasons.append(f"Waiting for current completed Schwab {ctx.ticker} candles.")
        if len(candles) < 121:
            reasons.append("At least 121 completed one-minute candles are needed.")
    else:
        session, reasons = snapshot_forecast_gate(quote, candles, ctx.quote_feed(), bar_feed, ctx.now, ctx.paused)
    with st.container(border=True):
        panel_header("Forecast settings", "forecast", "forecast_settings", f"{ctx.price_provider} · completed one-minute returns")
        a, b, c, d = st.columns(4)
        model = a.selectbox("Path model", ["Block bootstrap", "Lognormal (GBM)"], key="forecast_model")
        drift = b.selectbox("Direction assumption", ["Neutral", "Recent trend"], key="forecast_drift")
        paths = c.selectbox("Simulated paths", [5000, 10000, 20000], index=1, key="forecast_paths")
        band = d.number_input("Neutral zone (bps)", min_value=0.0, max_value=100.0, value=2.0, step=1.0, key="forecast_band")
        with st.expander("Custom price levels"):
            upper = st.number_input("Upper level (0 disables)", min_value=0.0, step=1.0, key="forecast_upper")
            lower = st.number_input("Lower level (0 disables)", min_value=0.0, step=1.0, key="forecast_lower")
    horizons = tuple(h for h in (5, 15, 30, 60) if h <= session["minutes_left"])
    if reasons or spot is None or not horizons:
        with st.container(border=True):
            panel_header("Forecast paused", "forecast", "forecast_paused")
            st.write(" ".join(reasons) if reasons else "The shortest forecast needs five regular-session minutes and an underlying price.")
        return
    levels = {}
    gamma = ctx.exposure("gamma")
    badge, _ = status("exposure", gamma, ctx.now, ctx.ticker, preview=ctx.preview, paused=ctx.paused)
    usable_gamma = usable_exposure(ctx, "gamma", gamma)
    if usable_gamma and badge in ("DEMO", "RECENT"):
        reported = option_levels(usable_gamma)
        levels.update({f"{label} · {'demo' if ctx.preview else 'Tradytics'}": val for key, label, _, _ in LEVELS[:3]
                       if (val := positive(reported.get(key)))})
    if upper:
        levels["Custom upper"] = upper
    if lower:
        levels["Custom lower"] = lower
    model_key = "bootstrap" if model.startswith("Block") else "gbm"
    drift_key = "neutral" if drift == "Neutral" else "recent_trend"
    origin = ctx.now.replace(second=0, microsecond=0).isoformat()
    try:
        result = forecast_result(candles, spot, horizons, paths, model_key, drift_key, band, levels, origin)
    except DataError as exc:
        st.info(str(exc))
        return
    with st.container(border=True):
        panel_header("Price distribution", "forecast", "forecast_fan", f"{paths:,} paths · {result['training_returns']:,} training returns · {ctx.price_provider}")
        horizon = st.segmented_control("Horizon", list(horizons), default=15 if 15 in horizons else horizons[0],
                                       format_func=lambda x: f"{x}m", key="forecast_horizon") or horizons[0]
        render_chart(forecast_figure(result, horizon), "forecast_fan_chart")
        st.caption(f"Quote {et_time(field(quote, 'price_at', 'time'))} · last bar {et_time(candles[-1]['time_utc'])} · origin {et_time(origin)}")
    with st.container(border=True):
        panel_header("Market context", "forecast", "forecast_context", f"Separate from the simulated paths · {ctx.scope}")
        flow_feed = ctx.timeline()
        vol_feed = ctx.get("volatility", symbol=ctx.ticker)
        gex = usable_gamma.get("total")
        net_flow = net_sum(flow_rows(ctx, flow_feed), "net_premium_usd")
        iv = vol_feed.obj.get("atm_iv_30d")
        gex_status = status("exposure", gamma, ctx.now, ctx.ticker, preview=ctx.preview, paused=ctx.paused)[0]
        flow_status = status("timeline", flow_feed, ctx.now, ctx.ticker, preview=ctx.preview, paused=ctx.paused)[0]
        iv_status = status("volatility", vol_feed, ctx.now, ctx.ticker, preview=ctx.preview, paused=ctx.paused)[0]
        kpis([metric("Net GEX", compact(gex, currency=True, signed=True), gex_status, gex),
              metric("Net premium", compact(net_flow, currency=True, signed=True), flow_status, net_flow),
              metric("30D ATM IV", ratio_pct(iv), iv_status),
              metric("Realized model vol", f"{amount(result.get('realized_vol_annual_pct'), 1)}%", "Annualized from model inputs")], small=True)
    with st.container(border=True):
        panel_header("Model probabilities and ranges", "forecast", "forecast_table", f"Neutral zone ±{band:g} basis points around the starting price")
        display = [{"Horizon": f"{r['minutes']}m", "Up": ratio_pct(r["p_up"]), "Neutral": ratio_pct(r["p_neutral"]),
                    "Down": ratio_pct(r["p_down"]), "68% range": f"{amount(r['low_68'])} – {amount(r['high_68'])}",
                    "95% range": f"{amount(r['low_95'])} – {amount(r['high_95'])}", "Median": amount(r["median"])} for r in result["horizons"]]
        table(display, height=200)
        target = next(row for row in result["horizons"] if row["minutes"] == horizon)
        if target.get("levels"):
            st.caption(f"Touch probability over {horizon}m, sampled at one-minute checkpoints")
            table([{"Level": r["name"], "Price": amount(r["price"]), "Touch probability": ratio_pct(r["touch_probability"])}
                   for r in target["levels"]], height=222)
        export = {**result, "ticker": ctx.ticker, "source": "ILLUSTRATIVE" if ctx.preview else ctx.price_provider,
                  "quote_as_of": field(quote, "price_at", "time")}
        st.download_button("Download forecast JSON", json.dumps(export, indent=2), file_name=ctx.title("forecast.json"),
                           mime="application/json", key="forecast_download")
    with st.container(border=True):
        panel_header("Walk-forward calibration", "calibration", "calibration", "Recent history · nonoverlapping outcomes")
        calibration_key = (ctx.ticker, ctx.price_provider, ctx.preview, horizon, model_key, drift_key)
        if st.button("Run calibration", key="run_terminal_calibration"):
            st.session_state["desk_calibration"] = (calibration_key, calibration(candles, horizon, model_key, drift_key))
        saved_key, sample = st.session_state.get("desk_calibration", (None, None))
        if saved_key == calibration_key and sample:
            kpis([metric("Outcomes", amount(sample.get("forecasts"), 0)), metric("68% coverage", ratio_pct(sample.get("coverage_68"))),
                  metric("95% coverage", ratio_pct(sample.get("coverage_95"))), metric("Brier", amount(sample.get("brier_score"), 3), "50/50 baseline 0.250")], small=True)


def money_map(ctx):
    a, b, c = st.columns(3)
    universe = a.selectbox("Map view", ["Market leaders", "Sectors", "Watchlist"], key="map_universe")
    direction = b.selectbox("Flow direction", ["Both", "Bullish", "Bearish"], key="map_side")
    minimum = c.number_input("Minimum absolute net premium ($)", min_value=0, max_value=1_000_000_000,
                             value=0, step=250_000, key="map_min")
    rows = {}
    note = "All DTE · latest Tradytics single-stock flow leaders"
    feeds = []
    pending = []
    if universe == "Watchlist":
        value = st.text_input("Up to eight tickers, separated by commas", value=", ".join(st.session_state.get("desk_favorites", [ctx.ticker])[:8]),
                              max_chars=115, key="map_watchlist")
        try:
            tickers = list(dict.fromkeys(ticker_symbol(part) for part in value.split(",") if part.strip()))
        except DataError as exc:
            st.info(str(exc))
            return
        if len(tickers) > 8:
            st.info("Use eight or fewer tickers to keep the map responsive.")
            return
        for ticker in tickers:
            feed = ctx.timeline(symbol=ticker)
            opened, _ = rth_bounds(ctx.session)
            complete = (feed.rows and time_or_none(feed.rows[0]["time"]) == opened and
                        all(utc(b["time"]) - utc(a["time"]) == FIVE_MINUTES for a, b in zip(feed.rows, feed.rows[1:])))
            net = net_sum(feed.rows, "net_premium_usd") if complete and not feed.error else None
            if net is None:
                pending.append(ticker)
            else:
                rows[ticker] = {"label": ticker, "net": net, "as_of": (utc(feed.rows[-1]["time"]) + FIVE_MINUTES).isoformat()}
        # Comparable tiles share the same as-of time.
        if rows:
            newest = max(row["as_of"] for row in rows.values())
            pending.extend(key for key, row in rows.items() if row["as_of"] != newest)
            rows = {key: row for key, row in rows.items() if row["as_of"] == newest}
            note = f"{ctx.scope} · watchlist through {et_time(newest)}"
        else:
            note = f"{ctx.scope} · watchlist"
    else:
        by = "sector" if universe == "Sectors" else "symbol"
        sides = ["bullish", "bearish"] if direction == "Both" else [direction.lower()]
        for side in sides:
            feed = ctx.get("leaders", by=by, direction=side, limit=35)
            feeds.append(feed)
            for row in feed.rows:
                label, net = row.get(by), numeric(row.get("net_premium_usd"))
                if isinstance(label, str) and label and net is not None:
                    rows[label] = {"label": label, "net": net, "multiple": numeric(row.get("premium_vs_average")),
                                   "gross": numeric(row.get("premium_usd"))}
    display = sorted((row for row in rows.values() if row["net"] and abs(row["net"]) >= minimum
                      and (direction == "Both" or (row["net"] > 0) == (direction == "Bullish"))),
                     key=lambda row: abs(row["net"]), reverse=True)
    panel_header("Money map", "money_map", "money_map", note)
    if pending:
        st.caption("Waiting for comparable session intervals for " + ", ".join(pending) + ".")
    for feed in feeds:
        if feed.error or feed.loading:
            empty(feed)
    if not display:
        empty(message="No map tiles match these filters.")
        return
    kpis([metric("Bullish net shown", compact(sum(row["net"] for row in display if row["net"] > 0), currency=True), "Displayed tiles"),
          metric("Bearish net shown", compact(sum(row["net"] for row in display if row["net"] < 0), currency=True), "Displayed tiles"),
          metric("Tiles", str(len(display)), universe)], small=True)
    plot(money_map_figure(display, universe), "money_map_chart")
    if feeds:
        feed_stamp("leaders", feeds[0], ctx)
    with st.expander("See the numbers"):
        data = [{"Name": row["label"], "Net premium": row["net"], "Total premium": row.get("gross"),
                 "Premium vs usual (×)": row.get("multiple")} for row in display]
        if universe == "Sectors":
            table(data)
        else:
            selectable_table(data, "Name", "money_map_pick", 350)
        csv_export(data, ctx.title("money_map.csv"), "money_map_download")


def movement_page(ctx):
    read = read_workspace(ctx)
    decision, _ = dashboard_decision(ctx, read)
    movement_panel(ctx, decision, read)
    nav_button("Open Trade Plan", "Trade Plan", "movement_open_trade")


def trade_movement_review(ctx):
    with st.expander("What the Movement Detector missed", on_change="rerun", key="trade_movement_review") as review:
        if review.open:
            from v3_views import trade_learning_evidence
            trade_learning_evidence(ctx)


def trade_plan(ctx):
    import sqlite3
    import psycopg

    from contract_plan_view import contract_panel, pinned_positions, position_panel, rank_mode
    from contract_recommendation import configured_mode
    from decision_ui import record_browser_transition
    from kli_engine import build_kli
    from kli_views import key_level_panel
    from market_session import session_state
    from movement_command import confirmed_direction
    from paper_scan_health import panel as paper_worker_status
    from trade_plan_focus import ABC, KLI, MOVEMENT, ORIGINAL, choose_focus, recent_abc_candidate

    positions = pinned_positions(ctx, all_tracks=True)
    if positions is None:
        with st.container(border=True):
            st.subheader("Current Trade Plan")
            st.caption(f"{ctx.ticker} · {ctx.price_provider} · Paper only")
            st.markdown("**WAIT** · Paper position status unavailable")
            st.write("No new strategy is shown until this dashboard can check for open paper positions.")
            st.link_button("Open Paper Trading ledger", "https://quant-desk-v2-lxhzdtkhkjjz2zcpitzb65.streamlit.app/")
        paper_worker_status(ctx)
        trade_movement_review(ctx)
        return

    read = read_workspace(ctx)
    mode = configured_mode() if not positions and v3_enabled("SELECTION", True) and is_security(ctx.ticker) else None
    decision, iv = dashboard_decision(ctx, read, mode=mode, contracts=not positions)
    record_browser_transition(ctx, decision)
    is_open = session_state(ctx.now)["status"] == "OPEN"
    kli = build_kli(ctx, read, decision) if not positions and (is_open or ctx.preview) else {}
    sig = decision.get("movement_v3") if v3_enabled("PLAN", True) else None
    movement_side, _ = confirmed_direction(decision, sig, ctx.now) if sig else (0, None)
    abc = None
    if is_open and ctx.journal and not ctx.preview and not positions:
        try:
            rows = ctx.journal.records(ctx.ticker, "gemini_entry", scope=str(ctx.session), limit=12)
            abc = recent_abc_candidate(rows, symbol=ctx.ticker, session=ctx.session, source=ctx.price_provider,
                                       dte=ctx.dte, now=ctx.now)
        except (OSError, sqlite3.Error, psycopg.Error):
            pass
    focus = choose_focus(decision, kli, movement_side=movement_side, abc=abc, positions=positions,
                         available=is_open or ctx.preview)
    shown = focus["plan"]
    with st.container(border=True):
        st.subheader("Current Trade Plan")
        st.caption(f"{ctx.ticker} · {ctx.price_provider} · {'Illustrative preview' if ctx.preview else 'Paper only'}")
        st.markdown(f"**{focus['status']}** · {focus['strategy'] or 'No strategy selected'}")
        st.write(focus["reason"])
        if positions:
            for position in positions:
                position_panel(position, ctx.now)
        elif shown.get("trigger") is not None:
            st.write(f"Trigger {amount(shown['trigger'])} · Stop {amount(shown.get('stop'))} · "
                     f"Targets {amount(shown.get('tp1'))} / {amount(shown.get('tp2'))}")
            if shown.get("setup"):
                st.caption(shown["setup"])
            if focus["status"] in {"ENTER LONG", "ENTER SHORT"}:
                selected = (shown.get("contract_recommendation") or {}).get("selected") or {}
                if contract := selected.get("label") or selected.get("contract"):
                    st.write(f"Paper contract: {contract}")
                if shown.get("opening_fallback"):
                    st.caption("Opening exception · Tradytics unavailable; broker price and pressure confirmed.")
                st.caption("A qualified setup is not a paper fill. The worker still checks execution and risk.")
        st.caption("Strategy focus updates with current evidence. Strategy details are optional.")
    paper_worker_status(ctx)
    with st.expander("Strategy details and history", on_change="rerun", key="trade_strategy_details") as details:
        if details.open:
            view = st.selectbox("Inspect", (ORIGINAL, KLI, MOVEMENT, ABC, "History & data"), key="trade_detail_selector")
            if view == ORIGINAL:
                detail_decision, detail_iv = decision, iv
                if mode and (detail_mode := rank_mode()) != mode:
                    detail_decision, detail_iv = dashboard_decision(ctx, read, mode=detail_mode)
                original = command_panel(ctx, detail_decision, detail_iv, read["candles"], key="trade", track=not positions,
                                         bar_ok=read["bars_usable"])
                if not positions and original.get("contract_recommendation") and not original.get("outcome"):
                    contract_panel(ctx, original)
                elif not positions and not decision.get("rank_contracts"):
                    option_entry_panel(ctx, decision)
            elif view == KLI:
                key_level_panel(ctx, read, decision, positions, plan=kli or None)
            elif view == MOVEMENT:
                if sig:
                    st.caption(f"Movement timing · {sig['state']} · {sig['action']}")
                if decision.get("v3_input_issue"):
                    st.caption(decision["v3_input_issue"])
                nav_button("Open Movement Intelligence", "Movement Detector", "trade_open_movement")
                trade_movement_review(ctx)
            elif view == ABC:
                from gemini_views import scenario_panel
                scenario_panel(ctx, decision, read, live=True)
            else:
                journal_panel(ctx, decision, read=read, include_scenarios=False)
                discord_history(ctx)
                with st.expander("Range and options flow context", on_change="rerun", key="qd25_legacy_trade") as advanced:
                    if advanced.open:
                        detailed_trade_plan(ctx, read)
            st.download_button("Download current trade plan (JSON)", json.dumps(shown or decision, indent=2, allow_nan=False),
                               file_name=ctx.title("trade_plan.json"), mime="application/json", key="qd25_plan_export")


def detailed_trade_plan(ctx, read):
    plan = read["plan"]
    panel_header("Setup checklist", "readiness", "trade_plan", f"{ctx.ticker} · {ctx.scope}")
    momentum = plan["flow"].get("momentum")
    kpis([metric("Setup", plan["state"], "Current 5m observation"),
          metric("Bias", plan["bias"], "Price and net options flow"),
          metric("Readiness", f"{plan['score']}/100" if plan["score"] is not None else "—", "Rule-based evidence points"),
          metric("Flow momentum", compact(momentum, currency=True, signed=True), "Change in average 5m net flow", momentum)], small=True)
    if read["reasons"]:
        st.info(" ".join(read["reasons"]))
    elif plan["bias"] == "Mixed":
        st.info("Price and options flow disagree. Wait for them to agree.")
    if plan["agreement"] is not None:
        st.caption(f"Directional agreement {plan['agreement']}/2 · price and options flow.")
    if plan["state"] in ("Ready", "Triggered"):
        up = plan["direction"] > 0
        price, invalidation = amount(plan["trigger"]), amount(plan["invalidation"])
        if plan["state"] == "Triggered":
            st.write(f"Price closed {'above' if up else 'below'} **{price}** and net options flow agreed.")
        else:
            st.write(f"{'Upward' if up else 'Downward'} setup. Watch for a completed 5-minute close {'above' if up else 'below'} **{price}**.")
        st.caption(f"A close {'below' if up else 'above'} {invalidation} puts price back inside the prior range. Review the next one to three closes.")
    elif plan["state"] in ("Reversal watch", "Invalidated"):
        st.write("Price returned inside the prior range. Wait for another completed candle to confirm the direction.")
    if plan["divergence"]:
        st.caption("The latest price change and signed options premium are pointing in opposite directions.")
    with st.expander("What does this setup mean?", expanded=True):
        state = str(plan.get("state") or "").upper()
        if "TRIGGER" in state:
            interpretation = "ENTER SETUP"
        elif "READY" in state or "WAIT" in state or "WATCH" in state:
            interpretation = "GET READY"
        else:
            interpretation = "WAIT"
        st.write(describe(plan, interpretation))
        st.caption("This 5m read is retained for reference. The Entry Command Center uses additional 1m/3m timing and risk checks.")
    a, b = st.columns(2)
    with a.container(border=True):
        panel_header("What agrees?", "readiness", "plan_evidence")
        table([{"Check": name, "Reading": value} for name, value in plan["evidence"]], height=212)
        if plan["points"]:
            with st.expander("How the score adds up"):
                table([{"Rule": name, "Points": value} for name, value in plan["points"]], height=245)
    with b.container(border=True):
        panel_header("Nearby price levels", "levels", "plan_levels")
        levels, dark = level_inputs(ctx, read, show_expected=True)
        spot = positive(ctx.quote().get("price"))
        nearby = sorted(levels, key=lambda level: abs(level.price - spot) if spot else level.price)
        table([{"Level": level.label, "Price": level.price, "Distance %": 100 * (level.price / spot - 1) if spot else None}
               for level in nearby[:8]], height=245)
        if spot and plan["trigger"]:
            further = [level for level in nearby if (level.price - spot) * plan["direction"] > .0002 * spot
                       and (level.price - plan["trigger"]) * plan["direction"] > .0002 * spot]
            if further:
                st.caption(f"Next level in the setup direction is {further[0].label.lower()} at {amount(further[0].price)}.")
        if dark.snapshot:
            feed_stamp("dark_levels", dark, ctx)
    with st.container(border=True):
        panel_header("Time of day", "timing", "plan_timing")
        window = session_window(read["candles"], ctx.now, ctx.session)
        st.write(window["phase"])
        if window["typical_move"] is not None:
            st.caption(f"Typical absolute move in this 30m slot: {window['typical_move']:.2%} · median of {window['sample']} prior sessions.")
        else:
            st.caption("Need three complete prior 30-minute windows to compare movement at this time.")
    audit = {"schema": 1, "ticker": ctx.ticker, "expiry": ctx.expiry, "session": str(ctx.session), "demo": ctx.preview,
             "price_source": ctx.price_provider, "as_of_utc": read["price_stamp"].isoformat() if read["price_stamp"] else None,
             "rules_version": "2.1", "regime": read["regime"], "setup": plan, "waiting_reasons": read["reasons"]}
    st.download_button("Download setup evidence (JSON)", json.dumps(audit, indent=2, allow_nan=False),
                       file_name=ctx.title("setup_evidence.json"), mime="application/json", key="export_trade_plan")


@st.cache_data(ttl=45, max_entries=20, show_spinner=False)
def cloud_history(repo, branch, credential, _shared):
    return _shared.history()[0]


def discord_history(ctx):
    with st.expander("Discord signal history (cloud)", on_change="rerun", key="qd25_discord_history") as detail:
        if not detail.open:
            return
        shared = ctx.shared
        if not shared or not shared.configured:
            st.info("Configure shared GitHub monitoring credentials to display persistent cloud signal history.")
            return
        try:
            import hashlib

            credential = hashlib.sha256(shared.token.encode()).hexdigest()
            events = [event for event in cloud_history(shared.repo, shared.branch, credential, shared)
                      if isinstance(event, dict) and event.get("symbol") == ctx.ticker]
            events.reverse()
            if not events:
                st.caption("No delivered Discord alerts recorded for this ticker.")
                return
            table([{"Detected (ET)": eastern_timestamp(e.get("triggered_at_utc")), "Signal": e.get("status"), "Price source": e.get("source"),
                    "Bias": e.get("bias"), "Price": e.get("price"), "Trigger": e.get("trigger"),
                    "Invalidation": e.get("invalidation"), "Stop": e.get("stop"), "TP1": e.get("tp1"),
                    "TP2": e.get("tp2"), "Completed bar (ET)": eastern_timestamp(e.get("bar")), "Explanation": e.get("explanation")}
                   for e in events[:100]], height=310)
            csv_export(events, ctx.title("discord_signal_history.csv"), "discord_history_export")
        except Exception:
            st.warning("Could not load cloud signal history. Check the GitHub repository, branch and token permissions.")


def scanner(ctx):
    sort_fields = {"Options premium": "options_premium_usd", "Bullish net premium": "options_net_premium_usd",
                   "Bearish net premium": "options_net_premium_usd", "Premium vs usual": "options_premium_relative",
                   "Relative share volume": "relative_volume", "IV rank": "iv_rank",
                   "IV change": "iv_change", "Dark-pool value": "dark_pool_value_usd"}
    a, b, c = st.columns(3)
    metric_name = a.selectbox("Rank by", list(sort_fields), key="scanner_sort")
    kind = b.selectbox("Security type", ["All", "Stock", "ETF", "ADR"], key="scanner_kind")
    minimum = c.number_input("Minimum options premium ($)", min_value=0, max_value=1_000_000_000,
                             value=0, step=250_000, key="scanner_min")
    fields = ("symbol,sector,kind,date,price,change_pct,relative_volume,options_premium_usd,options_net_premium_usd,"
              "options_premium_relative,iv_rank,iv_change,dark_pool_value_usd")
    result = ctx.get("screener", sort=sort_fields[metric_name], order="asc" if metric_name == "Bearish net premium" else "desc",
                     kind=None if kind == "All" else kind.lower(), fields=fields, limit=60,
                     min_options_premium_usd=minimum or None)
    panel_header("Market scanner", "scanner", "scanner_results", "Provider snapshot · all DTE")
    rows = [{"Ticker": row.get("symbol"), "Sector": row.get("sector"), "Price": numeric(row.get("price")),
             "Change %": numeric(row.get("change_pct")), "Relative volume": numeric(row.get("relative_volume")),
             "Options premium": numeric(row.get("options_premium_usd")), "Net premium": numeric(row.get("options_net_premium_usd")),
             "Premium vs usual": numeric(row.get("options_premium_relative")), "IV rank / 100": numeric(row.get("iv_rank")),
             "IV change (pts)": numeric(row.get("iv_change")), "Dark-pool value": numeric(row.get("dark_pool_value_usd"))}
            for row in result.rows]
    if rows:
        selectable_table(rows, "Ticker", "scanner_pick",475)
        csv_export(rows, ctx.title("scan.csv"), "download_scan")
        st.caption("Select a row to use that ticker throughout the dashboard.")
    else:
        empty(result)
    if result.snapshot:
        meta = result.snapshot.meta
        st.caption(f"Scan built {et_time(meta.get('scan_as_of'))} · quotes {et_time(meta.get('quote_as_of'))}")
    feed_stamp("screener", result, ctx)


def tradingview_page(ctx):
    read = read_workspace(ctx, include_flow=False)
    panel_header("Generate TradingView levels", "tradingview", "tradingview", f"{ctx.ticker} · {ctx.scope}")
    a, b = st.columns(2)
    groups = a.multiselect("Layers to export", ["Support / resistance", "Dealer levels & GEX", "Dark-pool levels", "Expected move"],
                           default=["Support / resistance", "Dealer levels & GEX", "Dark-pool levels"], key="tv_layers")
    strikes = b.slider("Strong GEX strikes near spot", min_value=0, max_value=12, value=5, key="tv_strikes")
    levels, dark = level_inputs(ctx, read, strikes=strikes, dark_count=5 if "Dark-pool levels" in groups else 0,
                                show_expected="Expected move" in groups)
    categories = {"support": "Support / resistance", "resistance": "Support / resistance",
                  "dealer": "Dealer levels & GEX", "gex_pos": "Dealer levels & GEX", "gex_neg": "Dealer levels & GEX",
                  "dark": "Dark-pool levels", "expected": "Expected move"}
    if ctx.paused or read["bars"].error or feed_has_delay(read["bars"]):
        levels = [level for level in levels if level.kind not in ("support", "resistance")]
    levels = [level for level in levels if categories[level.kind] in groups]
    options_key = (ctx.ticker, ctx.scope, ctx.session, ctx.preview, tuple(groups), strikes, ctx.price_provider)
    if "Dark-pool levels" in groups and ctx.ticker in INDICES:
        st.caption(f"{ctx.ticker} has no off-exchange share prints. Open SPY or QQQ to export their own levels.")
    elif "Dark-pool levels" in groups and dark.error:
        st.caption(str(dark.error))
    if "Dealer levels & GEX" in groups:
        feed_stamp("exposure", read["gamma_feed"], ctx)
    if levels:
        table([{"Level": level.label, "Price": level.price, "Source time (ET)": et_time(level.as_of),
                "Amount / exposure": level.strength} for level in levels], height=300)
    if st.button("Generate level snapshot", type="primary", disabled=not levels, key="generate_tv"):
        payload = export_payload(ctx.ticker, ctx.session, ctx.expiry, ctx.now, levels, preview=ctx.preview,
                                 price_source=ctx.price_provider,
                                 gamma=read["gamma"].get("total") if any(level.kind in ("dealer", "gex_pos", "gex_neg") for level in levels) else None)
        st.session_state["tv_export"] = (options_key, payload)
    saved_key, payload = st.session_state.get("tv_export", (None, None))
    if saved_key != options_key:
        if not levels:
            st.info("Waiting for price levels under these filters.")
        return
    code = pine_script(payload)
    st.caption(f"Snapshot generated {et_time(payload['as_of_utc'])}. Regenerate it when you want newer levels.")
    a, b = st.columns(2)
    a.download_button("Download Pine indicator", code, file_name=ctx.title("levels.pine"), mime="text/plain", key="tv_pine")
    b.download_button("Download levels JSON", json.dumps(payload, indent=2, allow_nan=False), file_name=ctx.title("levels.json"),
                      mime="application/json", key="tv_json")
    st.write(f"Open {ctx.ticker} in TradingView. Paste the code into Pine Editor, save it, and choose **Add to chart**.")
    st.code(code, language="text")


@st.cache_data(show_spinner=False, max_entries=8, ttl=300)
def replay_report(buckets, flow, day):
    return replay_setups(buckets, flow, day)


def replay_page(ctx):
    a, b = st.columns(2)
    mode = a.selectbox("Replay source", ["Large options prints", "Range-break triggers", "Tradytics signals"], key="replay_type")
    day = b.date_input("Replay session", value=ctx.session, min_value=date(2025, 3, 31), max_value=ctx.session, key="replay_day")
    if not rth_bounds(day):
        st.info("Choose a regular market session.")
        return
    expiry = expiration_date(day, ctx.dte)
    panel_header("What happened afterward?", "replay", "history_replay", f"{day} · {expiry or 'All DTE'} · underlying price moves")
    candles, bars = ctx.history(session=day)
    if mode == "Range-break triggers":
        flow = ctx.timeline(session=day)
        events = replay_report(chart_buckets(candles, 5), flow.rows, day)
        feed_stamp("timeline", flow, ctx)
        st.caption("Price and flow rules run at each completed 5-minute close. Replay uses the provider's finalized flow, which can differ from the live feed.")
    elif mode == "Tradytics signals":
        signals = ctx.get("signals", symbol=ctx.ticker, date=str(day), limit=250)
        rows = filter_expiration(same_ticker(signals.rows, ctx.ticker), day, ctx.dte)
        events = [{"stamp": stamp, "spot": row.get("spot"), "directional": 1 if row.get("type") == "call" else -1,
                   "label": str(field(row, "pattern", "source") or "Signal")}
                  for row in rows if row.get("type") in ("call", "put") and (stamp := time_or_none(row.get("fired_at")))]
        feed_stamp("signals", signals, ctx)
    else:
        minimum = st.number_input("Minimum replay premium ($)", min_value=25_000, max_value=100_000_000,
                                  value=default_premium(ctx.ticker), step=25_000, key=f"replay_premium_{ctx.ticker}")
        orders, tape = ctx.tape(session=day, min_premium=minimum, limit=500)
        events = [{**row, "label": f"{row['type'].title()} · {row['side_label']} · {compact(row['premium_usd'], currency=True)}"}
                  for row in orders if row.get("side_checked") is True and row["directional"] and row.get("condition") not in ("spread", "complex")]
        feed_stamp("flow", tape, ctx)
        st.caption("Up to 500 recent matching prints. Direction uses checked sides and excludes flagged spreads and complex trades.")
    outcomes = signed_moves(candles, events, day, ctx.now)
    if outcomes:
        for label in ("15m", "30m", "60m"):
            values = [row[label] * row["lean"] for row in outcomes if row[label] is not None and row["lean"]]
            favorable = sum(value > 0 for value in values)
            st.caption(f"{label} · {favorable} of {len(values)} moves matched the event direction.")
        table([{"Time (ET)": et_time(row["time"], short=True), "Event": row["label"], "Start price": row["spot"],
                "Regime": row["regime"], "15m %": row["15m"], "30m %": row["30m"],
                "60m %": row["60m"], "To close %": row["Close"]}
               for row in outcomes], height=380)
        csv_export(outcomes, ctx.title("event_replay.csv"), "replay_export")
    else:
        empty(bars, "No matching events with a usable underlying reference price.")
    st.caption("Returns measure the underlying. Empty outcomes are outside the session, still forming, or missing a close.")
    if not ctx.preview:
        close = utc(candles[-1]["time_utc"]) + MINUTE if candles else None
        provider = bars.snapshot.meta.get("source") if bars.snapshot else None
        st.caption(f"{provider or 'Broker'} {ctx.ticker} · latest completed minute {et_time(close)} · {bars.error or ''}")
    else:
        feed_stamp("bars", bars, ctx)


def history_page(ctx):
    mode = st.segmented_control("History workspace", ["Daily charts", "Event replay"], default="Daily charts", key="history_workspace")
    if mode == "Event replay":
        replay_page(ctx)
        return
    window = st.selectbox("History window (calendar days)", [30, 60, 90, 180, 365, 540], index=2, key="history_window")
    start = str(ctx.day - timedelta(days=window))
    view = st.segmented_control("History series", ["Exposure", "Volatility", "Dark pool"], default="Exposure", key="history_view") or "Exposure"
    with st.container(border=True):
        panel_header(f"{view} history", "history", "history_chart", f"{ctx.ticker} · daily provider observations · all DTE")
        exposure = st.selectbox("Exposure series", ["Net Gamma", "Net Delta"], key="history_exposure") if view == "Exposure" else None
        name, columns, fmt = {
            "Exposure": ("exposure_history", [("Net Delta", "net_delta", BLUE, 1)] if exposure == "Net Delta" else
                         [("Net Gamma", "net_gamma_usd", TEAL, 1)], "~s"),
            "Volatility": ("volatility_history", [("30D ATM IV", "atm_iv_30d", TEAL, 100), ("20D realized", "realized_vol_20d", BLUE, 100)], ".1f"),
            "Dark pool": ("dark_daily", [("Off-exchange notional", "dark_notional_usd", VIOLET, 1)], "~s"),
        }[view]
        feed = ctx.get(name, symbol=ctx.ticker, **{"from": start})
        rows = sorted(same_ticker(feed.rows, ctx.ticker), key=lambda r: str(r.get("date")))
        render_chart(series_figure(rows, "date", columns, y_format=fmt, ticksuffix="%" if view == "Volatility" else None),
                     "daily_history_chart", feed)
        feed_stamp(name, feed, ctx)
        if view == "Exposure":
            st.caption("Share equivalents" if exposure == "Net Delta" else "Dollars of delta per 1% spot move")
        fields = {"date", "close", "net_gamma_usd", "net_delta", "atm_iv_30d", "iv_rank", "iv_percentile", "realized_vol_20d",
                  "dark_notional_usd", "exchange_notional_usd", "prints", "rank"}
        csv_export([{key: val for key, val in row.items() if key in fields} for row in rows], ctx.title("daily_history.csv"), "history_export")


def health_page(ctx):
    read = read_workspace(ctx)
    if ctx.webull_store and callable(getattr(ctx.webull_store, "auth_diagnostics", None)):
        st.write("Webull OpenAPI authorization")
        details = ctx.webull_store.auth_diagnostics()
        quote = ctx.webull_price_feed("quote")
        delay = ctx.webull_quality.get("delay_minutes")
        details["Selected quote entitlement"] = ("Access denied" if quote.error and "403" in str(quote.error)
                                                else "Quote received" if quote.snapshot and not quote.error else "Unverified")
        details["Provider-reported quote delay"] = ("Unverified" if delay is None or quote.error else
                                                   "Zero delay" if delay == 0 else f"{delay} minutes")
        st.table(eastern_display([{k: v if v is not None else "Unreported" for k, v in details.items()}]))
        if callable(getattr(ctx.webull_store, "request_diagnostics", None)):
            failures = ctx.webull_store.request_diagnostics()
            if failures:
                st.write("Webull requests awaiting a successful retry")
                st.table(eastern_display(failures))
                st.caption("Each row clears after that request succeeds. Authorization and product access are checked separately.")
    with st.container(border=True):
        panel_header("Price source comparison", "health", "price_source_compare", f"{ctx.ticker} · {ctx.price_provider} drives price timing")
        quote_feed = ctx.quote_feed()
        trad = quote_row(quote_feed, ctx.ticker)
        stamp = field(trad, "price_at", "time")
        trad_age = quote_age(stamp, ctx.now)
        trad_status, _ = status(ctx.quote_endpoint, quote_feed, ctx.now, ctx.ticker, preview=ctx.preview, paused=ctx.paused)
        if trad_status == "RECENT" and trad_age is not None and trad_age > 120:
            trad_status = "AGED"
        if feed_has_delay(quote_feed) or (numeric(trad.get("delay_minutes")) or 0) > 0:
            trad_status = "DELAYED"
        q = ctx.webull_quality
        webull_quote = ctx.webull_price_feed("quote")
        webull_bars = ctx.webull_price_feed("history")
        webull_error = webull_quote.error or webull_bars.error
        webull_status = q.get("status", "Index price unavailable" if ctx.ticker in INDEX_SYMBOLS and ctx.ticker != "SPX" else "Webull not configured")
        if ctx.webull_store:
            st.caption(f"Webull endpoint · {ctx.webull_store.settings.endpoint}")
        if webull_quote.error:
            st.caption(f"Webull quote · {webull_quote.error}")
        if webull_bars.error:
            st.caption(f"Webull candles · {webull_bars.error}")
        comparison = [{"Source": "Preview" if ctx.preview else "Tradytics", "Price": positive(trad.get("price")),
                "Quote time (ET)": et_time(stamp), "Age": age_text(trad_age), "Status": trad_status,
                "Note": str(quote_feed.error or "")},
               {"Source": "Webull", "Price": q.get("price"), "Quote time (ET)": et_time(q.get("price_time_utc")),
                "Age": age_text(q.get("price_age_seconds")), "Status": webull_error.status if webull_error else webull_status,
                "Note": q.get("price_kind", "")}]
        if not ctx.offers(ctx.quote_endpoint):
            comparison.pop(0)
        if (ctx.schwab_store or ctx.ticker == "SPX") and not ctx.preview:
            sq, sb = ctx.schwab_quote, ctx.schwab_bars
            at = sq.obj.get("price_at")
            entitlement = {True: "Real-time", False: "Delayed"}.get(sq.obj.get("realtime"), "Unverified")
            comparison.append({"Source": "Schwab", "Price": sq.obj.get("price"), "Quote time (ET)": et_time(at),
                               "Age": age_text(quote_age(at, ctx.now)), "Status": ctx.schwab_quote_state,
                               "Note": str(sq.error) if sq.error else f"{ctx.ticker} · {entitlement}"})
            if ctx.schwab_store:
                rows = sb.obj.get("candles", [])
                last = utc(rows[-1]["time_utc"]) + MINUTE if rows else None
                opened, _ = rth_bounds(ctx.session)
                if opened <= ctx.now < opened + MINUTE and (last is None or last <= opened):
                    note = "Waiting for the first completed regular-session minute."
                else:
                    note = "Latest completed regular-session minute " + et_time(last)
                st.caption(f"Schwab {sq.obj.get('provider_symbol', ctx.ticker)} candles · {note}" + (f" · {sb.error}" if sb.error else ""))
        table(comparison, height=147 if len(comparison) > 2 else 112)
        if trad_age is not None and q.get("price_age_seconds") is not None:
            difference = trad_age - q["price_age_seconds"]
            newer = "Webull" if difference >= 0 else "Tradytics"
            st.caption(f"{newer} quote timestamp is {age_text(abs(difference))} newer.")
        st.caption(f"{ctx.price_provider} 1m close {et_time(read['minute_close'])} · "
                   f"Tradytics 5m flow close {et_time(read['flow_stamp'])} · {read['flow_state']}.")
        if q.get("reasons") and ctx.price_provider == "Webull":
            st.caption(" ".join(q["reasons"]))
        if ctx.has_webull_options and ctx.expiry and session_state(ctx.now)["status"] == "OPEN":
            chain, _ = ctx.option_chain(ctx.expiry, provider="Webull")
            root = "SPXW" if ctx.ticker == "SPX" else ctx.ticker
            rows = option_rows(chain, ctx.ticker, ctx.expiry)
            fresh = sum(quote_status(row, chain, ctx.now, max_age=ctx.option_max_age, paused=ctx.paused) == "Fresh quote" for row in rows)
            st.caption(f"Webull {root} options · {ctx.expiry} · {fresh}/{len(rows)} usable two-sided quotes. "
                       f"{chain.error or ''}")
        elif ctx.has_webull_options and ctx.expiry:
            st.caption("Option quote freshness is checked during the regular session.")
    with st.container(border=True):
        panel_header("Tradytics feed diagnostics", "health", "health", "Provider timestamps, access scopes and HTTP receipt times")
        queries = [
            ("timeline", read["flow"]),
            ("flow", ctx.tape(limit=10)[1]),
            ("expirations", ctx.get("expirations", symbol=ctx.ticker)),
            ("exposure", read["gamma_feed"]), ("volatility", read["vol"]),
            ("signals", ctx.get("signals", symbol=ctx.ticker, limit=10)),
        ]
        if ctx.quote_endpoint == "indices":
            queries.insert(0, ("indices", ctx.quote_feed()))
        if ctx.ticker not in INDICES:
            queries.append(("dark_flow", ctx.dark_flow()))
        rows = []
        for name, feed in queries:
            label, stamp = status(name, feed, ctx.now, ctx.ticker, preview=ctx.preview, paused=ctx.paused)
            entry = ENDPOINTS[name]
            meta = feed.snapshot.meta if feed.snapshot else {}
            observed = source_stamp(name, feed, ctx.ticker)
            age = (ctx.now - observed).total_seconds() if isinstance(observed, datetime) else None
            rows.append({"Dataset": entry.label, "Scope": entry.scope, "Status": label, "Source time (ET)": stamp,
                         "Received (ET)": et_time(feed.snapshot.received_at) if feed.snapshot else "—",
                         "Source age (s)": round(age, 1) if age is not None else None,
                         "HTTP (ms)": numeric(meta.get("http_ms")), "Shared hit": meta.get("shared_hit") is True,
                         "Cadence": f"{entry.refresh_seconds}s request", "Note": str(feed.error) if feed.error else ""})
        table(rows, height=330)
        st.caption("HTTP timing belongs to the original fetch. A shared hit retains its source and receipt times. "
                   "For events the age describes the last observation. The cadence is the local request interval.")
        if ctx.config_error:
            st.warning(ctx.config_error)
        if ctx.store and not ctx.preview:
            budget = ctx.store.client.budget()
            st.caption(f"Tradytics local budget {budget['calls_last_minute']} / {budget['local_limit']} calls in the past minute · cooldown {budget['cooldown_seconds']}s.")
            remaining = budget.get("vendor_day_remaining")
            if remaining is not None:
                limit = budget.get("vendor_day_limit")
                total = f" / {limit:,}" if isinstance(limit, int) else ""
                next_reset = utc(ctx.now).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
                st.caption(f"Tradytics account quota · {remaining:,}{total} calls remaining today · next reset {eastern_timestamp(next_reset)}. "
                           f"Observed {eastern_timestamp(budget.get('quota_observed_at'), missing='on the last response')}.")
            else:
                st.caption("Daily quota will appear when Tradytics returns its daily usage headers.")

        if ctx.webull_store:
            budget = ctx.webull_store.budget.status()
            st.caption(f"Webull local budget {budget['requests_last_minute']}/{budget['limit']} requests in the past minute · cooldown {budget['cooldown_seconds']:g}s.")
        st.download_button("Download diagnostics", json.dumps({"ticker": ctx.ticker, "preview": ctx.preview, "feeds": rows}, indent=2),
                           file_name=ctx.title("data_health.json"), mime="application/json", key="download_health")
    with st.container(border=True):
        panel_header("Connect your data", "health", "health_connection")
        st.write("Set your Tradytics key in Streamlit Secrets or your local .env file. Enable the market, options, darkpool, signals and scanner scopes for the pages you use.")
        st.code("TRADYTICS_API_KEY=your_key_here", language="ini")
        st.caption("Schwab and Webull provide cash candles and option quotes. Tradytics provides index references, flow and dealer models.")


PAGES = {"Contracts": contracts_v3, "Learning": learning_v3, "Overview": overview, "Movement Detector": movement_page, "Options Flow": options_flow, "Money Map": money_map, "Positioning": positioning,
         "Volatility": volatility_page, "Dark Pool": dark_pool, "Trade Plan": trade_plan, "Signals": signals_page,
         "Forecast": forecast_page, "Scanner": scanner, "TradingView": tradingview_page, "Data Health": health_page}

