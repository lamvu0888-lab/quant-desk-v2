"""Read-only Trade Plan presentation for the experimental key-level paper strategy."""
import sqlite3

import psycopg
import streamlit as st

from contract_plan_view import money, percent
from terminal_data import et_time, numeric, time_or_none
from terminal_style import amount, kpis


def _table(rows):
    st.dataframe(rows, hide_index=True, width="stretch")


def _bounds(zones, spot):
    if spot is None:
        return None, None
    major = [z for z in zones if z["strength"] >= 45]
    lower = max((z for z in major if z["high"] < spot), key=lambda z: z["high"], default=None)
    upper = min((z for z in major if z["low"] > spot), key=lambda z: z["low"], default=None)
    return lower, upper


def _zone_rows(zones):
    return [{"Level": z["price"], "Low": z["low"], "High": z["high"],
             "Strength / 100": z["strength"], "Points from spot": z["distance_points"],
             "% from spot": z["distance_pct"], "ATR from spot": z["distance_atr"],
             "Sources": ", ".join(z["sources"]), "As of": et_time(z["as_of"]), "Reason": z["explanation"]}
            for z in zones]


def _reactions(zones):
    rows = [(reaction["at"], z, reaction) for z in zones for reaction in z.get("history", [])]
    rows.sort(key=lambda item: item[0], reverse=True)
    return [{"Observed": et_time(at), "Level": zone["price"], "Sources": ", ".join(zone["sources"]),
             "Reaction": reaction["outcome"], "Excursion (ATR)": reaction.get("excursion_atr")}
            for at, zone, reaction in rows]


def _scan_history(ctx):
    rows = ctx.journal.records(ctx.ticker, "kli_scan", scope=str(ctx.session), limit=120)
    result = []
    for row in rows:
        data = row["payload"]
        if (data.get("source") != ctx.price_provider or data.get("scope") != ctx.scope
                or not (at := time_or_none(row["origin"])) or at > ctx.now):
            continue
        result.append({"Recorded": et_time(row["origin"]), "Status": data.get("status"), "Setup": data.get("setup"),
                       "Spot": data.get("price"), "Level": (data.get("zone") or {}).get("price"), "Score": data.get("score"),
                       "Reason": " · ".join(dict.fromkeys([*(data.get("reasons") or []), *(data.get("missing") or [])]))})
    return result


def _analyst(ctx, plan):
    st.markdown("**ChatGPT assessment**")
    if plan.get("context_only"):
        st.caption("Event reviews resume when a qualifying key-level reaction is recorded during the regular session.")
        return
    if ctx.preview or ctx.journal is None:
        st.caption("A saved assessment requires a monitored ticker with AI enabled.")
        return
    from kli_ai import assessment
    try:
        review = assessment(ctx.journal, ctx.ticker, ctx.now, plan)
    except (sqlite3.Error, psycopg.Error, OSError):
        st.caption("The assessment journal is unavailable.")
        return
    st.caption(" · ".join(str(v) for v in [review.get("state"), review.get("reason"), review.get("model"),
                                           et_time(review["observed_at"]) if review.get("observed_at") else None] if v))
    if answer := review.get("answer"):
        for key, value in answer.items():
            if key == "advisory_only":
                continue
            label = key.replace("_", " ").capitalize()
            if isinstance(value, list):
                value = ", ".join(map(str, value)) or "None recorded"
            st.write(f"{label} · {value if value is not None else 'Unavailable'}")


def _contract(ctx, plan):
    if plan.get("context_only"):
        st.caption("Contracts are ranked after a new confirmed reaction, a verified listed expiration and current executable quotes.")
        return
    rec = plan.get("contract_recommendation") or {}
    selected = rec.get("selected")
    expires = time_or_none(rec.get("expires_at"))
    if (not selected or not expires or ctx.now >= expires or rec.get("status") != "qualified"
            or plan.get("status") not in {"ENTER LONG", "ENTER SHORT"}):
        st.caption(rec.get("reason") if not selected and rec.get("reason") else
                   "Waiting for an eligible contract with an unexpired executable quote.")
        return
    qty = numeric(selected.get("quantity"))
    unit_risk = numeric(selected.get("risk_per_contract"))
    risk = qty * unit_risk if qty and unit_risk is not None else None
    label = selected.get("label") or selected.get("contract")
    st.write(f"{label} · {qty:g} contract(s)" if qty else label)
    kpis([("Entry bid / ask", f"{money(selected.get('bid'))} / {money(selected.get('ask'))}", et_time(selected.get("quote_at")), ""),
          ("Estimated dollar risk", money(risk), "Stressed risk for the proposed quantity", ""),
          ("Modeled net at TP1 / TP2", f"{money(selected.get('target_net'))} / {money(selected.get('target2_net'))}", "After modeled costs", ""),
          ("Expected net", money(selected.get("expected_net")), "Scenario estimate", "")], small=True)
    with st.expander("Selected contract pricing and liquidity"):
        st.caption(f"Expiry {selected.get('expiry') or '—'} · quoted spread {percent(selected.get('spread'))} · "
                   f"modeled exit at {et_time(rec.get('arrival'))}")
        _table([{"Scenario": name, "Modeled exit bid": money(selected.get(mark)),
                 "Modeled position net": money(selected.get(net))}
                for name, mark, net in (("Structural stop", "stop_premium", "stop_net"),
                                        ("TP1", "target_premium", "target_net"),
                                        ("TP2", "target2_premium", "target2_net"))])
        st.caption(f"Delta {amount(selected.get('delta'), 3)} · Gamma {amount(selected.get('gamma'), 4)} · "
                   f"Theta per day {amount(selected.get('theta'), 3)} · IV {percent(selected.get('iv'))} · "
                   f"modeled tail loss {money(selected.get('tail_loss'))}")


def key_level_panel(ctx, read, original_plan, positions, *, plan=None):
    from kli_engine import build_kli
    from kli_reference import closed_context
    reference = closed_context(ctx,read)
    if reference is not None:
        plan = reference
    elif plan is None:
        plan = build_kli(ctx, read, original_plan)
    context_only = bool(plan.get("context_only"))
    zones = plan.get("zones") or []
    spot = numeric(plan.get("spot", plan.get("price")))
    support, resistance = _bounds(zones, spot)
    heading = plan["status"]
    kli_positions = [p for p in positions if p.get("track") == "Key Level Intelligence"]
    pending = next((p for p in kli_positions if p.get("exit_qty", 0) >= p.get("remaining", 1)), None)
    if pending:
        heading = "EXIT"
    with st.container(border=True):
        st.subheader("Key Level Intelligence")
        st.caption(f"{ctx.ticker} · {ctx.price_provider} · {'Completed-session reference' if context_only else 'Illustrative preview' if ctx.preview else 'Experimental paper strategy'}")
        st.markdown(f"**{heading}** · {plan.get('setup') or 'Monitoring major levels'}")
        if pending:
            st.write(f"{pending.get('exit_reason') or pending.get('exit_status')} · Waiting for an executable bid.")
        elif kli_positions:
            st.caption("An open KLI position is shown in Manage open paper position.")
        for reason in dict.fromkeys([*(plan.get("reasons") or []), *(plan.get("missing") or [])]):
            st.write(reason)
        if context_only:
            st.info(f"Regular session closed. Price and levels use completed cash bars through {et_time(plan['reference_at'])}. "
                    f"Entry checks resume at {et_time(plan['next_open'])}.")
        kpis([("Last completed cash close" if context_only else "Current price", amount(spot),
               et_time(plan["reference_at"]) if context_only else ctx.ticker, ""),
              ("Nearest support", amount(support["price"] if support else None), ", ".join(support["sources"]) if support else "No lower zone", ""),
              ("Nearest resistance", amount(resistance["price"] if resistance else None), ", ".join(resistance["sources"]) if resistance else "No higher zone", ""),
              (("Recorded cash minutes", f"{plan['reference_minutes']}/{plan['expected_minutes']}", "Completed session history", "") if context_only else
               ("Entry evidence", f"{plan.get('score', 0):g}/100", f"Experimental weights · minimum {plan.get('entry_minimum', 60)}", ""))], small=True)
        if zone := plan.get("zone"):
            st.write(f"Selected zone {amount(zone['low'])}–{amount(zone['high'])} · {', '.join(zone['sources'])}")
        labels = (("Next reaction check" if context_only else "Price reaction", "reaction"),
                  ("Recorded gamma environment (modeled)" if context_only else "Gamma environment (modeled)", "gamma_environment"),
                  ("CVD confirmation", "cvd"), ("Closing 15m options netflow" if context_only else "Options netflow", "flow_label"))
        for label, key in labels:
            if key=="cvd" and plan.get("footprint_enabled") is False:
                continue
            stamp = plan.get("gamma_at") if context_only and key=="gamma_environment" else plan.get("flow_at") if context_only and key=="flow_label" else None
            st.write(f"{label} · {plan.get(key) or 'Unavailable'}" + (f" · {et_time(stamp)}" if stamp else ""))
        if context_only:
            st.caption("Entry trigger, structural stop, targets and holding window are set after a new confirmed reaction.")
        else:
            kpis([("Entry trigger", amount(plan.get("trigger")), f"Entry {amount(plan.get('entry'))}", ""),
              ("Structural stop", amount(plan.get("stop")), f"Invalidation {amount(plan.get('invalidation'))}", ""),
              ("TP1 / TP2", f"{amount(plan.get('tp1'))} / {amount(plan.get('tp2'))}", "Next eligible levels", ""),
              ("Expected hold", f"{plan['hold']}m" if plan.get("hold") else "—", "Planned holding window", "")], small=True)
        st.markdown("**Option contract**")
        _contract(ctx, plan)
        _analyst(ctx, plan)
        if zones:
            with st.expander("Ranked key levels"):
                _table(_zone_rows(zones))
                from movement_ui import nav_button
                nav_button("View levels on price chart", "Overview", "kli_open_price_chart")
        if context := plan.get("market_context"):
            with st.expander("Dealer scenarios and market breadth"):
                if dealer := context.get("modeled_dealer"):
                    st.write("Modeled delta exposure (shares)", dealer.get("delta_shares"))
                    if scenarios := dealer.get("five_minute_scenarios"):
                        _table(scenarios)
                else:
                    st.caption("A synchronized dealer snapshot is unavailable.")
                if breadth := context.get("market_breadth"):
                    st.write(f"US advancing / declining · {breadth['advancing']:g} / {breadth['declining']:g} · {et_time(breadth['at'])}")
                else:
                    st.caption("Timestamped intraday breadth is unavailable.")
        if confirmations := plan.get("confirmations"):
            with st.expander("Confirmation windows and evidence"):
                st.caption(f"Selected confirmation window · {plan.get('confirmation_mode', 'adaptive')}")
                _table([{"Window": key, "Reading": "Confirmed" if state is True else "Unconfirmed" if state is False
                         else "Unavailable" if state is None else str(state)} for key, state in confirmations.items()])
                if evidence := plan.get("evidence"):
                    _table([{"Evidence": key, "Points": value} for key, value in evidence.items()])
        with st.expander("Key level reaction history", key="kli_reaction_history", on_change="rerun") as detail:
            if detail.open:
                reactions = _reactions(zones)
                if reactions:
                    _table(reactions)
                else:
                    st.caption("No completed reactions for the ranked zones in available price history.")
                if ctx.journal and not ctx.preview:
                    try:
                        scans = _scan_history(ctx)
                    except (sqlite3.Error, psycopg.Error, OSError):
                        st.caption("The paper observation journal is unavailable.")
                    else:
                        if scans:
                            st.markdown("**Recorded paper decisions this session**")
                            _table(scans)
                        else:
                            st.caption("No KLI decisions recorded for this ticker, provider and expiry scope this session.")
        if ctx.journal and not ctx.preview:
            with st.expander("Post-close KLI results", key="kli_postclose", on_change="rerun") as postclose:
                if postclose.open:
                    try:
                        reports = ctx.journal.records("DESK","v3_report",limit=8)
                    except (sqlite3.Error, psycopg.Error, OSError):
                        reports = []
                    block = None
                    for row in reports:
                        candidate = row["payload"].get(ctx.ticker, {})
                        if candidate.get("key_level_intelligence"):
                            block = candidate
                            st.caption(f"{ctx.ticker} · session {row['scope']}")
                            break
                    if block:
                        result = block["key_level_intelligence"]
                        st.write("Closed paper trades",block.get("paper",{}).get("Key Level Intelligence",{}))
                        st.write("Matched five-minute underlying comparisons",result.get("paired_underlying",{}))
                        st.caption(result.get("metric",""))
                        st.json(result,expanded=False)
                    else:
                        st.caption("No post-close KLI observations are available for this ticker.")
