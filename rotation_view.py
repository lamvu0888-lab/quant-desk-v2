"""Read only the latest standalone decision. Never issue entries from Streamlit."""

from rotation import BOOKS, RULES
from terminal_data import et_time, time_or_none
from datetime import timedelta


def panel(ctx, at, scan, fresh):
    import streamlit as st

    review = scan.get("rotation") or {}
    rows = review.get("rows") or {}
    end = time_or_none(review.get("through"))
    current = bool(fresh and end and end <= ctx.now < end + timedelta(minutes=1) and not ctx.preview)
    pick = review.get("pick")
    item = rows.get(pick) or {}
    with st.container(border=True):
        st.subheader("Automatic strategy selection")
        st.caption(
            f"{ctx.ticker} · {review.get('regime', 'Waiting')} · Paper only · "
            + (f"Scan {et_time(at)}" if at else "Waiting for a market-hours scan")
        )
        if not current:
            st.write("**WAIT** · No current confirmed scan. Saved levels are historical.")
        elif item:
            side = "CALL" if item["side"] == 1 else "PUT"
            st.write(f"**{pick} · {side}** · {item['status']} · Score {item['score']}/100")
            st.write(f"Trigger {item['trigger']:,.2f} · Stop {item['stop']:,.2f} · Target {item['tp1']:,.2f}")
            st.caption(item.get("reason"))
        else:
            st.write("**WAIT** · " + review.get("reason", "Awaiting evidence"))
        st.caption(
            "The highest scoring aligned signal is tagged before the fill. Each strategy is simulated separately. A reservation still requires a fresh executable price."
        )
        with st.expander("Compare all 8 setups", expanded=bool(current and item)):
            data = []
            for name in BOOKS:
                r = rows.get(name, {})
                data.append(
                    {
                        "Setup": name,
                        "Selection": "Automatic" if name == pick else "",
                        "State": r.get("status", "Waiting") if current else "Historical" if r else "Waiting",
                        "Side": {1: "CALL", -1: "PUT"}.get(r.get("side"), "—"),
                        "Score": r.get("score"),
                        "Trigger": r.get("trigger"),
                        "Stop": r.get("stop"),
                        "Target": r.get("tp1"),
                        "Contract": r.get("contract"),
                        "Rule or blocker": r.get("reason", RULES[name]),
                    }
                )
            st.dataframe(data, hide_index=True, width="stretch")
            st.caption(
                "Volume delta is estimated from candle direction. SPX uses aligned ES/MES volume where available. Scores measure rule agreement, not win probability."
            )
