"""Quant Desk with integrated decision research and Discord monitoring."""
from __future__ import annotations

# Cloud terminal entry is intentionally closed during the local migration.
# Keep this gate before every provider, authentication, and journal import.
if __name__ == "__main__":
    import streamlit as st

    st.set_page_config(page_title="Quant Desk maintenance")
    st.title("Quant Desk maintenance")
    st.info("The cloud terminal is temporarily paused while the local dashboard is verified.")
    st.stop()

from gemini_advisor import plans_enabled
from ticker_workspace import select as choose_ticker, initialize, favorites_panel, monitoring_form
from instrument_universe import FUTURES
import hashlib
import os
import threading
import time
from datetime import datetime, timezone

import streamlit as st
from dotenv import dotenv_values

from data_utils import DataError
from market_session import active_session, session_state
from settings import ROOT, Settings
from schwab_feed import feed_store as make_schwab_store
from terminal_data import et_time, expiration_date, first_listed_dte, listed_dtes, status, ticker_symbol
from terminal_demo import DEMO_AT, DemoStore
from terminal_learn import learn_page
from terminal_style import STYLE, amount, esc, tag
from terminal_views import Desk, PAGES, route_price
from tradytics_feed import Feed, FeedError, FeedStore, TradyticsClient
from discord_monitor import send_test as send_discord_test
from monitor_storage import SharedStore, normalize_symbols
from research_journal import Journal
from option_quotes import age_text, quote_age
from webull_feed import INDEX_SYMBOLS, WebullFeedStore, price_source

UTC = timezone.utc
VERSION = "3.0.0-rc3"
WEBULL_CHART_PAGES = {"Overview", "Movement Detector"}
PAGES_LABEL = {
    "Labs": ("Labs", "Paper trading, backtests and research.", "◫"),
    "Contracts": ("Options Contract Intelligence", "Compare contracts, target timing and premium scenarios.", "◇"),
    "Learning": ("AI Learning Center", "Forward coverage, matured outcomes and research candidates.", "▤"),
    "Chart Matches": ("Chart matches", "Compare completed price patterns and market conditions across earlier sessions.", "≋"),
    "Futures Trading Lab": ("Futures Trading Lab", "MES/MNQ paper books, replay and data quality.", "◫"),
    "Prop Firm Lab": ("Prop Firm Lab", "Virtual evaluations and account permissions.", "◫"),
    "Universal Executor": ("Universal Executor", "Connection coverage and execution evidence.", "◫"),
    "Execution Lab": ("Execution Lab", "Mock execution and account research", "◫"),
    "Backtest Lab": ("Backtest Lab", "Historical research and paper evidence", "▤"),
    "Market Warnings": ("Market warnings", "Intraday pressure, conditional dates and historical replay.", "◉"),
    "Overview": ("Market overview", "Entry timing, market direction, flow and nearby levels.", "◈"),
    "Movement Detector": ("Movement Intelligence", "Track pressure, ignition and the next Trade Plan check.", "⇥"),
    "Trade Plan": ("Trade plan", "A checklist for the next price level, with supporting and conflicting evidence.", "▷"),
    "Options Flow": ("Flow & bubbles", "See how options flow builds, then look at the largest trades.", "≋"),
    "Money Map": ("Money map", "See which stocks, sectors or watchlist names lead in net options premium.", "▦"),
    "Positioning": ("Dealer positioning", "Hedge sensitivity, projected pressure and exposure by strike or expiration.", "▥"),
    "Volatility": ("IV Decision Center", "Compare selected-expiry premium with realized price movement.", "∿"),
    "Dark Pool": ("Dark pool", "Off-exchange block totals by time and price level.", "◉"),
    "Signals": ("Tradytics signals", "Flow pattern alerts, contract marks and provider performance.", "◇"),
    "Forecast": ("Monte Carlo", "Compare timing, target and stop odds, and modeled P&L after costs.", "⋰"),
    "Scanner": ("Stock scanner", "Find names with active options, high relative volume or large off-exchange prints.", "⌕"),
    "TradingView": ("TradingView levels", "Export the current price levels as a Pine indicator.", "↗"),
    "Learn": ("Learn", "A practical guide to the tools on your desk.", "▤"),
    "Swing & LEAPS": ("Swing & LEAPS", "Daily stock candidates, news and longer-horizon contract research.", "S"),
    "Data Health": ("Data health", "Connection, permissions and source timing across the desk.", "⊙"),
}
NAV_LABELS = {"Overview": "Market Overview", "Movement Detector": "Movement Intelligence",
              "Contracts": "Options Contract Intelligence", "Learning": "AI Learning Center", "Trade Plan": "Trade Plan",
              "Options Flow": "Flow & Bubbles", "Positioning": "Dealer Positioning",
              "Volatility": "IV Decision Center", "Forecast": "Monte Carlo"}


@st.cache_resource
def resources():
    return {"lock": threading.RLock(), "store": None, "token": None, "webull": None, "webull_config": None,
            "schwab": None, "schwab_config": None, "discord_tests": {}}


@st.cache_resource(ttl=90, max_entries=4, show_spinner=False)
def journal_resource(path, dsn):
    try:
        return Journal(path=path, dsn=dsn)
    except Exception:
        return None


def test_discord_once(webhook):
    registry = resources()
    key = hashlib.sha256(webhook.encode()).digest()
    with registry["lock"]:
        now = time.monotonic()
        attempts = registry["discord_tests"]
        if now - attempts.get(key, float("-inf")) < 30:
            raise ValueError("Wait 30 seconds between test messages.")
        attempts[key] = now
    send_discord_test(webhook)


@st.cache_resource(max_entries=8)
def demo(ticker):
    return DemoStore(ticker)


def config_value(local, name, default=""):
    value = local.get(name) or os.getenv(name)
    if not value:
        try:
            value = st.secrets.get(name)
        except Exception:
            value = None
    return str(value or default).strip()


def tradytics_store(key, auth):
    registry = resources()
    token = (hashlib.sha256(key.encode()).digest(), auth)
    with registry["lock"]:
        if registry["token"] != token:
            replacement = FeedStore(TradyticsClient(key, auth))
            if registry["store"]:
                registry["store"].close()
            registry["token"], registry["store"] = token, replacement
        return registry["store"]


def webull_store(local, key, secret):
    registry = resources()
    settings = Settings.load(lambda name: config_value(local, name, "2" if name == "QUOTE_REFRESH_SECONDS" else ""))
    region = config_value(local, "WEBULL_REGION", "us")
    identity = (hashlib.sha256(f"{key}\0{secret}".encode()).digest(), settings, region)
    with registry["lock"]:
        if registry["webull_config"] != identity:
            if registry["webull"]:
                registry["webull"].close()
            registry["webull"] = WebullFeedStore(settings, key, secret, region)
            registry["webull_config"] = identity
        return registry["webull"]


def schwab_store(local):
    names = ("SCHWAB_CLIENT_ID", "SCHWAB_CLIENT_SECRET", "SCHWAB_TOKEN_DSN", "SCHWAB_TOKEN_PATH")
    config = {name: config_value(local, name) for name in names}
    identity = hashlib.sha256("\0".join(config.values()).encode()).digest()
    registry = resources()
    with registry["lock"]:
        if registry["schwab_config"] != identity:
            if registry["schwab"]:
                registry["schwab"].close()
            registry["schwab"] = make_schwab_store(config.get)
            registry["schwab_config"] = identity
        return registry["schwab"]


def open_symbol():
    try:
        choose_ticker(ticker_symbol(st.session_state.get("desk_symbol_input", "")))
        st.session_state.pop("desk_symbol_error", None)
    except DataError as exc:
        st.session_state["desk_symbol_error"] = str(exc)


PRIMARY_PAGES = ("Overview", "Chart Matches", "Market Warnings", "Movement Detector", "Trade Plan", "Contracts", "Positioning",
                 "Forecast", "Swing & LEAPS", "Labs", "Data Health", "Learn")
RESEARCH_TOOLS = ("Options Flow", "Volatility", "Scanner", "Money Map", "Dark Pool", "Signals", "TradingView")


def open_heatmap():
    st.session_state["positioning_view"] = "Heat map"
    go_to("Positioning")


LABS = {"Futures Trading Lab": "Futures", "Backtest Lab": "Backtests", "Prop Firm Lab": "Prop firms",
        "Universal Executor": "Executor", "Learning": "AI learning"}


def go_to(page):
    if page in LABS or page == "Execution Lab":
        st.session_state["lab_choice"] = "Universal Executor" if page == "Execution Lab" else page
        st.session_state["executor_view"] = "Mock & costs" if page == "Execution Lab" else "Connections"
        page = "Labs"
    if page in PAGES_LABEL:
        st.session_state["desk_page"] = page


def refresh():
    st.session_state.pop("_overview_start", None)
    registry = resources()
    if registry["store"]:
        registry["store"].refresh(st.session_state["desk_ticker"])
    if registry["webull"]:
        registry["webull"].refresh(st.session_state["desk_ticker"])
    if registry["schwab"]:
        registry["schwab"].refresh(st.session_state["desk_ticker"])


def expiration_picker(ticker, now, preview, paused, store, schwab=None):
    session = active_session(now)
    mode = st.selectbox("Options expiration", ["All DTE", "Nearest listed", "0 DTE", "Listed expiration", "Enter exact DTE"],
                        key="desk_expiry_mode")
    dte = None
    if mode == "Listed expiration":
        choices = []
        try:
            if preview:
                choices = listed_dtes(demo(ticker).get("expirations"), session)
            else:
                for source, endpoint in ((store, "expirations"), (schwab, "option_expirations")):
                    if source:
                        feed = source.get(endpoint, symbol=ticker, paused=paused)
                        if first_listed_dte(feed, ticker, session, now) is not None:
                            choices = listed_dtes(feed, session)
                            break
        except FeedError as exc:
            st.caption(str(exc))
        if choices:
            dates = {expiration_date(session, n): n for n in choices}
            selected_date = st.selectbox("Listed date", list(dates), key=f"desk_listed_{ticker}",
                                         format_func=lambda expiry: f"{dates[expiry]} DTE · {expiry}")
            dte = dates[selected_date]
        else:
            st.caption(f"No verified listed expiration for {ticker}. Check the option-chain feed in Data Health.")
    if mode == "Enter exact DTE":
        dte = st.number_input("Calendar days to expiry", min_value=0, max_value=36500,
                              value=0, step=1, key="desk_manual_dte")
    if mode == "0 DTE":
        dte = 0
    if dte is not None:
        st.caption(f"Session {session} → expiry {expiration_date(session, dte)}")
    return dte, mode


def header(page):
    title = PAGES_LABEL[page][0]
    left, right = st.container(key="qd_page_header").columns([2.7, 1.2], vertical_alignment="bottom")
    if page == "Overview":
        preview = st.session_state.get("desk_mode") == "Preview"
        paused = st.session_state.get("desk_paused") and not preview
        badge = "Synthetic preview" if preview else "Paused" if paused else "Live workspace"
        tone = "preview" if preview else "warn" if paused else ""
        left.markdown(f'<div class="qd-page qd-overview"><h1>{esc(title)}</h1>{tag(badge, tone)}</div>',
                      unsafe_allow_html=True)
    else:
        left.markdown(f'<div class="qd-page"><h1>{esc(title)}</h1></div>', unsafe_allow_html=True)
    with right.form("command_symbol", border=False):
        a, b = st.columns([2.7, 1], vertical_alignment="center")
        a.text_input("Ticker", placeholder="SPY, SPX, NVDA…", max_chars=12,
                     label_visibility="collapsed", key="desk_symbol_input")
        b.form_submit_button("Open", type="primary", on_click=open_symbol, width="stretch")
    if st.session_state.get("desk_symbol_error"):
        st.warning(st.session_state["desk_symbol_error"])


def symbol_bar(ctx, *, show_scope=True):
    quote = ctx.quote()
    if ctx.price_provider == "Webull":
        quote_badge = "FRESH QUOTE" if ctx.webull_quality.get("quote_ready") else ctx.webull_quality.get("status", "Waiting for quote")
    elif ctx.price_provider == "Schwab":
        quote_badge = ctx.schwab_quote_state
    else:
        quote_badge, stamp = status(ctx.quote_endpoint, ctx.quote_feed(), ctx.now, ctx.ticker, preview=ctx.preview, paused=ctx.paused)
    session = session_state(ctx.now)["status"]
    mode = tag("DEMO · SYNTHETIC", "preview") if ctx.preview else tag("LIVE WORKSPACE")
    symbol = f'<span class="qd-ticker">{esc(ctx.ticker)}</span><span class="qd-symbol-name">{esc(quote.get("name") or ctx.ticker)}</span>'
    label = "REGULAR SESSION" if session == "OPEN" else "PREMARKET" if session == "PREMARKET" else "SESSION CLOSED"
    if ctx.price_provider in ("Webull", "Schwab"):
        stamp = et_time(quote.get("price_at"))
    age = age_text(quote_age(quote.get("price_at") or quote.get("time"), ctx.now))
    basis = "Preview" if ctx.preview else ctx.price_provider
    q_tone = "good" if quote_badge in ("RECENT", "FRESH QUOTE") else "warn"
    quote_status = "" if ctx.preview else tag(quote_badge, q_tone)
    scope = f'<span class="qd-symbol-name">{esc(ctx.scope)}</span>' if show_scope else ""
    st.markdown('<div class="qd-symbol-bar">' + symbol + '<div class="qd-spacer"></div>' + mode +
                tag(label) + quote_status + f'<span class="qd-symbol-name">{esc(basis)} · {amount(quote.get("price"))} · {esc(stamp)} · {esc(age)}</span>'
                f'{scope}</div>',
                unsafe_allow_html=True)


def _release_shadow(resource):
    if resource:
        resource["stop"].set()


@st.cache_resource(show_spinner=False, on_release=_release_shadow)
def shadow_listener(_dsn, enabled):
    if not _dsn or enabled not in ("1","auto"):
        return {}
    if enabled=="auto":
        from psycopg.conninfo import conninfo_to_dict
        # Server-side deployment selector. No browser parameter can enable collection.
        instance=conninfo_to_dict(_dsn).get("host","").split(".")[0]
        if hashlib.sha256(instance.encode()).hexdigest()!="85085b011434fc923fbe54b1a89d4b95ce9ecd88477c0acc6c11b14cc554be65":
            return {}
    from qd_intel.live import launch
    return launch(_dsn)


def shadow_status(local):
    # Startup only. Never wait for a query or for model work on a Streamlit rerun.
    if st.session_state.get("desk_mode")!="Live":
        return {}
    try:
        if "_qd_shadow" not in st.session_state:
            listener=shadow_listener(config_value(local,"MONITOR_JOURNAL_DSN"),
                                     config_value(local,"QD_SHADOW_ENABLED","auto"))
            st.session_state["_qd_shadow"]=listener.get("status",{})
        return st.session_state["_qd_shadow"]
    except Exception:
        return {}


def main():
    st.set_page_config(page_title="Quant Desk | Options Intelligence", page_icon="◈", layout="wide", initial_sidebar_state="collapsed")
    st.markdown(STYLE, unsafe_allow_html=True)
    from live_updates import install
    install()
    local = dotenv_values(ROOT / ".env")
    key = config_value(local, "TRADYTICS_API_KEY")
    auth = config_value(local, "TRADYTICS_AUTH_MODE", "query").lower()
    app_key, app_secret = config_value(local, "WEBULL_APP_KEY"), config_value(local, "WEBULL_APP_SECRET")
    webull_configured = bool(app_key and app_secret)
    schwab_configured = bool(config_value(local, "SCHWAB_CLIENT_ID") and config_value(local, "SCHWAB_CLIENT_SECRET"))
    try:
        shared = SharedStore(repo=config_value(local, "MONITOR_GITHUB_REPO"),
                             token=config_value(local, "MONITOR_GITHUB_TOKEN"),
                             branch=config_value(local, "MONITOR_GITHUB_BRANCH", "main"))
    except ValueError:
        shared = None
    config_error = None
    try:
        store = tradytics_store(key, auth)
    except FeedError as exc:
        store = None
        config_error = str(exc)
    initialize(config_value(local, "DEFAULT_TICKER", "SPY"))
    st.session_state.setdefault("desk_mode", "Live" if key or webull_configured or schwab_configured else "Preview")
    shadow=shadow_status(local)
    if st.session_state.get("desk_price_provider") not in ("Webull", "Schwab", "Auto"):
        st.session_state["desk_price_provider"] = "Auto"
    st.session_state.setdefault("desk_expiry_mode", "Nearest listed" if key and webull_configured else "All DTE")
    if st.session_state.get("desk_page") in (*LABS, "Execution Lab"):
        go_to(st.session_state["desk_page"])
    if st.session_state.get("desk_page") not in PAGES_LABEL:
        st.session_state["desk_page"] = "Overview"
    ticker = st.session_state["desk_ticker"]
    with st.sidebar:
        st.markdown('<div class="qd-brand"><div class="qd-mark">◈</div><div><div class="qd-name">Quant Desk</div>'
                    f'<div class="qd-brand-sub">Options intelligence · {VERSION}</div></div></div>', unsafe_allow_html=True)
        active = st.session_state["desk_page"]
        choices = (*PRIMARY_PAGES, active) if active in RESEARCH_TOOLS else PRIMARY_PAGES
        page = st.selectbox("Workspace", choices, format_func=lambda value: NAV_LABELS.get(value, value), key="desk_page")
    from overview_nav import render as render_nav
    render_nav(page, go_to)
    workspace_page = page
    if page == "Labs":
        st.title("Labs")
        if st.session_state.get("lab_choice") not in LABS:
            st.session_state["lab_choice"] = st.session_state.get("last_lab", "Futures Trading Lab")
        page = st.radio("Lab", list(LABS), format_func=LABS.get, horizontal=True,
                        key="lab_choice", label_visibility="collapsed")
        st.session_state["last_lab"] = page
        if page == "Universal Executor":
            if st.segmented_control("Executor view", ["Connections", "Mock & costs"], default="Connections",
                                    key="executor_view", label_visibility="collapsed") == "Mock & costs":
                page = "Execution Lab"
        if page == "Learning":
            learning_view = st.selectbox("Review", ["Session evidence", "Strategy history", "Profit quality", "Time-of-Day Learning", "Futures intelligence", "Options models", "Market prediction"],
                                         key="learning_view")
            if learning_view == "Market prediction":
                from qd_intel.panel import render as predictions
                predictions(st,shadow)
                from qd_intel.view import render
                render(st)
                return
        if page in ("Backtest Lab", "Learning"):
            from research_schedule import research_allowed, deferred
            if not research_allowed(datetime.now(UTC)) and not (
                    page == "Learning" and learning_view in ("Session evidence", "Time-of-Day Learning")):
                # Keep navigation and workspace mode usable without constructing
                # provider contexts or running research during the active session.
                st.sidebar.segmented_control("Workspace mode", ["Live", "Preview"], key="desk_mode")
                if page == "Learning" and learning_view == "Options models":
                    header(page)
                    st.markdown(f'<span class="qd-ticker">{esc(ticker)}</span>', unsafe_allow_html=True)
                deferred(st)
                st.info("Open Learning → Session evidence for saved worker reports, or Time-of-Day Learning for a cached summary.")
                return
        if page != "Learning" or learning_view != "Options models":
            # Preserve the global selections while hiding unrelated ticker and option controls.
            for key_name in ("desk_expiry_mode", "desk_price_provider", "desk_paused", "desk_symbol_input"):
                if key_name in st.session_state:
                    st.session_state[key_name] = st.session_state[key_name]
            mode = st.sidebar.segmented_control("Workspace mode", ["Live", "Preview"], key="desk_mode") or "Live"
            if mode == "Preview":
                st.caption("Preview · Switch to Live for saved paper records.")
            if page == "Learning" and learning_view in ("Profit quality", "Time-of-Day Learning"):
                from futures_lab.time_performance import read_only_connection
                from futures_lab.time_view import learning_panel
                path = config_value(local, "MONITOR_JOURNAL_PATH", ROOT / "monitor_data/runtime/quant_desk.sqlite3")
                dsn = config_value(local, "MONITOR_JOURNAL_DSN")
                if learning_view == "Profit quality":
                    from profit_quality import panel as learning_panel
                learning_panel(None if mode == "Preview" else lambda: read_only_connection(path, dsn))
                return
            journal = None if mode == "Preview" else journal_resource(
                config_value(local, "MONITOR_JOURNAL_PATH"), config_value(local, "MONITOR_JOURNAL_DSN"))
            if page == "Futures Trading Lab":
                from futures_lab.view import render
                # Refresh only this panel. Keep the elected worker as the sole writer.
                @st.fragment(run_every=15 if journal else None)
                def futures_panel():
                    render(journal)
                futures_panel()
            elif page == "Prop Firm Lab":
                from futures_lab.evaluation import panel
                panel(journal)
            elif page == "Universal Executor":
                from futures_lab.control import execution
                execution(journal)
            elif page == "Learning" and learning_view == "Futures intelligence":
                from futures_lab.parity_view import learning
                learning(journal)
            elif page == "Learning":
                from futures_lab.view import learning
                learning(journal, history=learning_view == "Strategy history")
            elif page == "Execution Lab" and os.getenv("QD_EXECUTOR", "1") != "1":
                st.info("Execution Lab is disabled.")
            else:
                if page == "Execution Lab":
                    from execution_lab.view import render
                else:
                    from backtest_lab.view import render
                render(journal, config_value(local, "QD_LAB_OPERATOR"))
            return

    with st.sidebar:
        with st.expander("Research tools"):
            for tool in RESEARCH_TOOLS:
                st.button(NAV_LABELS.get(tool, tool), key=f"open_tool_{tool}", on_click=go_to, args=(tool,), width="stretch")
            st.button("Dealer heat map", key="desk_map", on_click=open_heatmap, width="stretch")
        with st.container(horizontal=True, gap="small"):
            for symbol in st.session_state["desk_favorites"][:3]:
                st.button(symbol, key=f"watch_{symbol}", on_click=choose_ticker, args=(symbol,),
                          type="primary" if symbol == ticker else "secondary")
        favorites_panel(ticker, schwab_store(local) if schwab_configured else None)
        mode = st.segmented_control("Workspace mode", ["Live", "Preview"], key="desk_mode") or "Live"
        if page in ("Contracts", "Swing & LEAPS") or ticker in FUTURES:
            # The contract workspace selects an actual series from its own listed expirations.
            # Preserve the global scope selection for the other workspaces.
            st.session_state["desk_expiry_mode"] = st.session_state["desk_expiry_mode"]
            dte, expiry_mode = None, "All DTE"
        else:
            dte, expiry_mode = expiration_picker(ticker, DEMO_AT if mode == "Preview" else datetime.now(UTC),
                                                 mode == "Preview", st.session_state.get("desk_paused", False), store, resources()["schwab"])
        with st.expander("Feed controls"):
            providers = ["Auto", "Webull", "Schwab"]
            selected_provider = st.selectbox("Price and candle source", providers, key="desk_price_provider",
                                             disabled=mode == "Preview",
                                             help="Auto selects a source for this asset. Choose a provider to inspect its own data and permissions.")
            if ticker == "SPX" and mode != "Preview":
                st.caption("Auto checks Schwab $SPX, then Webull SPX. The Tradytics index snapshot is a reference only.")
            elif ticker in INDEX_SYMBOLS and mode != "Preview":
                st.caption("Use Schwab for cash-index candles. Tradytics provides index references only.")
            paused = st.toggle("Pause requests", key="desk_paused", disabled=mode == "Preview")
            st.button("Refresh feeds", key="desk_refresh", on_click=refresh, disabled=mode == "Preview", width="stretch")
            with st.expander("Discord ticker monitoring", expanded=False, on_change="rerun", key="qd25_watchlist") as watch:
                if watch.open and shared and shared.configured:
                    try:
                        watchlist, revision = shared.watchlist()
                        st.caption("Cloud watchlist (shared with Render). Up to 12 tickers; 30-second minimum polling.")
                        monitoring_form(shared,watchlist,revision)
                    except ValueError as exc:
                        st.error(str(exc))
                    except Exception:
                        st.error("Unable to load or save cloud monitor settings. Check the GitHub token and branch permissions.")
                elif watch.open:
                    st.info("Set MONITOR_GITHUB_REPO and MONITOR_GITHUB_TOKEN in Streamlit and Render to edit the cloud watchlist.")
            discord_webhook = config_value(local, "DISCORD_WEBHOOK_URL")
            if st.button("Send Discord test message", key="discord_test_button", disabled=not discord_webhook,
                         width="stretch", help="Sends one harmless connectivity message to your configured Discord webhook."):
                try:
                    test_discord_once(discord_webhook)
                    st.success("Discord test message sent.")
                except Exception as exc:
                    st.error(f"Discord test failed: {exc}")
            if not discord_webhook:
                st.caption("Add DISCORD_WEBHOOK_URL to .env or Streamlit Secrets to enable the test button.")
            st.caption("Tradytics key configured" if key else "Set your Tradytics key in .env")
        st.caption(f"Quant Options Agent · {VERSION}")
    preview = mode == "Preview"
    price_provider = "Tradytics" if preview else price_source(ticker, selected_provider, webull_configured, schwab_configured)
    paused = bool(paused and not preview)
    if page == "Learn":
        header(page)
        learn_page(go_to, NAV_LABELS, PAGES_LABEL)
        return
    header(page)
    if page == "Swing & LEAPS":
        from swing_leaps_view import workspace
        workspace(ticker, preview, paused, store, config_value(local, "MONITOR_JOURNAL_DSN"),
                  config_value(local, "MONITOR_JOURNAL_PATH", ROOT / "monitor_data/runtime/quant_desk.sqlite3"),
                  public_saved=True)
        return
    if config_error and not preview:
        st.warning(config_error)
    if ticker not in FUTURES and not preview and price_provider == "Tradytics":
        st.info("Connect a broker for cash quotes and candles, or select Preview for illustrative data.")
    webull = None
    if not preview and webull_configured:
        try:
            webull = webull_store(local, app_key, app_secret)
        except DataError as exc:
            st.warning(str(exc))
    if price_provider == "Webull" and webull is None and not webull_configured:
        st.info("Add WEBULL_APP_KEY and WEBULL_APP_SECRET in .env or Streamlit Secrets.")
    if ticker in FUTURES:
        from ticker_futures import futures_workspace
        futures_workspace(ticker,page,webull,preview,paused)
        return
    schwab = schwab_store(local) if not preview and schwab_configured else None
    if price_provider == "Schwab" and not schwab:
        st.info("Set SCHWAB_CLIENT_ID and SCHWAB_CLIENT_SECRET privately, then run AUTHORIZE_SCHWAB_SPX.cmd.")
    journal = None
    if not preview and page in ("Overview", "Chart Matches", "Market Warnings", "Movement Detector", "Trade Plan", "Forecast", "Positioning", "Learning", "Contracts"):
        path = config_value(local, "MONITOR_JOURNAL_PATH")
        dsn = config_value(local, "MONITOR_JOURNAL_DSN")
        # The remote worker owns schema setup. The Overview handle opens
        # no connection on creation. Keep SQLite bootstrap and other views.
        journal = Journal(path=path, dsn=dsn, initialize=False) if page == "Overview" and dsn else journal_resource(path, dsn)

    fast_quotes = bool(not paused and page in WEBULL_CHART_PAGES and
                       (webull and price_provider == "Webull" or schwab and price_provider == "Schwab"))
    is_open = session_state(datetime.now(UTC))["status"] == "OPEN"
    refresh_seconds = (1 if fast_quotes and is_open else 4 if is_open else 60) if not preview and not paused else None
    if page == "Learning":
        refresh_seconds = None  # saved research; no periodic recalculation
    # Briefly drain the opt-in peer queue after close without waiting one
    # minute per batch. The feed store still enforces each endpoint's TTL.
    closed_overview = page == "Overview" and refresh_seconds == 60
    def needs_fast_poll():
        from overview_reads import warming as starting
        scope = (ticker, price_provider, expiry_mode, dte, str(active_session(datetime.now(UTC))))
        return starting(st.session_state, scope, time.monotonic()) or st.session_state.get("flow_warming", False)

    warming = closed_overview and needs_fast_poll()
    if warming:
        refresh_seconds = 2

    @st.fragment(run_every=refresh_seconds)
    def workspace():
        if ticker != st.session_state["desk_ticker"] or workspace_page != st.session_state["desk_page"]:
            st.rerun(scope="app")
        if (fast_quotes or page == "Chart Matches") and is_open != (session_state(datetime.now(UTC))["status"] == "OPEN"):
            st.rerun()
        replay_only = page == "Chart Matches" and (preview or paused or not is_open or ticker not in ("QQQ", "SPY", "SPX"))
        prices = (webull.prices([ticker], paused=paused).get(ticker) if webull and not replay_only and
                  (price_provider == "Webull" or page == "Data Health") else None)
        ctx = Desk(ticker, DEMO_AT if preview else datetime.now(UTC), demo(ticker) if preview else store,
                   preview, paused, dte, bool(key), price_provider, config_error=config_error, journal=journal,
                   shared=shared, webull_store=webull, webull_prices=prices, schwab_store=schwab,
                   ai_plans_enabled=plans_enabled(lambda name, default="": config_value(local, name, default)))
        if replay_only:
            st.session_state["_qd_chart_scope"] = (ctx.ticker, str(ctx.session), ctx.scope, ctx.price_provider, ctx.preview)
            PAGES[page](ctx)
            return
        ctx, routed = route_price(ctx, selected_provider)
        if page == "Overview":
            ctx.overview_prices = routed
        with st.container(key="qd_feed_status"):
            st.caption(f"Using {ctx.price_provider} {ticker} price data." +
                       (f" {ctx.price_fallback}" if ctx.price_fallback else ""))
        if expiry_mode == "Listed expiration" and dte is None:
            ctx.expiry_waiting = True
        if expiry_mode == "Nearest listed":
            from contract_sources import contract_expirations
            listing = contract_expirations(ctx)
            ctx.dte = first_listed_dte(listing, ticker, ctx.session, ctx.now)
            ctx.expiry_waiting = ctx.dte is None
        if page not in ("Overview", "Chart Matches"):
            symbol_bar(ctx, show_scope=page != "Contracts")
        st.session_state["_qd_chart_scope"] = (ctx.ticker, str(ctx.session), ctx.scope, ctx.price_provider, ctx.preview)
        PAGES[page](ctx)
        if closed_overview and warming != needs_fast_poll():
            st.rerun(scope="app")

    with st.container(key="qd_live_workspace"):
        workspace()

    # The morning snapshot has its own clock. Quote updates never rebuild it.
    if page == "Overview":
        if journal and not preview and ticker in ("SPX","SPY","QQQ"):
            from overview_archive import history_component

            @st.fragment(run_every=None if paused or not is_open else 60)
            def archived_models():
                history_component(journal,ticker,active_session(datetime.now(UTC)))

            archived_models()
        from morning_overview import render_morning

        @st.fragment(run_every=None if preview or paused else 10)
        def morning():
            render_morning(journal, ticker, datetime.now(UTC), preview=preview)

        with st.container(key="qd_morning_overview"):
            morning()


if __name__ == "__main__":
    main()

