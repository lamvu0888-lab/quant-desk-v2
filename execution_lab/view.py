"""No execution controls or pairing secrets in Streamlit."""

import hmac
import json
import time
import pandas as pd
import plotly.express as px
import streamlit as st
from backtest_lab.store import fetch
from .rules import RULES, utc
from .research import study, diagnostic
from market_session import ET


def grid(rows):
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    else:
        st.caption("No observations yet.")


def clock(t):
    return utc(t).astimezone(ET).strftime("%b %d %H:%M:%S.%f")[:-3]


def daily_card(j, date):
    rows = fetch(j, "execution_v1", date, limit=1)
    if rows:
        with st.expander("Execution research · " + date):
            row = rows[0]["body"]
            st.write(row["recommendation"])
            if row.get("tape"):
                grid([dict(symbol=k, **v) for k, v in row["tape"].items()])
            grid([x for x in row["scenarios"] if x["strategy"] == "All"])
            st.caption(
                "Slippage in dollars per share per side. No inferred option fills."
            )
            if row.get("mirror"):
                st.json(row["mirror"], expanded=False)


def render(j, operator="", local=False):
    st.caption(
        "MOCK ONLY    /    External destinations locked    /    All times Eastern"
    )
    section = st.radio(
        "Execution research",
        ["Execution costs", "Model assumptions", "Accounts", "Timeline", "Diagnostics"],
        horizontal=True,
    )
    if section == "Model assumptions":
        st.subheader("Evaluation models")
        grid(
            [
                dict(
                    plan=k,
                    drawdown=f"{v[0]:.0%}",
                    target=f"{v[1]:.0%}",
                    ratchet=v[2],
                    consistency="—" if v[3] == "none" else f"{v[3]} < {v[4]:.0%}",
                    days=v[5],
                    trades=v[6],
                )
                for k, v in RULES.items()
                if k != "Paper"
            ]
        )
        st.info(
            "Research presets only. The $25K case is hypothetical. Pass probabilities require separate validation and intraday equity paths."
        )
        return
    if j is None:
        st.info(
            "Switch to Live for recorded paper evidence. The simulator runs on your computer."
        )
        return
    if section == "Execution costs":
        try:
            with j.connection() as db:
                health = json.loads(
                    db.execute(
                        "SELECT body FROM qd_paper_tape_health WHERE id=1"
                    ).fetchone()[0]
                )
        except Exception:
            health = None
        if health:
            with st.expander("Option bid and ask recorder"):
                from terminal_data import eastern_timestamp, time_or_none

                stale = time.time() - time_or_none(health["at"]).timestamp() > 90
                st.caption(
                    ("Heartbeat overdue" if stale else health["status"])
                    + " · "
                    + eastern_timestamp(health["at"])
                )
                grid(
                    [
                        {
                            "Ticker": s,
                            "Authorized": s in health["permitted"],
                            "Updates this session since restart": health[
                                "observations"
                            ].get(s, 0),
                            "Last receipt ET": eastern_timestamp(
                                health["last"].get(s), missing="—"
                            ),
                        }
                        for s in ("SPX", "SPY", "QQQ")
                    ]
                )
                st.caption(
                    f"Sampled quotes · {health['errors']} read or write errors · {health['dropped']} dropped since restart"
                )
        try:
            history = fetch(j, "execution_v1", limit=60)
            prior = fetch(j, "paper", limit=60)
        except Exception:
            history = prior = []
        days = {}
        for row in history:
            days.setdefault(row["day"], row["body"]["trades"])
        for row in prior:
            if isinstance(row["body"], list):
                days.setdefault(row["day"], row["body"])
        if not days:
            st.info(
                "Waiting for an after-close study. No simulated fills have been assumed."
            )
            return
        dates = st.selectbox(
            "Closed sessions", ["All sessions"] + sorted(days, reverse=True)
        )
        trades = [
            r
            for d, rows in days.items()
            if dates in ("All sessions", d)
            for r in rows
            if r.get("qty") and r.get("pnl") is not None
        ]
        if not trades:
            st.info("No closed trades in this period.")
            return
        report = study(trades)
        cost = st.select_slider(
            "Extra adverse premium per side ($)",
            options=[0.0, 0.01, 0.03, 0.05, 0.1, 0.25],
            value=0.03,
        )
        group = [r for r in report["scenarios"] if r["extra"] == cost]
        x, y, z = st.columns(3)
        x.metric("Closed paper trades", len(trades))
        y.metric("Paper net", f"${report['paper']['total']:,.2f}")
        z.metric("Stressed net", f"${group[0]['total']:,.2f}")
        st.caption(
            "Assumes unchanged fills and quantities. No historical subsecond price path or fill guarantee."
        )
        df = pd.DataFrame(report["scenarios"])
        st.plotly_chart(
            px.line(
                df,
                x="extra",
                y="total",
                color="strategy",
                markers=True,
                labels={
                    "total": "Net ($)",
                    "extra": "Added cost per share per side ($)",
                },
            ),
            width="stretch",
        )
        grid(group)
        if report["origin_ms"]:
            st.write("Journal origin to paper fill · ms")
            grid([report["origin_ms"]])
        st.caption(
            "The journal interval includes signal processing, contract selection and paper pricing. The network contribution is unknown."
        )
        return
    if not local:
        token = st.text_input("Private operator access", type="password")
        if (
            not operator
            or not token
            or not hmac.compare_digest(str(operator).encode(), token.encode())
        ):
            st.info(
                "Private telemetry requires operator access and a gateway writing to this journal."
            )
            return
    key = st.selectbox("Isolated ledger", ["sandbox", "mirror"])
    try:
        with j.connection() as db:
            row = db.execute(
                j.sql("SELECT body FROM qd_mock_v1 WHERE run=?"), (key,)
            ).fetchone()
            logs = db.execute(
                j.sql(
                    "SELECT body FROM qd_mock_events_v1 WHERE run=? ORDER BY seq DESC LIMIT 5000"
                ),
                (key,),
            ).fetchall()
    except Exception:
        row = None
    if not row:
        st.info("No gateway state on this database.")
        return
    d = json.loads(row[0])
    logs = [json.loads(x[0]) for x in reversed(logs)]
    diag = diagnostic(logs)
    age = (time.time() * 1000 - d.get("heartbeat", 0)) / 1000
    online = d["connected"] and 0 <= age < 35
    st.subheader(("Connected" if online else "Offline or stale") + " · " + d["mode"])
    st.caption(
        f"Client {d.get('client', '—')} · {max(d.get('connections', 0) - 1, 0)} reconnects · snapshot age {age:.1f}s · last {len(logs)} events"
    )
    if section == "Accounts":
        grid(
            [
                {
                    k: a.get(k)
                    for k in (
                        "id",
                        "plan",
                        "status",
                        "equity",
                        "buying_power",
                        "realized",
                        "unrealized",
                        "today",
                        "drawdown",
                        "room",
                        "eligible",
                        "passed",
                    )
                }
                for a in d["accounts"].values()
            ]
        )
        grid(diag["accounts"])
        marks = [
            {"Time ET": clock(x["at"]), **x["equity"]}
            for x in logs
            if x["event"] == "MARK"
        ]
        if marks:
            st.line_chart(pd.DataFrame(marks).set_index("Time ET"))
    elif section == "Timeline":
        sid = st.selectbox("Signal", ["All"] + list(reversed(d["seen"])))
        grid(
            [
                dict(
                    {"Time ET": clock(x["at"])},
                    **{
                        k: v
                        for k, v in x.items()
                        if k
                        not in (
                            "at",
                            "snapshot",
                            "received",
                            "returned",
                            "sent",
                            "market_time",
                            "created",
                            "equity",
                        )
                    },
                )
                for x in reversed(logs)
                if sid in ("All", x.get("signal"))
            ]
        )
    else:
        orders = list(d["orders"].values())
        if orders:
            x, y, z = st.columns(3)
            x.metric("Submitted", len(orders))
            y.metric(
                "Fully filled",
                f"{sum(o['status'] == 'FILLED' for o in orders) / len(orders):.1%}",
            )
            z.metric(
                "Cancelled",
                f"{sum(o['status'] == 'CANCELLED' for o in orders) / len(orders):.1%}",
            )
        for label, k in (
            ("Latency · ms", "latency"),
            ("Adverse slippage · premium dollars", "slip"),
        ):
            st.write(label)
            grid([{"Stage": a, **v} for a, v in diag[k].items()])
        grid([diag["counts"]])
        grid([dict(reason=k, count=v) for k, v in diag["reasons"].items()])
