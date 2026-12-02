"""Read-only workspace and paper results for the separate Swing & LEAPS experiment."""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st

from swing_leaps import AI, SCAN, SYMBOL, after_close, scan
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


def decisions_panel(dsn,path,session,mode):
    st.subheader("Paper entry decisions")
    st.caption("Latest recorded check per ticker and rule set for this shortlist. A simulated entry stays marked Entered.")
    try:
        found=read_decisions(dsn,path,session)
    except (OSError,sqlite3.Error):
        st.info("No decision journal is available yet for this scan.")
        return
    except Exception as exc:
        if not type(exc).__module__.startswith("psycopg"):
            raise
        st.info("The decision journal is not available on this deployment yet.")
        return
    records=[p for p in found if p["mode"]==mode]
    if not records:
        st.info("No entry checks recorded for this shortlist yet. The next regular session is when shortlisted setups are evaluated.")
        return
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
    if p["mode"]=="LEAPS":
        st.caption("The weekly trend filter passed. A call can only be simulated if the broker quote and debit checks pass.")


def detail(p):
    st.write(f"**{p['symbol']} Â· {p['setup']}**")
    st.caption(f"Trigger {p['trigger']:,.2f} Â· Invalidation {p['stop']:,.2f} Â· Target {p['target']:,.2f} Â· "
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
        st.info("No qualifying contract was saved in this snapshot. New paper entries require an eligible option.")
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
    st.caption(f"Call {call['code']} Â· bid {call['bid']:.2f} / ask {call['ask']:.2f} Â· "
               f"spread {call['spread']:.1%} Â· open interest {call['open_interest']:,.0f}. "
               "At-expiry scenarios are not forecasts or executable prices. With time left, falling IV can lower the long call's value.")


@st.cache_data(ttl=300,max_entries=48,show_spinner=False)
def one_symbol(symbol,session,identity,_client):
    return scan(_client,datetime.now(timezone.utc),session,symbol)


def workspace(ticker,preview,paused,store,dsn,path,*,private_live=False,public_saved=False):
    st.caption("Automatic daily research · separate Swing and LEAPS scores · paper only")
    if not (preview or private_live or public_saved):
        st.info("Live research is disabled on this deployment. Use Preview for the sample workspace.")
        return
    if public_saved and not preview:
        private_live=False  # Public visitors can never trigger provider calls here.
    mode=st.segmented_control("Research horizon",["Swing","LEAPS"],default="Swing")
    scope=(st.radio("Candidates",["Automatic shortlist","Selected ticker"],horizontal=True)
           if preview or private_live else "Automatic shortlist")
    if not preview and public_saved:
        st.caption("Saved research and simulated decisions. Read-only; viewing this page doesn't run a scan.")
    overview=[]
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
        except (OSError,ValueError,sqlite3.Error):
            st.info("The saved research journal is unavailable on this deployment.")
            return
        except Exception as exc:
            if not type(exc).__module__.startswith("psycopg"):
                raise
        batches={payload["session"]:payload for kind,_,payload,_ in overview if kind==SCAN}
        session=st.selectbox("Saved research session",sorted(batches,reverse=True)) if len(batches)>1 else next(iter(batches),None)
        batch=batches.get(session)
    if not batch:
        st.info("No saved scan yet. Enable the optional Swing & LEAPS scheduler on the Paper worker, or use Preview.")
        return
    st.caption(f"Screener session: {batch['session']} Â· {batch['screened']} rows checked")
    candidates=[p for p in batch["candidates"] if p["mode"]==mode]
    if not preview and batch.get("created"):
        st.caption(f"Saved scan time (ET): {eastern_time(batch['created'])}")
    if not candidates:
        st.info("No eligible setups for this horizon. No trade is a valid outcome.")
        if batch.get("facts") and (preview or not public_saved):
            st.caption("Selected ticker's last completed screener snapshot")
            st.dataframe([batch["facts"]],hide_index=True,width="stretch")
    else:
        table=[]
        for p in candidates:
            result={"Ticker":p["symbol"],"Setup":p["setup"],"Score (not win probability)":p["score"],
                    "Trigger":p["trigger"],"Invalidation":p["stop"],"Target":p["target"]}
            if preview or not public_saved:
                result.update({"Rel. volume":p["rvol"],"1m vs SPY (pts)":p["relative_to_spy"],
                               "1m vs sector (pts)":p["relative_to_sector"],"5-day flow (%)":p["flow"]})
            table.append(result)
        st.dataframe(table,hide_index=True,width="stretch")
        for p in candidates:
            with st.expander(f"{p['symbol']} · research and catalysts",expanded=len(candidates)==1):
                (public_detail if public_saved and not preview else detail)(p)
    if not preview and scope=="Automatic shortlist":
        decisions_panel(dsn,path,batch["session"],mode)
    review=next(((date,row["slot"],outcome) for kind,date,row,outcome in overview
                 if kind==AI and outcome and date>=batch["session"]),None)
    if review and (preview or not public_saved):
        dt,slot,result=review
        with st.expander(f"OpenAI shortlist review Â· {dt} Â· {slot}"):
            if result["status"]=="ready":
                st.text(f"{result['decision']}: {result['summary']}")
            else:
                st.caption(result.get("issue","Review unavailable."))


def paper_view(connect,symbol=None,*,preview=False):
    with st.expander("Swing & LEAPS paper experiments"):
        st.caption("Separate from intraday. New Swing and LEAPS entries use options only, with post-trigger broker quotes and fees. "
                   "Historical share simulations remain labeled. No real orders.")
        if preview:
            st.info("Preview: the worker saves simulated tracks when enabled. No demo fills count toward their performance.")
            return
        try:
            db=connect()
            try:
                q="SELECT payload FROM qd_swing_paper"
                raw=db.execute(q).fetchall()
            finally:
                db.close()
        except (OSError,sqlite3.Error):
            raw=[]
        except Exception as exc:
            if not type(exc).__module__.startswith("psycopg"):
                raise
            raw=[]
        records=[p for (x,) in raw if not symbol or (p:=json.loads(x))["symbol"]==symbol] if symbol else [json.loads(x) for (x,) in raw]
        if not records:
            st.info("No simulated Swing or LEAPS entries in this selection yet.")
            return
        for mode in ("Swing","LEAPS"):
            for version in ("Baseline","News filtered"):
                group=[p for p in records if p["mode"]==mode and p["variant"]==version]
                options=[p for p in group if p.get("option_code")]
                prior=sum(bool(p.get("share_entry")) for p in group)
                returns=[p["option_return_pct"] for p in options if "option_return_pct" in p]
                if group:
                    st.caption(f"{mode} · {version}: {len(options)} option entries, {len(returns)} option exits"
                               +(f", average option return {sum(returns)/len(returns):+.2f}%" if returns else "")
                               +(f"; {prior} historical share simulations" if prior else ""))
        st.dataframe([{"Ticker":p["symbol"],"Book":p["mode"],"Rule set":p["variant"],"State":p["state"],"Entry type":"Option only" if p.get("instrument")=="option" else "Historical share simulation"+(" + option" if p.get("option_code") else ""),
            "Option":p.get("option_code"),"Option entry time (ET)":eastern_time(p.get("option_opened")),
            "Share entry time (ET)":eastern_time(p["opened"]) if p.get("share_entry") is not None else "",
            "Expiry":p.get("option_expiry"),"Strike":p.get("option_strike"),"Entry premium":p.get("option_entry"),
            "Shares entry":p.get("share_entry"),"Share exit time (ET)":eastern_time(p.get("share_closed")),
            "Shares exit":p.get("share_exit"),"Shares return %":p.get("share_return_pct"),
            "Option exit time (ET)":eastern_time(p.get("option_closed")),
            "Option net P/L":p.get("option_pnl"),"Exit reason":p.get("exit_reason")}
            for p in sorted(records,key=lambda p:p["opened"],reverse=True)[:200]],hide_index=True,width="stretch")
