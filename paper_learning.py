"""Saved after-close outcomes of frozen paper decisions; no retrospective fills or rule promotion."""
from collections import Counter
from footprint_policy import DISABLED as FOOTPRINT_DISABLED, footprint_enabled
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re

from data_utils import records
from instrument_universe import is_security
from kli_review import valid_bar
from market_session import active_session, calendar, rth_bounds
from paper_evidence import EVENT, setup_review
from terminal_data import numeric, positive, price_bars, time_or_none
from tradytics_feed import Feed, FeedError, Snapshot
from v3_provenance import display_only

KIND = "paper_learning_review"
HISTORY = "paper_cash_history"
VERSION = "paper-replay.3"
MINUTE = timedelta(minutes=1)


def _cash_history(journal, symbol, day, source, now, schwab, webull):
    for saved in journal.records(symbol,HISTORY,scope=day,limit=12):
        p = saved["payload"]
        if p.get("source") == source and p.get("complete") and p.get("label_only") is True:
            return p["bars"], "saved", False
    opened, closed = rth_bounds(day)
    if source == "Schwab" and schwab is not None:
        snap = schwab.client.get("history",symbol=symbol,session=day)
        if snap.meta.get("source") != source or snap.meta.get("symbol") != symbol or display_only(snap.meta):
            raise ValueError("Historical cash source unverified")
        rows = snap.data.get("candles",[])
    elif source == "Webull" and webull is not None:
        from webull_feed import WebullFeedStore, _symbol_in_payload, category_for
        adapter = webull._client()
        raw = WebullFeedStore._background_request(webull,"Paper replay cash history",adapter.data.market_data.get_batch_history_bar,
            symbols=[symbol],category=category_for(symbol,webull.settings.category),
            timespan="M1",count="1200",real_time_required=False,trading_sessions="RTH",
            start_time=int(opened.timestamp()*1000),end_time=int(closed.timestamp()*1000))
        if not _symbol_in_payload(raw,symbol) or webull.settings.endpoint != "api.webull.com":
            raise ValueError("Historical cash identity unverified")
        snap = Snapshot(records(raw,symbol),{"symbol":symbol,"source":source},datetime.now(timezone.utc))
        rows = price_bars(Feed(snap),symbol,max(now,snap.received_at))
    else:
        return [], "recorded scan bars only", False
    by_time, chart_weights = {}, {}
    duplicates = set()
    for row in rows:
        at = time_or_none(row.get("time_utc"))
        if (not at or at.second or at.microsecond or not opened <= at < closed or not valid_bar(row)
                or row.get("forming") or row.get("closed") is False):
            continue
        bar = {"time_utc":at.isoformat(),**{k:row[k] for k in ("open","high","low","close")},"closed":True}
        # Preserve observed ETF weights for future chart comparisons. The cash
        # index has no share volume. Never manufacture a missing minute VWAP.
        if symbol in ("SPY", "QQQ"):
            size, avg = numeric(row.get("volume")), positive(row.get("vwap"))
            weight = [size, avg if avg and bar["low"] <= avg <= bar["high"] else None]
            if size is None or size < 0 or (at in by_time and chart_weights.get(bar["time_utc"]) != weight):
                chart_weights.pop(bar["time_utc"], None)
            else:
                chart_weights[bar["time_utc"]] = weight
        if at in by_time and by_time[at] != bar:
            duplicates.add(at)
        by_time[at] = bar
    bars = [by_time[t] for t in sorted(by_time) if t not in duplicates]
    complete = len(bars) == (closed-opened)//MINUTE
    if complete:
        journal.insert(f"{HISTORY}:{symbol}:{source}:{day}",symbol,HISTORY,day,max(now,snap.received_at),
            dict(source=source,symbol=symbol,session=day,label_only=True,complete=True,
                 received_at=snap.received_at.isoformat(),bars=bars,chart_weights=chart_weights))
    return bars, "complete historical session" if complete else "incomplete historical session", not complete


def _windows(rows, outcome):
    """Collapse overlapping same-family, same-direction favorable/losing evaluations for display."""
    selected, until = [], {}
    for row in sorted(rows,key=lambda r:r["time_et"]):
        if (row["underlying_path"] != outcome or (numeric(row.get("score")) or 0) < 60
                or row.get("phase") not in ("setup rejected", "option ranking rejected")):
            continue
        at = time_or_none(row["time_et"])
        key = row["family"], row["source"], row["direction"]
        if key in until and at < until[key]:
            continue
        until[key] = at + row["hold_minutes"]*MINUTE
        selected.append(row)
    return selected


def _schwab_scans(scans):
    """Count actual intraday worker observations, never invent after-close quotes."""
    from schwab_profile import BARS, LIVE, LABEL
    prices, samples, volume = Counter(), Counter(), Counter()
    for _, scan in scans:
        peer = scan.get("schwab_peer") or {}
        if peer.get("price") in ("streamed futures bars","sampled futures return"):
            prices[peer["price"]] += 1
        if peer.get("cvd") in ("Level One","REST"):
            samples[peer["cvd"]] += 1
        profile = (scan.get("profile_shadow") or {}).get("volume_source")
        if profile in (BARS, LIVE, LABEL):
            volume[profile] += 1
    return dict(scans=len(scans), peer_price=dict(prices), estimated_cvd=dict(samples), volume_profile=dict(volume))


def _futures_probe(journal, webull, day, now, scans=()):
    """A post-close read verifies the deployed decoder without authorizing any entry."""
    saved = journal.records("SPX","paper_futures_health",scope=day,limit=1)
    use_footprint = footprint_enabled()
    if (saved and saved[0]["payload"].get("version")==VERSION
            and saved[0]["payload"].get("footprint_enabled")==use_footprint and not saved[0]["payload"].get("retry")):
        return saved[0]["payload"]
    result = {"label_only":True,"session":day,"version":VERSION,"footprint_enabled":use_footprint}
    if scans:
        result["schwab_session"] = _schwab_scans(scans)
    if webull is None:
        return result if scans else {}
    for root in ("ES","MES"):
        value = {"price":"unavailable","footprint":"unavailable" if use_footprint else FOOTPRINT_DISABLED}
        try:
            snap = webull._read_futures((root,day))[root,day]
            if (not display_only(snap.meta) and snap.meta.get("delay_minutes") == 0
                    and snap.meta.get("symbol") == snap.data.get("contract") and snap.data.get("points")):
                value.update(price="verified",contract=snap.data["contract"],minutes=len(snap.data["points"]),
                             latest_close=snap.data["points"][-1]["time"])
                if use_footprint:
                    key = snap.data["contract"],day
                    fp = webull._read_futures_footprint(key)[key]
                    value["footprint"] = ("access denied" if isinstance(fp,FeedError) and fp.status=="FOOTPRINT ACCESS DENIED" else
                                          "unavailable" if isinstance(fp,FeedError) else "observed" if fp.data.get("points") else "no finalized minutes")
        except Exception as exc:
            from futures_proxy import webull_price_denial
            value["error_type"] = type(exc).__name__
            status = re.search(r"\bHTTP ([1-5][0-9]{2})\b",str(exc))
            if status:
                value["http_status"] = int(status[1])
            if stage := webull_price_denial(exc):
                value.update(price="Webull access denied", request=stage)
        result[root] = value
    result["retry"] = any(v.get("price")!="verified" and v.get("http_status") not in (401,403)
                          or v.get("footprint")=="unavailable" and v.get("error_type")=="BudgetPause"
                          for v in (result["ES"],result["MES"]))
    identity = f"paper-futures-health:{VERSION}:{day}"
    if saved:
        identity += ":"+hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()[:16]
    journal.insert(identity,"SPX","paper_futures_health",day,
                   max(now,datetime.now(timezone.utc)),result)
    return result


def run(journal, now, permissions, *, schwab=None, webull=None):
    """Paper permission authorizes diagnostics; history + ML separately authorize model learning."""
    symbols = tuple(dict.fromkeys(s for key in ("paper","history") for s in permissions.get(key,()) if is_security(s)))
    if not symbols:
        return {}
    day = active_session(now)
    days = calendar().sessions_in_range(calendar().session_offset(str(day),-2),str(day))
    health = {}
    for session in days:
        scope = str(session.date())
        if now < rth_bounds(scope)[1] + 15*MINUTE:
            continue
        for symbol in symbols:
            prior = journal.records(symbol,KIND,scope=scope,limit=1)
            if prior and prior[0]["payload"].get("version") == VERSION and not prior[0]["payload"].get("retry_backfill"):
                if scope == str(day):
                    health[symbol] = {"status":"saved","report_at":prior[0]["origin"]}
                continue
            scans = [(time_or_none(r["origin"]),r["payload"]) for r in journal.records(symbol,EVENT,scope=scope,limit=6000)
                     if not display_only(r["payload"]) and r["payload"].get("source") in ("Schwab","Webull","Tradytics")]
            scans = sorted(((at,p) for at,p in scans if at),key=lambda item:item[0])
            if not scans:
                if scope == str(day):
                    health[symbol] = {"status":"no recorded paper scans"}
                continue
            futures = _futures_probe(journal,webull,scope,now,scans) if symbol=="SPX" and scope==str(day) else {}
            histories, coverage, retry = {}, {}, bool(futures.get("retry"))
            for source in sorted({p["source"] for _,p in scans}):
                try:
                    bars, status, incomplete = _cash_history(journal,symbol,scope,source,now,schwab,webull)
                    histories[source] = bars
                    coverage[source] = dict(status=status,minutes=len(bars))
                    retry |= incomplete
                except Exception as exc:
                    # Keep private provider messages out of saved diagnostics. A failed
                    # history fetch leaves the original observations available for replay.
                    coverage[source] = dict(status="backfill failed",error_type=type(exc).__name__,minutes=0)
                    retry = True
            rows = setup_review(scans,future_bars=histories)
            states, pressure = Counter(), Counter()
            for _,p in scans:
                states.update((str(c.get("candle_state") or "Unknown") for c in p.get("cash",[]) if c.get("source")==p["source"]))
                pressure.update(str(v.get("state") or "missing") for v in p.get("pressure",{}).values())
            ml, history = symbol in permissions.get("ml",()), symbol in permissions.get("history",())
            learning = {"status":"collecting" if ml and history else "disabled" if not ml else "blocked",
                        "history_enabled":history,"ml_enabled":ml,
                        "reason":"Prospective observations are required for model validation." if ml and history else
                                 "Ticker ML permission is disabled." if not ml else "Ticker history permission is disabled.",
                        "promotion":False}
            report = dict(version=VERSION,session=scope,symbol=symbol,scan_count=len(scans),
                outcomes=dict(Counter(r["underlying_path"] for r in rows)),setups=rows,
                opportunity_windows=_windows(rows,"target_first"),avoided_loss_windows=_windows(rows,"stop_first"),
                cash_states=dict(states),pressure_states=dict(pressure),backfill=coverage,retry_backfill=retry,
                futures_probe=futures,
                option_profitability="unverified",learning=learning,
                metric="Frozen setup price barriers only. Overlapping evaluations are not independent trades; no option fills or profits inferred.")
            ident = f"{KIND}:{VERSION}:{symbol}:{scope}"
            if prior:
                ident += ":"+hashlib.sha256(json.dumps([coverage,futures],sort_keys=True).encode()).hexdigest()[:16]
            saved_at = max(now,datetime.now(timezone.utc)) if schwab or webull else now
            journal.insert(ident,symbol,KIND,scope,saved_at,report)
            if scope == str(day):
                health[symbol] = {"status":"retrying backfill" if retry else "saved","scan_count":len(scans),
                                  "setups":len(rows),"report_at":saved_at.isoformat(),"learning":learning}
    if health:
        with journal.connection() as db:
            journal._insert(db,"paper-learning-health:"+now.isoformat(),"DESK","paper_learning_health",str(day),now,
                            {"version":VERSION,"tickers":health})
    return health


def render_report(report):
    import streamlit as st
    st.write(f"{report['symbol']} · {report['scan_count']} saved scans · {len(report['setups'])} frozen setup evaluations")
    st.caption(report["metric"])
    st.write("Price replay outcomes",report["outcomes"])
    st.caption(f"Learning: {report['learning']['status']}. {report['learning']['reason']}")
    windows = report.get("opportunity_windows",[])
    if windows:
        st.write("Rejected setups that reached their price target first")
        st.dataframe([{k:r.get(k) for k in ("time_et","family","setup","direction","score","entry","target","stop","gate")}
                      for r in windows],hide_index=True,width="stretch")
    st.caption("Option profitability remains unverified without contemporaneous executable option quotes.")
    if report.get("setups"):
        with st.expander("All frozen setup outcomes"):
            st.dataframe([{k:r.get(k) for k in ("time_et","family","setup","state","score","entry","target","stop",
                                               "underlying_path","gate","source")}
                          for r in report["setups"]],hide_index=True,width="stretch")
    if report.get("futures_probe"):
        if prices := {k:v for k,v in report["futures_probe"].items() if k in ("ES","MES")}:
            st.write("After-close Webull ES/MES data check", prices)
        if schwab := report["futures_probe"].get("schwab_session"):
            st.write("Schwab ES/MES observations during the cash session", schwab)
