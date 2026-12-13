"""Session comparisons from immutable scans. No live readers or paper actions."""
from collections import Counter, defaultdict
from statistics import mean

from market_session import ET
from paper_scan_health import TRACKS
from profile_option_replay import replay
from terminal_data import numeric, time_or_none
from v3_provenance import display_only


def _et(value):
    at = time_or_none(value)
    return at.astimezone(ET).isoformat(timespec="seconds") if at else None


def _stats(rows):
    """PnL and peak-to-trough drawdown include only marked exits, in exit order."""
    pnl, by_exit = [], defaultdict(float)
    for row in rows:
        amount = numeric(row.get("net_pnl"))
        if amount is None:
            continue
        pnl.append(amount)
        if at := time_or_none(row.get("exit_et")):
            by_exit[at] += amount
    equity = peak = loss = 0
    for at in sorted(by_exit):
        equity += by_exit[at]
        peak = max(peak, equity)
        loss = max(loss, peak - equity)
    delays = [s for r in rows if (s := numeric(r.get("setup_to_entry_s"))) is not None]
    ordered = all(time_or_none(r.get("exit_et")) for r in rows if numeric(r.get("net_pnl")) is not None)
    return dict(observations=len(rows), priced=len(pnl),
                win_pct=round(100*sum(p > 0 for p in pnl)/len(pnl), 1) if pnl else None,
                mean_net=round(mean(pnl), 2) if pnl else None, net=round(sum(pnl), 2) if pnl else None,
                max_drawdown=round(loss, 2) if pnl and ordered else None,
                mean_setup_to_entry_s=round(mean(delays), 1) if delays else None)


def _match(scan, side, row):
    """Same scan only. Do not interpret absent family evidence as disagreement."""
    matched, unknown = [], False
    for key, title in TRACKS.items():
        phase = (scan.get("families") or {}).get(key)
        stage = (scan.get("stages") or {}).get(key) or {}
        status, direction = stage.get("status"), stage.get("direction")
        row[title] = " · ".join(filter(None, (phase, status))) or "unobserved"
        if not phase or phase in ("not scanned", "data not ready") or not status:
            unknown = True
        elif status in ("ENTER LONG", "ENTER SHORT", "GET READY", "PAPER CANDIDATE",
                        "EARLY PAPER CANDIDATE", "EARLY MOVE DETECTED") or phase == "candidate queued":
            if direction == side:
                matched.append(title)
            elif direction not in (-1, 1):
                unknown = True
    return ", ".join(matched) or ("incomplete" if unknown else "no same-side flag")


def _row(observations, i, signal, scan, symbol, session):
    obs = observations[i]
    end = time_or_none(obs["through"])
    answer = replay(symbol, session, observations, i, signal)
    decision = time_or_none(obs.get("decided_at") or obs["at"])
    entry = time_or_none(answer.get("entry_at"))
    chosen = obs.get(signal.get("profile")) or {}
    row = dict(trigger_et=_et(end), setup=signal["setup"], side="Call" if signal["side"] == 1 else "Put",
               state=answer["state"], reason=answer["reason"], net_pnl=answer.get("net_pnl"),
               regime=obs.get("regime"), hour_et=end.astimezone(ET).strftime("%H:00"),
               cvd=signal.get("cvd", "unavailable"), flow=signal.get("flow", "unavailable"),
               source=obs.get("source"), instrument=obs.get("instrument"), profile=signal.get("profile"),
               method=chosen.get("method"), volume_source=chosen.get("volume_source"),
               prior_archive=bool(chosen.get("archive")), profile_et=_et(chosen.get("through")),
               cash_at_et=_et(obs.get("cash_at")), cash_received_et=_et(obs.get("cash_received_at")),
               basis_et=_et(obs.get("basis_at")), gamma_et=_et(obs.get("gamma_at")), flow_et=_et(obs.get("flow_at")),
               decision_et=_et(decision), entry_et=_et(entry), exit_et=_et(answer.get("exit_at")),
               setup_to_decision_s=round((decision-end).total_seconds(), 2) if decision and decision >= end else None,
               setup_to_entry_s=round((entry-end).total_seconds(), 2) if entry and entry >= end else None,
               confirmation=signal.get("reason"), poc=chosen.get("poc"), vah=chosen.get("vah"), val=chosen.get("val"))
    row["same_scan"] = _match(scan, signal["side"], row)
    for keys, obj in (
        (("level", "entry", "stop", "tp1", "tp2", "room_r", "target_basis", "gamma_strike", "gamma_net",
          "gamma_distance"), signal),
        (("trend", "structure_3m", "migration", "basis", "cvd_delta", "cvd_quality", "cvd_source", "flow_net"), obs),
        (("contract", "venue", "entry_ask", "exit_bid", "fees", "slippage"), answer),
    ):
        row.update({key: obj.get(key) for key in keys})
    return row, answer


def review(symbol, session, scans, intents):
    # Keep absent scans in place so a quoted path cannot jump over a data outage.
    observations, coverage = [], Counter()
    for at, scan in scans:
        obs = scan.get("profile_shadow")
        if (not isinstance(obs, dict) or display_only(obs) or obs.get("simulated")
                or obs.get("symbol") != symbol or time_or_none(obs.get("at")) != at
                or not isinstance(obs.get("signals", []), list) or not isinstance(obs.get("books", []), list)
                or scan.get("phase") != "evaluated" or "paper" not in (scan.get("scan_grants") or ())):
            obs = {}
        observations.append(obs)
        detail = obs.get("reason") if obs.get("available") else obs.get("coverage")
        coverage[detail if isinstance(detail, str) else "No shadow record"] += 1
    rows, books, seen = [], [], set()
    for i, obs in enumerate(observations):
        end = time_or_none(obs.get("through"))
        if not end or end.astimezone(ET).date().isoformat() != str(session) or not obs.get("available"):
            continue
        for s in obs.get("signals") or []:
            if not isinstance(s, dict) or not isinstance(s.get("setup"), str) or display_only(s):
                continue
            key = end, s.get("setup"), s.get("side")
            if not key[1] or type(key[2]) is not int or key[2] not in (-1, 1) or key in seen:
                continue
            seen.add(key)
            row, answer = _row(observations, i, s, scans[i][1], symbol, session)
            rows.append(row)
            for phase in ("decision", "entry", "exit"):
                book = answer.get(phase+"_book")
                if book:
                    books.append(dict(trigger_et=row["trigger_et"], setup=row["setup"], stage=phase,
                                      quote_et=_et(book.get("updated_at")), received_et=_et(book.get("received_at")),
                                      **{k:book.get(k) for k in ("contract", "source", "bid", "ask", "bid_size", "ask_size")}))
    groups = defaultdict(list)
    for row in rows:
        for key in ("setup", "regime", "hour_et", "flow", "cvd", "cvd_quality", "same_scan", "method"):
            groups[key, row[key] or "unavailable"].append(row)
        if row["flow"] == row["cvd"] == "supportive":
            groups["confirmation", "flow and CVD supportive"].append(row)
    comparisons = [dict(sample="Profile · shadow estimates", **_stats(rows))]
    for title in TRACKS.values():
        actual = []
        for intent in intents:
            if intent["family"] == title:
                delay, wait = intent.get("setup_to_queue_s"), intent.get("queue_to_fill_s")
                actual.append(dict(net_pnl=intent["net_pnl"], exit_et=intent.get("closed_et"),
                                   setup_to_entry_s=delay+wait if None not in (delay, wait) else None))
        comparisons.append(dict(sample=title+" · paper reservations", **_stats(actual)))
    return dict(recorded=sum(bool(o) for o in observations), usable=sum(bool(o.get("available")) for o in observations),
                with_books=sum(bool(o.get("books")) for o in observations), signals=rows, books=books,
                comparisons=comparisons, breakdown=[dict(group=g, value=v, **_stats(rs)) for (g, v), rs in groups.items()],
                coverage=[dict(observation=k, scans=n) for k,n in coverage.most_common()])


def panel(st, report):
    with st.expander("Volume profile & market structure · Shadow replay", expanded=False):
        st.caption("For actual paper reservations and fills, choose a profile setup under Paper strategy. "
                   "Daily learning shows the four paper books by session.")
        if report is None:
            st.caption("Shadow comparison unavailable. Check the saved study inputs.")
            return
        if not report.get("recorded"):
            st.caption("No matching shadow history for this session. Earlier scans are never backfilled.")
            return
        st.caption(f"{report['recorded']} recorded scans · {report['usable']} with a profile · "
                   f"{report['with_books']} with cached option quotes · {len(report['signals'])} distinct signals")
        st.caption("Each shadow signal is an independent one-contract estimate. Signals can overlap. "
                   "Net and drawdown describe the priced sample only. Paper rows use actual recorded quantities. "
                   "Missing quotes leave results unverified.")
        st.caption("The study checks ATM or adjacent OTM quotes, the first target, the structural stop and a "
                   "15-minute research window. Pricing includes the spread, fees and a one-cent stress per side. "
                   "Read timing and optional flow alongside the Original, Early and KLI decisions.")
        for key, label in (("comparisons", "Shadow estimates and paper ledger"),
                           ("signals", "Signal timing and same-scan decisions · ET"),
                           ("breakdown", "All signals versus confirmation subsets"),
                           ("books", "Exact contract evidence · ET"), ("coverage", "Coverage and setup checks")):
            if report[key]:
                st.write(label)
                st.dataframe(report[key], hide_index=True, width="stretch")
