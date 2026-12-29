"""Shared Streamlit view for paper time analytics and research-only learning."""
from datetime import datetime, timezone
from collections import defaultdict
from .engine import STRATEGIES
from .time_performance import (
    available_dates, choose_days, load_records, analyze, windows, coverage, best_worst,
    daily, exit_dates, reconciliation, open_snapshots, chronological, dollars, clock_bin,
    label, bin_labels, ET, MIN_TRADES, MIN_SESSIONS, MIN_SIGNALS,
)

PERIODS=["Selected session","Last 5 sessions","Last 20 sessions","All available history"]


def _money(value):
    return None if value is None else round(value/100,2)


def _pct(value):
    return None if value is None else round(value,1)


def _time(value):
    return value.astimezone(ET).strftime("%Y-%m-%d %H:%M:%S %Z") if value is not None else None


def _usd(value):
    return "Unavailable" if value is None else f"${value/100:,.2f}"


def _select(st,connect,default_root,prefix):
    root=st.selectbox("Symbol",["MES","MNQ","Both"],index=["MES","MNQ","Both"].index(default_root),key=prefix+"_root")
    roots=("MES","MNQ") if root=="Both" else (root,)
    try:
        from research_schedule import completed_date
        now=datetime.now(timezone.utc)
        saved=[day for day in available_dates(connect,roots)
               if completed_date(day,now,futures=True)]
    except Exception:
        st.warning("Saved futures journal unavailable. No zero P/L assumed.")
        return None
    if not saved:
        st.info("Unavailable · No saved futures worker sessions for the selection.")
        return None
    date_col,range_col=st.columns(2)
    chosen=date_col.selectbox("Ending trade date (ET)",saved,key=prefix+"_day_"+root)
    period=range_col.selectbox("Date range",PERIODS,key=prefix+"_period")
    try:
        days=choose_days(saved,chosen,period)
        records,quotes=load_records(connect,roots,days)
        result=analyze(roots,days,records,quotes)
    except Exception:
        st.warning("Time-of-day evidence unavailable. Calendar or journal validation failed; no zero P/L assumed.")
        return None
    if days:
        st.caption(f"{days[0]} to {days[-1]} · {len(days)} scheduled session(s) · "
                   "Last 5/20 sessions end at the selected trade date.")
    return result


def _stats_row(r):
    return {"Symbol":r["root"],"Entry window (ET)":r["window"],"Coverage":r["coverage"],
            "Net P/L ($)":_money(r["net"]),"Closed":r["closed"],"Wins":r["wins"],"Losses":r["losses"],
            "Breakevens":r["breakevens"],"Win rate (%)":_pct(r["win_rate"]),"Avg P/L ($)":_money(r["average"]),
            "Verified minutes":f"{r['verified_minutes']}/{r['scheduled_minutes']}"}


def _table(st,rows,*,height=300):
    import pandas as pd
    if rows:
        st.dataframe(pd.DataFrame(rows),hide_index=True,width="stretch",height=height)
    else:
        st.caption("Unavailable · No qualifying saved evidence.")


def _extremes(rows):
    out=[]
    for root in sorted({r["root"] for r in rows}):
        best,worst=best_worst([r for r in rows if r["root"]==root])
        for name,r in (("Best",best),("Worst",worst)):
            out.append({"Symbol":root,"Rank":name,"30-min entry window":r["window"] if r else "Unavailable",
                        "Net P/L ($)":_money(r["net"]) if r else None,"Closed":r["closed"] if r else None,
                        "Distinct sessions":r["sessions"] if r else None,
                        "Coverage":r["coverage"] if r else "Unavailable"})
    return out


def _horizontal(st,rows,root,key):
    import plotly.graph_objects as go
    data=[r for r in rows if r["root"]==root and r["net"] is not None]
    if not data:
        st.caption(f"{root} · P/L chart unavailable; no verified or observed closed results.")
        return
    fig=go.Figure(go.Bar(y=[r["window"] for r in data],x=[dollars(r["net"]) for r in data],orientation="h",
        marker_color=["#20a479" if r["net"]>0 else "#d45b62" if r["net"]<0 else "#8b98a8" for r in data],
        customdata=[[r["coverage"],r["closed"]] for r in data],
        hovertemplate="%{y}<br>Observed net $%{x:,.2f}<br>%{customdata[0]} · %{customdata[1]} closed<extra></extra>"))
    fig.update_layout(title=f"{root} · entry-hour P/L",height=max(260,min(630,90+23*len(data))),
                      margin=dict(l=5,r=12,t=44,b=36),yaxis=dict(autorange="reversed"),
                      xaxis=dict(title="Net realized P/L ($)",zeroline=True),showlegend=False)
    st.plotly_chart(fig,width="stretch",key=key+"_bar_"+root,config={"displayModeBar":False})


def _heatmap(st,dayrows,root,key):
    import plotly.graph_objects as go
    data=[r for r in dayrows if r["root"]==root]
    if not data:return
    days=sorted({r["day"] for r in data})
    bins=bin_labels(60); xs=[label(k,60)[:5] for k in bins]
    lookup={(r["day"],r["bin"]):r for r in data}
    code={"Not scheduled":0,"Unavailable":1,"Partial":2,"Verified":3}
    status=[[code[lookup[d,k]["coverage"]] for k in bins] for d in days]
    values=[[dollars(lookup[d,k]["net"]) for k in bins] for d in days]
    hover=[[[lookup[d,k]["coverage"],lookup[d,k]["closed"],lookup[d,k]["window"]] for k in bins] for d in days]
    # Grey background shows missing/unscheduled evidence rather than filling
    # gaps with zero. Overlay only known observed P/L, including verified zeros.
    fig=go.Figure()
    fig.add_trace(go.Heatmap(x=xs,y=days,z=status,zmin=0,zmax=3,showscale=False,
        colorscale=[[0,"#343b46"],[.16,"#343b46"],[.17,"#647182"],[.49,"#647182"],
                    [.50,"#c0a15a"],[.82,"#c0a15a"],[.83,"#a0a8b3"],[1,"#a0a8b3"]],
        customdata=hover,hovertemplate="%{y} · %{customdata[2]} ET<br>%{customdata[0]}<extra></extra>",xgap=1,ygap=1))
    known=[abs(v) for row in values for v in row if v is not None]
    if known:
        mx=max(1,max(known))
        fig.add_trace(go.Heatmap(x=xs,y=days,z=values,zmin=-mx,zmax=mx,
           colorscale=[[0,"#c74753"],[.5,"#eef1f4"],[1,"#148a65"]],
           colorbar=dict(title="$",thickness=10),customdata=hover,hoverongaps=False,
           hovertemplate="%{y} · %{customdata[2]} ET<br>Observed P/L $%{z:,.2f}<br>%{customdata[0]} · %{customdata[1]} closed<extra></extra>",xgap=1,ygap=1))
    fig.update_layout(title=f"{root} · trade date × entry hour",height=min(620,max(260,135+21*len(days))),
          margin=dict(l=5,r=6,t=44,b=46),xaxis=dict(tickmode="array",tickvals=xs[::3],ticktext=xs[::3],title="Entry time (ET)"),
          yaxis=dict(type="category",autorange="reversed",nticks=10))
    st.plotly_chart(fig,width="stretch",key=key+"_heat_"+root,config={"displayModeBar":False})
    st.caption("Gray = unavailable/not scheduled; amber = partial without a known result. Colored P/L cells can also be partial; hover for coverage.")


def _reconciliation(st,a):
    with st.expander("Ledger reconciliation and coverage"):
        rows=[]
        for r in reconciliation(a):
            rows.append({"Symbol":r["root"],"Saved ledger ($)":_money(r["ledger"]),"Audited window P/L ($)":_money(r["audited"]),
                         "Duplicate P/L excluded ($)":_money(r["duplicate_net"]),"Other excluded P/L ($)":_money(r["excluded_net"]),
                         "Unexplained difference ($)":_money(r["difference"]),"Duplicate fills":r["duplicates"],
                         "Unverified fills":r["excluded"],"Ledger sessions":f"{r['ledger_sessions']}/{r['scheduled_sessions']}",
                         "Status":r["status"]})
        _table(st,rows,height=180)
        # Reconcile hourly totals against the validated fill ledger; do not silently
        # replace a raw ledger if it contains legacy/malformed records.
        for s in a.sessions.values():
            if s.issues and s.observed:
                st.caption(f"{s.root} · {s.day}: "+"; ".join(dict.fromkeys(s.issues)))
        st.caption("Saved ledger is the existing raw realized P/L. Audited windows exclude unverified or repeated fills. "
                   "Coverage is conservative: each scheduled minute needs both a saved completed bar and recorded valid quote, plus a closed reconciled snapshot. "
                   "Historical cash-only sessions do not prove overnight coverage. A valid saved fill is counted even when the surrounding window is partial.")


def _details(st,a,prefix):
    with st.expander("Underlying closed fills"):
        strategy=st.selectbox("Strategy",["All",*STRATEGIES],key=prefix+"_detail_strategy")
        choices=["All windows",*[label(k,30) for k in bin_labels(30)]]
        selected=st.selectbox("Entry window (ET)",choices,key=prefix+"_detail_window")
        trades=[t for t in a.trades if (strategy=="All" or strategy==t.strategy) and
                (selected=="All windows" or selected==label(clock_bin(t.filled,30),30))]
        details=[]
        for t in sorted(trades,key=lambda t:(t.filled,t.root,t.strategy),reverse=True):
            details.append({"Symbol":t.root,"Session":t.day,"Strategy":t.strategy,"Contract":t.contract,
                            "Side":"Long" if t.side==1 else "Short","Qty":t.qty,
                            "Signal time (ET)":_time(t.signal_time),"Entry time (ET)":_time(t.filled),"Exit time (ET)":_time(t.exited),
                            "Entry price":t.entry,"Exit price":t.exit,"Gross ($)":_money(t.gross),
                            "Modeled fees ($)":_money(t.fees),"Net realized ($)":_money(t.net),
                            "Entry vs signal (ticks)":t.reference_ticks,"Exit reason":t.exit_reason,"Engine version":t.version,
                            "Saved signal ID":t.signal_id,"Saved worker journal key":t.journal_key,"Derived fill audit ID":t.audit_id})
        _table(st,details,height=360)
        st.caption("An independent trade ID is not persisted by this engine. The derived audit ID identifies the exact saved fill; "
                   "the journal key and stored signal ID locate its source. Older cash-session records may lack a signal ID. "
                   "Spread is embedded in the observed bid/ask fill; reference price difference is not broker slippage. No replay costs added.")


def _open(st,a):
    with st.expander("Open positions and unrealized P/L"):
        rows=open_snapshots(a,datetime.now(timezone.utc))
        _table(st,[{"Symbol":r["root"],"Latest selected snapshot":r["day"],"Open positions":r["count"],
                    "Unrealized P/L ($)":_money(r["unrealized"]),"Status":r["status"]} for r in rows],height=145)
        details=[]
        for r in rows:
            for p in r["positions"]:
                details.append({"Symbol":p["root"],"Strategy":p["strategy"],"Contract":p["contract"],
                                "Qty":p["qty"],"Entry":p["entry"],"Filled (ET)":_time(p["filled_at"]),
                                "Unrealized P/L ($)":_money(p["unrealized"])})
        if details:_table(st,details,height=220)
        st.caption("Latest selected snapshot only; no summing across historical snapshots. Stale/closed or unresolved marks are unavailable. Open P/L is excluded from entry-time results.")


def _exit_table(st,a):
    with st.expander("Booked by exit calendar date (ET)"):
        rows=exit_dates(a)
        _table(st,[{"Symbol":r["root"],"Exit date (ET)":r["day"],"Observed net ($)":_money(r["net"]),"Closed":r["closed"]} for r in rows],height=240)
        st.caption("Only audited recorded closes. Entry-window results allocate the full trade outcome to its actual entry timestamp; "
                   "the worker ledger instead uses its ending futures trade-session date. Exit calendar dates can differ across midnight.")


def paper_panel(connect,default_root="MES",*,heading=True):
    import streamlit as st
    prefix="futures_tod_paper_"+default_root
    if heading: st.subheader("Performance by Time")
    st.caption("Closed worker paper fills only · fixed New York entry windows · Globex trade dates. "
               "Independent strategy simulations overlap; not a single-account portfolio.")
    from research_schedule import deferred, research_allowed, save_summary, show_summary
    now=datetime.now(timezone.utc)
    if not research_allowed(now):
        deferred(st)
        show_summary(st,prefix)
        return
    a=_select(st,connect,default_root,prefix)
    if a is None:return
    hourly=windows(a,60);half=windows(a,30);dayrows=windows(a,60,by_day=True)
    save_summary(st,prefix,f"{', '.join(a.roots)} · {a.days[0]} to {a.days[-1]}",
                 _extremes(half),now)
    if len(a.roots)==2:
        observed=a.trades
        st.caption(f"Both symbols · {len(observed)} audited closed fills · observed net "
                   f"{_usd(sum(t.net for t in observed) if observed else None)}. "
                   "Overlapping strategy simulations, not a single-account portfolio.")
    st.write("Best and worst 30-minute entry windows")
    _table(st,_extremes(half),height=178 if len(a.roots)==1 else 220)
    st.caption("Ranked only among windows with audited closed trades. Partial windows are observed results, not verified full coverage.")
    st.write("Hourly results")
    _table(st,[_stats_row(r) for r in hourly],height=340)
    tabs=st.tabs(list(a.roots)) if len(a.roots)>1 else [st.container()]
    for root,tab in zip(a.roots,tabs):
        with tab:
            _horizontal(st,hourly,root,prefix)
            _heatmap(st,dayrows,root,prefix)
    with st.expander("Strategy contribution by 30-minute entry window"):
        chosen=st.selectbox("Window (ET)",[label(k,30) for k in bin_labels(30)],key=prefix+"_strategy_window")
        cov=coverage(a,30)
        result=[]
        for strategy in STRATEGIES:
            for r in windows(a,30,strategy=strategy,cov=cov):
                if r["window"]==chosen:
                    result.append(dict(Strategy=strategy,**_stats_row(r)))
        _table(st,result,height=300)
    _reconciliation(st,a);_details(st,a,prefix);_open(st,a);_exit_table(st,a)


def _learning_row(r):
    row=_stats_row(r)
    row.pop("Verified minutes")
    row.update({"Trade sessions":r["sessions"],"Distinct signal times":r["signals"],
                "Missing signal time":r["missing_signals"],"Positive sessions":r["positive_sessions"],
                "Negative sessions":r["negative_sessions"],
                "Profit factor":f"{r['profit_factor']:.2f}" if r["profit_factor"] is not None else (
                    "No losses" if r["no_losses"] else None),
                "Worst observed session":r["worst_session"],"Worst session ($)":_money(r["worst_session_net"]),
                "Excl largest winning day ($)":_money(r["ex_best_day"]),
                "Excl largest winning signal ($)":_money(r["ex_best_signal"]),
                "Excl largest winning trade ($)":_money(r["ex_best_trade"]),
                "Largest day share (%)":_pct(100*r["best_day_share"]) if r["best_day_share"] is not None else None,
                "Largest signal share (%)":_pct(100*r["best_signal_share"]) if r["best_signal_share"] is not None else None,
                "Largest trade share (%)":_pct(100*r["best_trade_share"]) if r["best_trade_share"] is not None else None,
                "Concentration":("≥50% of positive contribution" if r["dominated"] else
                                 "Not established" if not r["closed"] or r["missing_signals"] else "Below threshold in observed sample"),
                "Research status":r["research_status"]})
    return row


def learning_panel(connect):
    import streamlit as st
    st.subheader("Time-of-Day Learning")
    st.caption("Research only · forward paper fills, not replay or backtests. No time-window filter, strategy promotion, or trading change.")
    if connect is None:
        st.info("Live saved journal unavailable in Preview mode.")
        return
    from research_schedule import deferred, research_allowed, save_summary, show_summary
    now=datetime.now(timezone.utc)
    if not research_allowed(now):
        deferred(st)
        show_summary(st,"futures_tod_learning")
        return
    a=_select(st,connect,"Both","futures_tod_learning")
    if a is None:return
    st.write("Daily and cumulative observed P/L")
    cumulative=defaultdict(int);complete=defaultdict(lambda:True);daily_rows=[]
    for r in daily(a):
        root=r["root"]
        if r["coverage"]!="Verified":complete[root]=False
        if r["net"] is not None:cumulative[root]+=r["net"]
        daily_rows.append({"Symbol":root,"Ending session date (ET)":r["day"],"Coverage":r["coverage"],
            "Daily net ($)":_money(r["net"]),"Closed":r["closed"],
            "Observed cumulative ($)":_money(cumulative[root]) if r["net"] is not None else None,
            "Cumulative coverage":"Verified" if complete[root] else "Partial/Unavailable"})
    _table(st,daily_rows,height=300)
    st.caption("Cumulative sums use known audited fills only, without filling missing dates with zero. Independent simulations can overlap.")
    strategy=st.selectbox("Study strategy",["All independent books",*STRATEGIES],key="futures_tod_study")
    name=None if strategy=="All independent books" else strategy
    cov=coverage(a,30);rows=windows(a,30,strategy=name,cov=cov)
    save_summary(st,"futures_tod_learning",f"{', '.join(a.roots)} · {a.days[0]} to {a.days[-1]} · {strategy}",
                 _extremes(rows),now)
    st.write("Best and worst fixed 30-minute windows")
    _table(st,_extremes(rows),height=220)
    if not any(r["research_status"]!="Collecting evidence" for r in rows):
        st.info(f"Collecting evidence · descriptive minimum per window: {MIN_TRADES} closed trades, "
                f"{MIN_SESSIONS} distinct trade sessions and {MIN_SIGNALS} distinct saved signal times. This does not validate a strategy.")
    st.write("Window evidence and sensitivity")
    _table(st,[_learning_row(r) for r in rows],height=380)
    st.caption("The largest winning day, shared signal-time cluster and trade are each removed separately. "
               "Shares use total positive contribution at that grouping level, not net P/L. "
               "A missing signal time prevents the signal-removal calculation. No validated improvement is asserted.")
    with st.expander("Best and worst by symbol and individual strategy"):
        table=[]
        for strategy in STRATEGIES:
            rs=windows(a,30,strategy=strategy,cov=cov)
            for root in a.roots:
                best,worst=best_worst([r for r in rs if r["root"]==root])
                for rank,row in (("Best",best),("Worst",worst)):
                    if row:table.append(dict(Strategy=strategy,Rank=rank,**_learning_row(row)))
                    else:table.append({"Strategy":strategy,"Rank":rank,"Symbol":root,
                                       "Entry window (ET)":"Unavailable","Research status":"Collecting evidence"})
        _table(st,table,height=380)
    with st.expander("Chronological development and held-out comparison"):
        split=chronological(a)
        if split is None:
            st.info("Collecting evidence · insufficient chronological sessions/fills for a held-out comparison.")
        else:
            dev,hold=split
            st.caption(f"Development {dev.days[0]}–{dev.days[-1]} · held-out {hold.days[0]}–{hold.days[-1]}. "
                       "Whole-session split; select extremes using development only, then evaluate identical windows out of sample.")
            drows=windows(dev,30,strategy=name);hrows=windows(hold,30,strategy=name)
            lookup={(r["root"],r["bin"]):r for r in hrows}
            output=[]
            for root in a.roots:
                best,worst=best_worst([r for r in drows if r["root"]==root])
                for rank,r in (("Best",best),("Worst",worst)):
                    if r:
                        test=lookup[root,r["bin"]]
                        output.append({"Symbol":root,"Development rank":rank,"Window (ET)":r["window"],
                            "Development P/L ($)":_money(r["net"]),"Development trades":r["closed"],"Dev sessions":r["sessions"],
                            "Dev coverage":r["coverage"],"Held-out P/L ($)":_money(test["net"]),"Held-out trades":test["closed"],
                            "Held-out sessions":test["sessions"],"Holdout coverage":test["coverage"],
                            "Status":"Collecting evidence" if r["research_status"]=="Collecting evidence" or
                                   not test["closed"] or test["sessions"]<5 else "Research review required"})
            _table(st,output,height=220)
            st.caption("Fixed windows and chronological testing do not correct for repeated hypothesis testing, incomplete coverage, or correlated strategy books.")
    _reconciliation(st,a);_details(st,a,"futures_tod_learning");_open(st,a);_exit_table(st,a)
