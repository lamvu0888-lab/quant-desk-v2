"""Read-only research comparison UI. Baseline and enhanced books are never summed."""
from collections import defaultdict
from statistics import median
from .engine import SPEC,STRATEGIES,time_of,summarize
from .parity import comparison,NAMES,EARLY,VERSION,regime_selector_report
from .parity_ai import RESULT

def timing(s):
    groups=defaultdict(list)
    for t in [t for ts in s.get("trades",{}).values() for t in ts]:
        ms=t.get("exit_quote_to_decision_ms")
        if type(ms) is int and ms>=0 and t.get("exit_execution_path") in ("scan-15s","fast-250ms"):
            groups[t["exit_execution_path"]].append(ms)
    return [{"Path":k,"Closed fills":len(v),"Median quote-to-decision ms":median(v),"Worst ms":max(v)} for k,v in sorted(groups.items())]

def early_comparison(s):
    p=s.get("parity") or {}
    rows=[]
    for early in p.get("early_observations",[]):
        bar=time_of(early["bar"])
        from datetime import timedelta
        following=[x for x in s.get("decisions",[]) if x["state"]=="pending" and x["side"]==early["side"]
                   and time_of(x["bar"])==bar+timedelta(minutes=1) and time_of(x["at"])>time_of(early["at"])]
        first=min(following,key=lambda x:time_of(x["at"]),default=None)
        from .control import eastern
        rows.append({"Observed (ET)":eastern(early["at"]),"Side":"Long" if early["side"]==1 else "Short",
                     "Next-bar baseline confirmation":first["name"] if first else None,
                     "Lead seconds":round((time_of(first["at"])-time_of(early["at"])).total_seconds(),3) if first else None,
                     "Research signal":early["signal_id"]})
    return rows

def history(records):
    """Only comparable completed forward sessions; holdout is chronological.
    No backtest, no automatic promotion, incomplete evidence never a zero day.
    """
    usable=[]; partial=0
    for row in sorted(records,key=lambda r:r["scope"]):
        s=row["payload"]; p=s.get("parity") or {}
        if not p:continue
        if (s.get("mode")!="PAPER_ONLY" or s.get("real_trading") is not False or p.get("version")!=VERSION
            or p.get("research_only") is not True or p.get("real_trading") is not False
            or s.get("status")!="closed" or p.get("status")!="Closed" or p.get("positions")
            or s.get("positions") or p.get("prior_unresolved") or p.get("coverage_partial") or not p.get("first_valid_bar") or not p.get("context")
            or (p.get("context") or {}).get("state")!="Observed"):
            partial+=1;continue
        usable.append(row)
    split=max(0,len(usable)-5) if len(usable)>=15 else None
    out=[]
    for name in NAMES:
        for label,group in [("All",usable)]+([("Development",usable[:split]),("Held-out",usable[split:])] if split is not None else []):
            left=[];right=[];distinct=set()
            for row in group:
                s=row["payload"];p=s["parity"]
                left.extend(t for t in s["trades"].get(name,[]) if time_of(t["seen_at"])>=time_of(p["started_at"])
                            and (not p.get("initial_bar") or time_of(t["time"])>time_of(p["initial_bar"])))
                right.extend(p["trades"].get(name,[]))
                distinct.update((row["scope"],t["time"]) for t in p["trades"].get(name,[]))
            a,b=summarize(left),summarize(right)
            sufficient=len(group)>=10 and len(right)>=30 and len(distinct)>=10 and (name==EARLY or len(left)>=30)
            out.append({"Strategy":name,"Period":label,"Sessions":len(group),"Signal times":len(distinct),
                         "Baseline N":len(left) if name!=EARLY else None,"Research N":len(right),
                         "Baseline P/L":a["net"] if group and name!=EARLY else None,"Research P/L":b["net"] if group else None,
                         "Baseline win %":a["win_rate"],"Research win %":b["win_rate"],
                         "Baseline DD":a["max_drawdown"] if group and name!=EARLY else None,"Research DD":b["max_drawdown"] if group else None,
                         "Research profit factor":b["profit_factor"],"Status":"Review required · not validated" if sufficient else "Collecting evidence"})
    return out,partial

def panel(st,s,*,advisor=None):
    with st.expander("Enhanced futures research · baseline comparison"):
        st.caption("Separate one-contract paper simulations. Overlapping strategies are not a single portfolio. No rule promotion or live orders.")
        p=s.get("parity")
        if not p:
            st.info(s.get("parity_issue","Collecting evidence · no forward research session saved yet."))
            return
        st.write(p.get("status","Collecting evidence"))
        if p.get("coverage_partial"):st.warning("Partial coverage · missing observations are not zero P/L.")
        if not p.get("first_valid_bar"):st.caption("Collecting evidence · awaiting a new verified completed bar after research launch.")
        ctx=p.get("context") or {}
        if ctx:
            st.write("Regime · "+ctx.get("regime","Unavailable"))
            st.dataframe([{"Input":k,"Status":v} for k,v in ctx.get("quality",{}).items()],hide_index=True,width="stretch")
            st.json({k:ctx[k] for k in ("bar","movement","velocity","acceleration","profile","cvd","sampled_flow","cross_market","gamma","netflow") if ctx.get(k) is not None},expanded=False)
        if p.get("plan"):
            st.write("Rule-based A/B/C scenario research")
            st.dataframe(p["plan"],hide_index=True,width="stretch")
        if advisor:
            if advisor.get("answer"):
                st.write("OpenAI A/B/C advisory · separate, never used to enter")
                st.caption(f"Frozen bar {advisor.get('bar')} · Regime {advisor.get('regime')} · Historical advisory; may be expired")
                a=advisor["answer"]
                for k in ("summary","A","B","C"):st.write(f"{k}: {a[k]}")
                st.dataframe([dict(Strategy=k,**v) for k,v in a["strategies"].items()],hide_index=True,width="stretch")
            else:st.caption("AI advisory unavailable · "+advisor.get("reason","Awaiting review"))
        else:st.caption("AI advisory · Collecting evidence / configured OpenAI required")
        st.dataframe(comparison(s),hide_index=True,width="stretch")
        st.caption("Closed P/L only, starting at the research launch. Open positions and unfilled reservations stay separate.")
        st.write("Regime selector · prospective shadow attribution")
        if p.get("mode")=="PAPER_ONLY" and p.get("real_trading") is False and p.get("research_only") is True:
            selector=regime_selector_report(p)
            if not selector["observed_candidates"]:
                st.info("Collecting evidence · no decision-time selector labels saved. Earlier trades are not relabeled.")
            else:
                st.caption("Same observed enhanced fills, grouped by frozen preferences; not a filtered-account replay. No entry is blocked by this selector.")
                st.dataframe([{"Hypothesis":v,"Preference":k,
                    "Pending attempts":selector["candidate_labels"][v][k]["pending"],
                    "Rejected attempts":selector["candidate_labels"][v][k]["rejected"],
                    "Closed trades":b["closed"],"Signal times":b["distinct_signal_times"],
                    "Net P/L":b["net_pnl"] if b["closed"] else None,"Win %":b["win_rate"]}
                    for v in ("native","with_cash") for k,b in selector[v].items()],
                    hide_index=True,width="stretch")
                st.caption(f"{selector['open']} open · {selector['pending']} pending in enhanced books. Unverified labels include earlier or ambiguous history. Counts overlap across hypotheses and books.")
                if selector["coverage_partial"] or selector["invalid_closed_rows"] or selector["duplicate_closed_rows"]:
                    st.warning("Coverage partial or ledger rows excluded. Do not interpret unobserved windows as zero P/L.")
        else:
            st.info("Selector attribution unavailable · not a verified paper research state.")

        if p.get("positions"):
            st.write("Research open positions")
            st.dataframe([dict(strategy=k,**v) for k,v in p["positions"].items()],hide_index=True)
        if p.get("pending"):
            st.write("Research pending signals")
            st.dataframe([dict(strategy=k,**v) for k,v in p["pending"].items()],hide_index=True)
        rows=early_comparison(s)
        if rows:st.dataframe(rows,hide_index=True,width="stretch")
        st.caption("Provisional quote observations are not forming OHLC candles. A subsequent baseline signal is not necessarily the same setup.")
        exits=timing(s)
        if exits:st.dataframe(exits,hide_index=True,width="stretch")
        st.caption("Exit quote-to-decision duration only; no broker or true first-cross latency inferred.")

def learning(j):
    import streamlit as st
    st.subheader("Futures intelligence comparison")
    root=st.radio("Research symbol",list(SPEC),horizontal=True,key="parity_learning_root")
    if not j:
        st.info("Unavailable · switch to Live for saved paper research.");return
    rows=j.records(root,"futures_lab_session_v1",limit=60)
    latest=next((r for r in rows if r["payload"].get("parity")),None)
    if not latest:
        st.info("Collecting evidence · no enhanced forward-paper sessions recorded.");return
    ai=j.records(root,RESULT,scope=latest["scope"],limit=1)
    panel(st,latest["payload"],advisor=ai[0]["payload"] if ai else None)
    stats,partial=history(rows)
    st.write("Cumulative comparison · completed forward sessions")
    st.caption(f"{partial} partial, open or unresolved sessions excluded. At least 15 completed sessions required for 10 development + 5 chronological held-out sessions. Descriptive only.")
    st.dataframe(stats,hide_index=True,width="stretch")

