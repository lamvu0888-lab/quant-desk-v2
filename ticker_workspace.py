"""Interactive ticker selection stays independent of every worker watchlist."""
import hashlib

import streamlit as st

from data_utils import DataError
from instrument_universe import DEFAULT_MONITORED, FEATURES, feature_map, ticker_symbol


def _from_url(key, default):
    values = []
    for raw in st.query_params.get(key, "").split(",")[:16]:
        try:
            symbol = ticker_symbol(raw)
        except DataError:
            continue
        if symbol not in values:
            values.append(symbol)
    return values if values or key in st.query_params else list(default)


def initialize(default):
    st.session_state.setdefault("desk_favorites", _from_url("favorites", DEFAULT_MONITORED))
    st.session_state.setdefault("desk_recent", _from_url("recent", ()))
    if "desk_ticker" not in st.session_state:
        try:
            select(ticker_symbol(st.query_params.get("ticker", default)))
        except DataError as exc:
            select(DEFAULT_MONITORED[0])
            st.session_state["desk_symbol_error"] = str(exc)


def select(value):
    symbol = ticker_symbol(value)
    state = st.session_state
    if symbol != state.get("desk_ticker"):
        for key in ("opc_link", "qd25_result", "qd25_execution_review", "qd25_paper_reference",
                    "desk_calibration", "tv_export", "selected_signal", "qd25_replay_request"):
            state.pop(key, None)
    state["desk_ticker"] = state["desk_symbol_input"] = symbol
    state["desk_recent"] = [symbol, *[s for s in state.get("desk_recent", []) if s != symbol]][:12]
    state.pop("desk_symbol_error", None)
    st.query_params["ticker"] = symbol
    st.query_params["recent"] = ",".join(state["desk_recent"])


def _open_named(symbol):
    select(symbol)


def favorites_panel(ticker, broker):
    state = st.session_state
    favorites = state["desk_favorites"]
    with st.expander("Favorites and recent searches"):
        if st.button("Remove favorite" if ticker in favorites else "Add to favorites", key="toggle_favorite"):
            favorites = [s for s in favorites if s != ticker] if ticker in favorites else [ticker, *favorites][:16]
            state["desk_favorites"] = favorites
            st.query_params["favorites"] = ",".join(favorites)
        for symbol in dict.fromkeys([*favorites, *state["desk_recent"]]):
            st.button(symbol, key="favorite_"+symbol, on_click=select, args=(symbol,))
    with st.expander("Search by company name"):
        if not broker:
            st.caption("Company-name search requires a connected Schwab market-data account.")
            return
        with st.form("instrument_lookup"):
            name = st.text_input("Company name",max_chars=64)
            if st.form_submit_button("Find companies") and len(name.strip()) >= 2:
                state["instrument_query"] = name.strip()
        if query := state.get("instrument_query"):
            feed = broker.get("instrument_search", symbol=query)
            if feed.error or not feed.rows:
                st.caption(str(feed.error or ("Loading matches" if feed.loading else "No matching US securities")))
            for row in feed.rows[:12]:
                st.button(f"{row['symbol']} · {row['name']}", key="search_"+row["symbol"],
                          on_click=_open_named,args=(row["symbol"],))


def selectable_table(rows, column, key, height):
    symbols = tuple(row[column] for row in rows)
    identity = hashlib.sha256(repr(symbols).encode()).hexdigest()[:16]
    widget = f"{key}_{identity}"
    def open_row():
        indices = st.session_state[widget]["selection"]["rows"]
        if indices:
            try:
                select(symbols[indices[0]])
            except DataError as exc:
                st.session_state["desk_symbol_error"] = str(exc)
    st.dataframe(rows, key=widget, selection_mode="single-row", on_select=open_row,
                 hide_index=True, width="stretch",height=height)


def monitoring_form(shared, config, revision):
    from monitor_storage import CONFIG_PATH, normalize_symbols
    labels = {"monitor":"Market monitoring", "discord":"Discord alerts", "ai":"AI planning",
              "paper":"Paper trading", "history":"Historical data collection", "ml":"Machine learning"}
    prior = feature_map({**config,"enabled":True})
    if config["symbols"]:
        with st.container(horizontal=True):
            for symbol in config["symbols"]:
                st.button(symbol, key=f"worker_open_{symbol}", on_click=select, args=(symbol,))
    with st.form("discord_monitor_form"):
        names = st.text_input("Worker watchlist", value=", ".join(config["symbols"]))
        enabled = st.checkbox("Enable background monitoring",value=config["enabled"])
        interval = st.number_input("Polling interval (seconds)",30,3600,config["interval_seconds"],30)
        settings = {}
        for feature in FEATURES:
            members = [s for s in config["symbols"] if feature in prior[s]]
            settings[feature] = st.text_input(labels[feature],value=", ".join(members),
                                               key="worker_members_"+feature)
        saved = st.form_submit_button("Save cloud monitor settings")
    if saved:
        parse = lambda value: normalize_symbols([s.strip() for s in value.split(",") if s.strip()])
        symbols = parse(names)
        groups = {k:parse(v) for k,v in settings.items()}
        if any(set(v)-set(symbols) for v in groups.values()):
            raise ValueError("Every enabled ticker must appear in the worker watchlist.")
        if set(groups["ml"])-set(groups["history"]):
            raise ValueError("Enable history for each machine-learning ticker.")
        flags = {s:[k for k in FEATURES if s in groups[k]] for s in symbols}
        shared.write(CONFIG_PATH,dict(symbols=symbols,features=flags,enabled=enabled,interval_seconds=int(interval)),
                     revision,"Update Quant Desk worker watchlist")
        st.success("Saved the worker watchlist.")
