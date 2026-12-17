"""Public evidence is read-only. Private account results require an operator secret."""

import hmac

import pandas as pd
import plotly.express as px
import streamlit as st

from .catalog import inventory
from .cycle import latest
from .metrics import table
from .replay import BASE
from .store import encode, fetch

SECTIONS = ["Results", "Experiments", "Trade explorer", "Daily research", "Tradytics", "Inventory"]


@st.cache_data(ttl=60, max_entries=4, show_spinner=False)
def load(identity, _j):
    return (
        list(latest(fetch(_j, "study", limit=90))),
        list(latest(fetch(_j, "paper", limit=30))),
        fetch(_j, "audit", limit=1),
        list(latest(fetch(_j, "factors", limit=90))),
    )


def grid(rows):
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    else:
        st.caption("No qualifying observations in this sample.")


def board(rows, field, unit):
    clean = [p for p in rows if p.get(field) is not None]
    if not clean:
        st.info("No verified outcomes in this group. Missing prices remain unscored.")
        return
    keys = ["symbol", "strategy", "regime"] if st.toggle("Split by regime") else ["symbol", "strategy"]
    st.subheader("Strategy leaderboard")
    st.caption(
        f"All amounts in {unit}. Ratios use unannualized active-day results. Exploratory sample · no approved changes."
    )
    grid(table(clean, keys, field))
    selected = st.selectbox("Strategy", sorted(set(x["strategy"] for x in clean)))
    frame = pd.DataFrame([p for p in clean if p["strategy"] == selected]).sort_values("exit")
    daily = frame.groupby("day")[field].sum()
    curve = daily.cumsum()
    st.line_chart(
        pd.DataFrame({"Cumulative": curve, "Drawdown": curve - curve.cummax().clip(lower=0)}), height=224
    )
    period = st.radio("Period", ["Daily", "Monthly", "Quarterly", "Yearly"], horizontal=True)
    ix = pd.to_datetime(daily.index).to_period(dict(Daily="D", Monthly="M", Quarterly="Q", Yearly="Y")[period])
    series = daily.groupby(ix.astype(str)).sum()
    st.bar_chart(series.rename(unit), height=190)
    with st.expander("Distribution and time of day"):
        st.plotly_chart(px.histogram(frame, x=field, nbins=20), width="stretch")
        frame["ET"] = frame["entry"].str[11:13]
        frame["regime"] = frame["regime"].fillna("Unknown")
        heat = frame.pivot_table(index="regime", columns="ET", values=field, aggfunc="mean")
        if not heat.empty:
            st.plotly_chart(
                px.imshow(heat, aspect="auto", color_continuous_scale="RdBu", color_continuous_midpoint=0)
            )
    st.download_button("Export this cohort", frame.to_csv(index=False), "research.csv", "text/csv")


def manager(j, operator):
    st.subheader("Assisted backtests")
    st.caption(
        "Scheduled read-only sync after the close. AI submissions are manual. A queued prompt does not consume a backtest."
    )
    if not j:
        return
    queue = fetch(j, "prompt", limit=24)
    runs = fetch(j, "vendor_run", limit=100)
    completed = {x["body"]["prompt"] for x in runs}
    rows = [
        dict(
            day=x["day"],
            symbol=x["symbol"],
            strategy=x["body"]["strategy"],
            version=x["body"]["version"],
            status="Imported · parity unverified" if x["body"]["id"] in completed else "Suggested",
        )
        for x in queue
    ]
    grid(rows)
    st.caption("Full prompts, account results and source code are restricted to the operator.")
    if operator:
        token = st.text_input("Operator access", type="password")
        if not token or not hmac.compare_digest(token.encode(), operator.encode()):
            return
    else:
        st.info("Use the private CLI or configure QD_LAB_OPERATOR in Streamlit secrets.")
        return
    if queue:
        pick = st.selectbox(
            "Copy a prompt",
            range(len(rows)),
            format_func=lambda i: rows[i]["symbol"] + " · " + rows[i]["strategy"],
        )
        st.code(queue[pick]["body"]["text"], language=None, wrap_lines=True)
    for run in runs:
        with st.expander(run["body"]["prompt"] + " · unverified"):
            st.json(run["body"], expanded=False)


def render(j, operator=""):
    from .store import digest

    try:
        studies, ledger, audits, factors = load(digest([str(j.path), j.dsn]), j) if j else ([], [], [], [])
    except Exception:
        st.info("The first archive sync has not published a readable report yet.")
        return
    audit = audits[0]["body"] if audits else {}
    section = (
        st.segmented_control("Research", SECTIONS, default=SECTIONS[0], label_visibility="collapsed")
        or SECTIONS[0]
    )
    if section == "Inventory":
        rows = inventory()
        st.subheader("Strategy inventory")
        st.caption(
            "Books, related components and archived experiments appear separately. Counts include non-trading signals."
        )
        scope = st.multiselect("Scope", sorted(set(x["scope"] for x in rows)))
        grid([x for x in rows if not scope or x["scope"] in scope])
        st.download_button(
            "Export inventory", pd.DataFrame(rows).to_csv(index=False), "inventory.csv", "text/csv"
        )
        return
    if section == "Tradytics":
        if audit:
            extra = fetch(j, "route_probe", audits[0]["day"], limit=1)
            calls = audit["calls"] + (extra[0]["body"]["calls"] if extra else [])
            st.caption(f"Last pass · {len(calls)} requests · AI quota unverified")
            grid(calls)
            grid(audit["gamma"])
        manager(j, operator)
        return
    if not studies:
        st.info("Waiting for verified sessions. Preview contains no performance data.")
        return
    if section == "Daily research":
        period = st.radio("Review", ["Daily", "Week", "Month"], horizontal=True)
        reports = list(latest(fetch(j, period.lower(), limit=30)))
        if reports:
            selected = st.selectbox(
                "Through session", range(len(reports)), format_func=lambda i: reports[i]["day"]
            )
            record = reports[selected]["body"]
            import os
            if period == "Daily" and os.getenv("QD_EXECUTOR", "1") == "1":
                from execution_lab.view import daily_card
                daily_card(j, reports[selected]["day"])
            st.subheader(record["decision"]["choice"] + " · research only")
            st.caption(
                "Promotion blocked until verified out-of-sample quotes and independent forward results are available."
            )
            with st.expander("Selection evidence"):
                st.caption(
                    "A research candidate needs 60 verified quote trials over 20 sessions, a positive adjusted lower bound, and 30 later profitable-on-average paper observations in the same version and regime."
                )
                st.json(record["decision"])
            for sentence in record.get("summary", []):
                st.write(sentence)
            with st.expander("Matched alternatives and unpriced outcomes"):
                st.caption(
                    "Paired differences in cash points versus the one-minute baseline. Intervals require at least 20 sessions and 60 samples."
                )
                grid(record.get("paired", []))
                grid(record.get("unpriced", []))
            for q in record["questions"]:
                st.write(q)
            st.caption(
                f"{record['missed']} target-first rejected windows · {record['avoided']} stop-first rejected windows"
            )
            for key in ("paper", "contracts", "profile", "matrix", "confirmation", "variants"):
                with st.expander(key.title()):
                    grid(record[key])
            st.download_button("Export review", encode(record), "review.json", "application/json")
        return
    a, b = st.columns(2)
    symbol = a.selectbox("Underlying", ["SPX", "SPY", "QQQ"])
    mode = b.selectbox("Evidence", ["Forward paper · USD", "Native cash · points", "Profile quote replay · USD"])
    records = [x for x in studies if x["symbol"] == symbol]

    def collect(field):
        return [dict(p, symbol=symbol, day=x["day"]) for x in records for p in x["body"][field]]

    paths = collect("paths")
    primary = [p for p in paths if p["variant"] == BASE]
    paper = [p for x in ledger for p in x["body"] if p["symbol"] == symbol]
    profile = [
        dict(p, entry=p["entry_et"], exit=p["exit_et"], strategy=p["setup"], pnl=p["net_pnl"])
        for p in collect("profile")
    ]
    rows, field, unit = (
        (paper, "pnl", "USD")
        if mode.startswith("Forward")
        else ((primary, "move", "points") if mode.startswith("Native") else (profile, "pnl", "USD"))
    )
    if field == "move":
        st.caption(
            "Underlying only · next completed close · 15-minute observation windows · no premium or fill inference."
        )
    elif mode.startswith("Profile"):
        st.caption("Historical profile shadows · recorded quotes with costs · structural and time exits only.")
    else:
        st.caption("Recorded closed paper positions under the rules in effect at entry. All times ET.")
    a, b, c = st.columns(3)
    a.metric("Sessions archived", len(records))
    b.metric("Scored outcomes", sum(x.get(field) is not None for x in rows))
    c.metric("Books scored", len({x["strategy"] for x in rows if x.get(field) is not None}))
    st.caption(f"Updated {studies[0]['updated']} ET · validation pending · live rules unchanged")
    if section == "Results":
        board(rows, field, unit)
        with st.expander("Data coverage", expanded=not bool(rows)):
            grid([dict(day=x["day"], **x["body"]["inputs"]) for x in records])
    elif section == "Experiments":
        st.subheader("Underlying research · " + symbol)
        st.caption(
            "Cash points only. Boundary delays reuse the same signal. The separate opening range test recomputes candle confirmation."
        )
        from .studies import paired

        grid(table(paths, ["variant"], "move"))
        with st.expander("Matched differences from baseline"):
            st.caption(
                "Each alternative uses the intersection of priced signals with the baseline. Missing intervals mean insufficient sessions or samples."
            )
            grid(paired(paths))
        with st.expander("Indicator studies · 15-minute cash moves"):
            st.caption(
                "Standalone research proxies, without production eligibility filters or option stops. Only distinct windows per indicator are counted."
            )
            factors_here = [
                dict(p, day=x["day"])
                for x in factors
                if x["symbol"] == symbol
                for p in x["body"]["observations"]
            ]
            grid(table(factors_here, ["strategy", "regime"], "move"))
        with st.expander("Dealer ladder · observed snapshots"):
            st.caption(
                "Frozen levels for 15 minutes after the first eligible minute. Concentration is the largest absolute strike exposure divided by the sum of absolute strike exposures."
            )
            grid([dict(p, day=x["day"]) for x in factors if x["symbol"] == symbol for p in x["body"]["levels"]])
        with st.expander("Opening range timing · basis points"):
            from research.kli_timing import summarize

            timing = collect("timing")
            grid([dict(rule=k, **v) for k, v in summarize(timing).items()] if timing else [])
        with st.expander("Gamma, flow and automatic selection"):
            grid(table(primary, ["gamma", "flow", "auto"], "move"))
            grid(
                [
                    dict(exclusion=m, **v)
                    for m in (5, 10, 15, 30)
                    for v in table([p for p in primary if p.get(f"flow_{m}")], ["strategy"], "move")
                ]
            )
        with st.expander("Contract selection · paper USD"):
            grid(table(paper, ["strategy", "dte"]))
            grid([dict(day=x["day"], **x["body"]["ranking"]) for x in records if x["body"]["ranking"]])
        with st.expander("Premarket levels"):
            grid(collect("levels"))
        with st.expander("Rejected setups · target first"):
            grid(collect("missed"))
        with st.expander("Rejected setups · stop first"):
            grid(collect("avoided"))
    else:
        st.subheader("Trade explorer")
        grid(rows)
        if rows:
            index = st.selectbox(
                "Inspect outcome",
                range(len(rows)),
                format_func=lambda i: (
                    str(rows[i].get("entry") or rows[i].get("signal") or rows[i]["day"])
                    + " · "
                    + rows[i]["strategy"]
                ),
            )
            p = rows[index]
            from datetime import datetime, timedelta, timezone

            from warning_history import archived_sessions

            from .store import eastern, stamp

            candles = archived_sessions(j, symbol, datetime.now(timezone.utc), p["day"])
            if candles:
                src, bars, _ = candles[p["day"]]
                st.caption("Session cash closes · " + src + " · ET")
                st.line_chart(
                    pd.DataFrame(
                        [
                            {
                                "ET": eastern(stamp(x["time_utc"]) + timedelta(minutes=1))[11:16],
                                "Cash": x["close"],
                            }
                            for x in bars
                        ]
                    ).set_index("ET")
                )
            st.json(p)
