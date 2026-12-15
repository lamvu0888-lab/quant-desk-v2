"""Read-only workspace and paper results for the separate Swing & LEAPS experiment."""
import hashlib
import json
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import streamlit as st

from data_utils import DataError
from market_session import ET, calendar, rth_bounds
from paper_limits import DAILY_STOP
from swing_leaps import AI, HALT, MAX_OPEN_OPTION_DEBIT, SCAN, SYMBOL, VARIANTS, after_close, scan
from tradytics_feed import FeedError
from terminal_data import eastern_timestamp as eastern_time


def read_connection(dsn,path):
    if dsn:
        import psycopg
        return psycopg.connect(dsn,connect_timeout=4,options="-c statement_timeout=4500 -c default_transaction_read_only=on")
    return sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)


def read_rows(dsn,path):
    db=read_connection(dsn,path)
    try:
        arg="?" if isinstance(db,sqlite3.Connection) else "%s"
        result=db.execute(f"SELECT kind,scope,payload,outcome FROM qd25_observation WHERE symbol='DESK' "
                          f"AND kind IN ({arg},{arg}) ORDER BY origin DESC LIMIT 20",(SCAN,AI))
        return [(kind,scope,json.loads(payload),json.loads(outcome) if outcome else None)
                for kind,scope,payload,outcome in result]
    finally:
        db.close()


def read_decisions(dsn,path,scan_session):
    db=read_connection(dsn,path)
    try:
        arg="?" if isinstance(db,sqlite3.Connection) else "%s"
        rows=db.execute("SELECT payload FROM qd_swing_decision WHERE scan_session="+arg+
                        " ORDER BY id LIMIT 40",(scan_session,))
        return [json.loads(row[0]) for row in rows]
    finally:
        db.close()


def scan_context(session, batches, now):
    """Use the same next regular session and polling window as the worker."""
    try:
        expected = str(after_close(now))
        entry_day = calendar().next_session(session).date()
        opening, _ = rth_bounds(entry_day)
    except (ValueError, TypeError, DataError):
        st.warning("Session dates unavailable. The age of this scan is unverified.")
        return None, None
    if session < expected:
        if expected not in batches:
            st.warning(f"Historical scan · No scan saved for {expected} in the available history.")
        else:
            st.caption(f"Historical scan · Latest expected session {expected}")
    start, end = opening + timedelta(minutes=15), opening + timedelta(hours=2)
    phase = "upcoming" if now < start else "ended" if now > end else "in progress"
    st.caption(f"Entry checks · {entry_day} · {start.astimezone(ET):%H:%M}–{end.astimezone(ET):%H:%M} ET · {phase}")
    return str(entry_day), phase


def call_status(plan):
    if (plan.get("contracts") or {}).get("call"):
        return "Shortlisted"
    if plan.get("contract_status") == "available":
        return "No qualifying call"
    return "Chain unavailable" if plan.get("contract_status") else "Not recorded"


def watchlist_coverage(batch, mode, candidates):
    """Describe the saved scope. Never reconstruct a historic screen from today's list."""
    symbols = batch.get("universe")
    if not symbols:
        from focus_universe import eligible_symbols
        st.caption("Prior broader watchlist · Read-only history. New entries are limited to the current watchlist.")
        allowed = eligible_symbols(mode)
        overlap = [p["symbol"] for p in candidates if p["symbol"] in allowed]
        if candidates:
            st.caption(f"On the current {mode} watchlist · " + (", ".join(overlap) or "None of these tickers"))
        return
    eligible = set(symbols) - {"SPX"}
    observed = eligible.intersection(batch.get("observed_symbols", ()))
    shortlist = {p["symbol"] for p in candidates}
    reasons = batch.get("scan_blocks", {}).get(mode, {})
    st.caption(f"{len(symbols)} symbols · {len(observed)} of {len(eligible)} stock and ETF rows available · "
               f"{len(shortlist)} shortlisted for {mode}")
    with st.expander(f"{mode} watchlist coverage", expanded=not candidates):
        st.caption("SPX is an index without a stock screener row. LEAPS screens equities only.")
        rows = []
        for symbol in symbols:
            if symbol in shortlist:
                result = "Shortlisted"
            elif reasons.get(symbol):
                result = reasons[symbol]
            elif symbol == "SPX":
                result = "Index · no stock screener row"
            elif mode == "LEAPS" and symbol in ("SPY", "QQQ"):
                result = "Equities only"
            else:
                result = "Missing screener row" if symbol not in observed else "Reason unavailable"
            rows.append({"Ticker": symbol, "Screening result": result})
        st.dataframe(rows, hide_index=True, width="stretch")


def decisions_panel(dsn, path, session, mode, candidates, phase):
    st.subheader("Paper entry decisions")
    try:
        found=read_decisions(dsn,path,session)
    except Exception as exc:
        if not isinstance(exc, (OSError, ValueError, sqlite3.Error)) and not type(exc).__module__.startswith("psycopg"):
            raise
        st.warning("The decision journal is unavailable. Entry outcomes are unverified.")
        return
    records=[p for p in found if p["mode"]==mode]
    if not records:
        if phase == "upcoming":
            st.info(f"{mode} checks are scheduled for the upcoming entry window.")
        else:
            st.info(f"No recorded checks for this {mode} shortlist. Entry outcomes are unverified.")
        return
    counts = Counter("Historical share entry" if p["result"] == "Entered" and p.get("share_entry") is not None
                     else p["result"] for p in records)
    st.caption(f"{mode} · Latest recorded decisions · " +
               " · ".join(f"{reason} × {n}" for reason, n in counts.items()))
    expected = {(p["symbol"], rule) for p in candidates for rule in ("Baseline", "News filtered")}
    missing = expected - {(p["symbol"], p["variant"]) for p in records}
    if missing:
        st.caption("No recorded check for " + ", ".join(f"{ticker} ({rule})" for ticker, rule in sorted(missing)))
    if phase == "ended" and any(reason.startswith("Waiting") for reason in counts):
        st.caption("The entry window ended. Waiting rows show the last saved blocker. No later decision was recorded.")
    st.dataframe([{"Ticker":p["symbol"],"Paper book":p["variant"],"Decision":p["result"],
                   "Why":p["reason"] + (f" ({p['catalyst']})" if p.get("catalyst") else ""),
                   "Last change (ET)":eastern_time(p["evaluated"]),
                   "Option contract":p.get("option_code"),"Option fill time (ET)":eastern_time(p.get("option_opened")),
                   "Expiry":p.get("option_expiry"),"Strike":p.get("option_strike"),
                   "Option premium":p.get("option_entry"),"Loss budget":p.get("loss_budget_usd"),
                   "Loss budget source":p.get("loss_budget_source"),"Option check":p.get("option_check"),
                   "Historical simulated share fill":p.get("share_entry"),"Underlying entry bar open":p.get("entry_open")} for p in records],hide_index=True,width="stretch")


def demo():
    p=dict(symbol="DEMO",name="Synthetic example",mode="Swing",score=80,setup="Daily high breakout and hold",
           trigger=102,stop=97,target=112,max_entry=103.75,relative_to_sector=2.0,relative_to_spy=1.7,
           rvol=1.7,flow=8.0,dark_pool_relative=1.1,earnings="",news=[],news_status="sample",fundamentals={})
    return dict(session="Preview",created="Synthetic sample",screened=0,candidates=[p,{**p,"mode":"LEAPS",
                "setup":"Longer-term trend continuation","contracts":{},"fundamentals":{"operating_margin_pct":18.4}}])


def public_detail(p):
    st.write(f"**{p['symbol']} · {p['setup']}**")
    st.caption(f"Trigger {p['trigger']:,.2f} · Invalidation {p['stop']:,.2f} · Target {p['target']:,.2f} · "
               f"Highest simulated entry {p['max_entry']:,.2f}")
    if p.get("earnings"):
        st.caption("Earnings flagged in the research. The paper worker checks the calendar before considering an entry.")
    categories=sorted({n["category"] for n in p.get("news",[])})
    if categories:
        st.caption("Catalyst categories identified by Quant Desk: "+", ".join(categories))
    elif p.get("news_status")=="available":
        st.caption("No matching catalyst recorded in the saved research.")
    else:
        st.caption("News coverage was not available for this saved snapshot.")
    if p["mode"]=="LEAPS" and p.get("weekly_trend"):
        st.caption("The weekly trend filter passed. A call still needs an eligible broker quote and sufficient debit capacity.")


def detail(p):
    st.write(f"**{p['symbol']} · {p['setup']}**")
    st.caption(f"Trigger {p['trigger']:,.2f} · Invalidation {p['stop']:,.2f} · Target {p['target']:,.2f} · "
               f"Highest simulated entry {p['max_entry']:,.2f}")
    st.caption(f"Upcoming earnings from scan: {p['earnings'] or 'not listed'}. The paper worker checks the calendar separately.")
    st.caption("Relative strength compares one-month return against SPY and available sector peers. Flow and dark-pool activity are context, not entry triggers.")
    if p.get("signals"):
        st.dataframe([{"Signal time (ET)":eastern_time(item.get("time")),
                       "Side":item.get("side"),"Pattern":item.get("pattern")}
                      for item in p["signals"]],hide_index=True,width="stretch")
    elif p.get("signals_status","available")!="available":
        st.caption("Tradytics signal coverage unavailable for this scan.")
    if p["news"]:
        st.dataframe([{"Published (ET)":eastern_time(n["time"]),"Catalyst":n["category"],"Headline":n["title"],"Publisher":n["source"],
                       "Original":n["url"]} for n in p["news"]],hide_index=True,width="stretch",
                       column_config={"Original":st.column_config.LinkColumn("Original")})
    else:
        st.caption("News: "+("No matching recent headlines." if p["news_status"]=="available" else p["news_status"]+"."))
    if p["mode"]=="LEAPS":
        st.caption("Confirmed weekly filter: "+p.get("weekly_trend","synthetic example"))
        st.dataframe([p["fundamentals"]],hide_index=True,width="stretch")
    ideas=p.get("contracts") or {}
    call=ideas.get("call")
    spread=ideas.get("spread")
    if not call:
        st.info("No call was saved in this snapshot. New paper entries require an eligible option.")
        return
    comparisons=[{"Structure":"Long call (100 multiplier)","Entry reference":call["ask"]*100,"Max loss (underlying to zero)":call["cost"],
         "Expiration break-even":call["breakeven"],"Underlying at target: gross expiry P/L":round(100*(max(0,p["target"]-call["strike"])-call["ask"]),2),
         "Flat at expiration: gross P/L":round(100*(max(0,p["trigger"]-call["strike"])-call["ask"]),2)}]
    if spread:
        def sp(spot):
            l,s=spread["long"]["strike"],spread["short"]["strike"]
            return round(100*(max(0,spot-l)-max(0,spot-s)-spread["debit"]),2)
        comparisons.append({"Structure":"Call debit spread (research only)","Entry reference":spread["debit"]*100,
            "Max loss (underlying to zero)":spread["max_loss"],"Expiration break-even":spread["breakeven"],
            "Underlying at target: gross expiry P/L":sp(p["target"]),"Flat at expiration: gross P/L":sp(p["trigger"])})
    st.dataframe(comparisons,hide_index=True,width="stretch")
    if call.get("vega") is not None and call["vega"] >= 0:
        drop=min(100*call["ask"],500*call["vega"])
        st.caption(f"At the same stock price and time, a 5-point IV drop has an approximate first-order "
                   f"impact of -${drop:,.2f} per long call. This is a sensitivity, not a price quote.")
    st.caption(f"Call {call['code']} · bid {call['bid']:.2f} / ask {call['ask']:.2f} · "
               f"spread {call['spread']:.1%} · open interest {call['open_interest']:,.0f}. "
               "At-expiry scenarios are not forecasts or executable prices. With time left, falling IV can lower the long call's value.")


@st.cache_data(ttl=300,max_entries=48,show_spinner=False)
def one_symbol(symbol,session,identity,_client):
    return scan(_client,datetime.now(timezone.utc),session,symbol)


def workspace(ticker,preview,paused,store,dsn,path,*,private_live=False,public_saved=False):
    st.caption("Automatic daily research · separate Swing and LEAPS scores · paper only")
    st.caption(f"Swing and LEAPS share ${MAX_OPEN_OPTION_DEBIT:,} open debit including entry fees and a "
               f"${abs(DAILY_STOP):,} daily loss halt per independent rule book.")
    if not (preview or private_live or public_saved):
        st.info("Live research is disabled on this deployment. Use Preview for the sample workspace.")
        return
    if public_saved and not preview:
        private_live=False  # Public visitors can never trigger provider calls here.
    mode=st.segmented_control("Research horizon",["Swing","LEAPS"],default="Swing")
    if not mode:
        st.info("Choose Swing or LEAPS to view that horizon.")
        return
    scope=(st.radio("Candidates",["Automatic shortlist","Selected ticker"],horizontal=True)
           if preview or private_live else "Automatic shortlist")
    if not preview and public_saved:
        st.caption("Saved research and simulated decisions. This read-only view does not run a scan.")
    overview=[]
    entry_day = phase = None
    if preview:
        batch=demo()
    elif scope=="Selected ticker":
        if not SYMBOL.fullmatch(ticker) or not store or not store.client.configured or paused:
            st.info("Choose a supported stock or ETF with Tradytics configured and requests unpaused.")
            return
        state_key="swing_lookup:"+ticker
        if st.button(f"Research {ticker}",key="swing_research"):
            try:
                identity=hashlib.sha256(f"{id(store.client)}".encode()).hexdigest()
                st.session_state[state_key]=one_symbol(ticker,after_close(datetime.now(timezone.utc)),identity,store.client)
            except FeedError as exc:
                st.warning(f"Tradytics research: {exc.status}. No trade is generated.")
        batch=st.session_state.get(state_key)
    else:
        try:
            overview=read_rows(dsn,path)
        except Exception as exc:
            if not isinstance(exc, (OSError, ValueError, sqlite3.Error)) and not type(exc).__module__.startswith("psycopg"):
                raise
            st.warning("The saved research journal is unavailable on this deployment.")
            return
        batches = {}
        for kind, _, payload, _ in overview:
            if kind == SCAN:
                batches.setdefault(payload["session"], payload)  # newest first
        session=st.selectbox("Saved research session",sorted(batches,reverse=True)) if len(batches)>1 else next(iter(batches),None)
        batch=batches.get(session)
    if not batch:
        st.info("No saved scan in the available history." if scope == "Automatic shortlist" else "No saved ticker research yet.")
        return
    st.caption(f"Screener session: {batch['session']}")
    candidates=[p for p in batch["candidates"] if p["mode"]==mode]
    if not preview and batch.get("created"):
        st.caption(f"Saved scan time (ET): {eastern_time(batch['created'])}")
    if not preview and scope == "Automatic shortlist":
        entry_day, phase = scan_context(batch["session"], batches, datetime.now(timezone.utc))
        watchlist_coverage(batch, mode, candidates)
    weekly = batch.get("weekly_coverage") if mode == "LEAPS" else None
    if weekly and weekly.get("checked"):
        if weekly.get("unavailable"):
            st.warning(f"Weekly trend unavailable for {weekly['unavailable']} of {weekly['checked']} LEAPS candidates.")
        st.caption(f"Weekly trend · {weekly['passed']} passed · {weekly['checked'] - weekly['unavailable'] - weekly['passed']} failed")
    elif weekly and weekly.get("checked") == 0:
        st.caption("No candidates reached the weekly trend check.")
    if not candidates:
        st.info(f"No {mode} candidates saved for this session.")
        if mode == "LEAPS" and weekly is None:
            st.caption("Weekly data coverage was not recorded. The reason for the empty shortlist is unverified.")
        if batch.get("facts") and (preview or not public_saved):
            st.caption("Selected ticker's last completed screener snapshot")
            st.dataframe([batch["facts"]],hide_index=True,width="stretch")
    else:
        if not preview:
            unavailable = sum(call_status(p) == "Chain unavailable" for p in candidates)
            if unavailable:
                st.warning(f"{mode} · Option chain unavailable at scan for {unavailable} of {len(candidates)} candidates. "
                           "This is a research snapshot. A separate entry check is required.")
        table=[]
        for p in candidates:
            result={"Ticker":p["symbol"],"Score (not win probability)":p["score"]}
            if not preview:
                result["Call at scan"] = call_status(p)
            result.update({"Setup":p["setup"],"Trigger":p["trigger"],"Invalidation":p["stop"],"Target":p["target"]})
            if preview or not public_saved:
                result.update({"Rel. volume":p["rvol"],"1m vs SPY (pts)":p["relative_to_spy"],
                               "1m vs sector (pts)":p["relative_to_sector"],"5-day flow (%)":p["flow"]})
            table.append(result)
        st.dataframe(table,hide_index=True,width="stretch")
        for p in candidates:
            with st.expander(f"{p['symbol']} · research and catalysts",expanded=len(candidates)==1):
                (public_detail if public_saved and not preview else detail)(p)
    if candidates and not preview and scope=="Automatic shortlist":
        decisions_panel(dsn,path,batch["session"],mode,candidates,phase)
    slots = {(batch["session"], "close"), (entry_day, "morning")}
    review=next(((date,row["slot"],outcome) for kind,date,row,outcome in overview
                 if kind==AI and outcome and (date,row.get("slot")) in slots),None)
    if review and (preview or not public_saved):
        dt,slot,result=review
        with st.expander(f"OpenAI shortlist review · {dt} · {slot}"):
            if result["status"]=="ready":
                st.text(f"{result['decision']}: {result['summary']}")
            else:
                st.caption(result.get("issue","Review unavailable."))


def paper_view(connect,symbol=None,*,preview=False):
    with st.expander("Swing & LEAPS paper experiments"):
        st.caption(f"Each rule book shares ${MAX_OPEN_OPTION_DEBIT:,} open debit including entry fees and a ${abs(DAILY_STOP):,} "
                   "daily loss halt across Swing and LEAPS. A halt blocks new entries for the session. Exit checks continue. "
                   "Historical share simulations remain labeled. No real orders.")
        if preview:
            st.info("Preview: the worker saves simulated tracks when enabled. No demo fills count toward their performance.")
            return
        try:
            db=connect()
            try:
                q="SELECT payload FROM qd_swing_paper"
                records = [json.loads(x) for (x,) in db.execute(q)]
                arg = "?" if isinstance(db, sqlite3.Connection) else "%s"
                try:
                    halted = {json.loads(raw)["variant"] for (raw,) in db.execute(
                        f"SELECT payload FROM qd25_observation WHERE symbol='DESK' AND kind={arg} AND scope={arg}",
                        (HALT,str(datetime.now(ET).date())))}
                except Exception as exc:
                    if not isinstance(exc, (ValueError, KeyError, sqlite3.Error)) and not type(exc).__module__.startswith("psycopg"):
                        raise
                    halted = None
            finally:
                db.close()
        except Exception as exc:
            if not isinstance(exc, (OSError, ValueError, sqlite3.Error)) and not type(exc).__module__.startswith("psycopg"):
                raise
            st.warning("The Swing & LEAPS ledger is unavailable. Entry totals and results are unverified.")
            return
        if halted is None:
            st.caption("Today's Swing and LEAPS loss halt status is unavailable.")
        elif halted:
            st.warning("Daily loss halt active for " + ", ".join(v for v in VARIANTS if v in halted)
                       + ". New entries in these books are paused through the ET session.")
        if symbol:
            records = [p for p in records if p["symbol"] == symbol]
        if not records:
            st.info("No simulated Swing or LEAPS entries in this selection yet.")
            return
        for mode in ("Swing","LEAPS"):
            for version in ("Baseline","News filtered"):
                group=[p for p in records if p["mode"]==mode and p["variant"]==version]
                options = [p for p in group if p.get("instrument") == "option" and p.get("option_code")
                           and p.get("option_opened") and p.get("option_entry")]
                prior = sum(p.get("share_entry") is not None for p in group)
                pending = sum(p["state"] == "OPEN" and bool(p.get("exit_signal_at"))
                              and not p.get("option_closed") for p in options)
                closed = [p for p in options if p["state"] == "CLOSED" and p.get("option_closed")]
                returns = [p["option_return_pct"] for p in closed if p.get("option_return_pct") is not None]
                if group:
                    st.caption(f"{mode} · {version} · {len(options)} option-only entries · {len(closed)} exits"
                               +(f" · {pending} pending exit" + ("s" if pending > 1 else "") if pending else "")
                               +(f" · average option return {sum(returns)/len(returns):+.2f}%" if returns else "")
                               +(f" · {prior} historical share simulations excluded" if prior else ""))
        st.dataframe([{"Ticker":p["symbol"],"Book":p["mode"],
            "Entry type":"Option only" if p.get("instrument")=="option" else "Historical share simulation"+(" + option" if p.get("option_code") else ""),
            "Rule set":p["variant"],"State":p["state"],
            "Option":p.get("option_code"),"Option entry time (ET)":eastern_time(p.get("option_opened")),
            "Share entry time (ET)":eastern_time(p["opened"]) if p.get("share_entry") is not None else "",
            "Expiry":p.get("option_expiry"),"Strike":p.get("option_strike"),"Entry premium":p.get("option_entry"),
            "Shares entry":p.get("share_entry"),"Share exit time (ET)":eastern_time(p.get("share_closed")),
            "Shares exit":p.get("share_exit"),"Shares return %":p.get("share_return_pct"),
            "Exit signal (ET)":eastern_time(p.get("exit_signal_at")),
            "Option exit time (ET)":eastern_time(p.get("option_closed")),
            "Option net P/L":p.get("option_pnl"),"Exit reason":p.get("exit_reason")}
            for p in sorted(records,key=lambda p:p["opened"],reverse=True)[:200]],hide_index=True,width="stretch")
