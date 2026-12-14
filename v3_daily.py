"""Post-close research pipeline shared by the monitor and paper worker."""
from instrument_universe import DEFAULT_MONITORED, is_security
from collections import Counter
from v3_provenance import live_record, display_plan
from datetime import datetime, timezone
from itertools import permutations
from session_diagnostics import count_waits, reason_category
import os
from market_session import active_session, calendar, rth_bounds
from v3_challenger import delayed_online, lead_lag, profile, replay_proposal, threshold_search
import json
from v3_feedback import claim_stage, finish_stage, release_stage, feedback
from terminal_data import time_or_none
from v3_movement import enabled, HORIZONS, MINUTE, VERSION, active_mode
from v3_research import archive, benchmark, matured, summary, pricing_errors, event_summary, market_events, training_records, same_model, scope_rows


def paper_results(journal,scope):
    from paper_engine import realized
    from profile_books import PROFILE_BOOKS
    from market_session import ET
    from terminal_data import time_or_none
    rows=[]
    with journal.connection() as db:
        for table in ("qd_paper_trade","qd_exit_trial"):
            check = (f"SELECT to_regclass('{table}')" if journal.dsn else
                     "SELECT name FROM sqlite_master WHERE type='table' AND name=?")
            found=db.execute(check,() if journal.dsn else (table,)).fetchone()
            if found and found[0]:
                rows.extend(db.execute(journal.sql(f"SELECT body FROM {table} WHERE session=? ORDER BY updated"),(scope,)).fetchall())
    stats={}
    kli_fills={}
    for (raw,) in rows:
        trade=json.loads(raw)
        if trade.get("track") in PROFILE_BOOKS:
            continue  # Independent profile experiments stay in the paper dashboard.
        symbol=trade.get("symbol")
        if not is_security(symbol) or display_plan(trade) or display_plan(trade.get("plan")):continue
        group=stats.setdefault(symbol,{}).setdefault(trade.get("track","baseline"),{"entries":0,"open":0,"unresolved":0,"closed":0,"skipped":0,"skip_reasons":{},"net":0.})
        state = trade.get("state")
        opened = time_or_none(trade.get("opened"))
        if (state in ("OPEN","CLOSED","UNRESOLVED") and type(trade.get("qty")) is int
                and trade["qty"] > 0 and opened and opened.astimezone(ET).date().isoformat() == scope):
            group["entries"] += 1
            if state in ("OPEN","UNRESOLVED"):
                group[state.lower()] += 1
        if state=="CLOSED":
            group["closed"]+=1
            pnl = realized(trade)
            group["net"] += pnl
            if trade.get("plan", {}).get("strategy_family") == "KLI" or trade.get("track") == "Key Level Intelligence":
                key = (symbol,trade["track"])
                kli_fills.setdefault(key,[]).append((trade.get("closed") or "",pnl))
        elif state=="SKIPPED":
            group["skipped"]+=1
            reason = trade.get("reason") or ""
            expired = isinstance(reason, str) and reason.startswith("Fill window elapsed · ")
            context = reason.partition(" · ")[2] if expired else reason
            label = reason_category(context)
            label = ("Fill window elapsed: " + label) if expired else label
            group["skip_reasons"][label] = group["skip_reasons"].get(label, 0) + 1
    for (symbol, track), fills in kli_fills.items():
        net = peak = drawdown = 0.
        for _, pnl in sorted(fills):
            net += pnl
            peak = max(peak, net)
            drawdown = max(drawdown,peak-net)
        stats[symbol][track].update(closed_win_rate=sum(pnl>0 for _,pnl in fills)/len(fills),
                                    mean_closed_net=round(net/len(fills),2),
                                    max_closed_trade_drawdown=round(drawdown,2))
    return stats


def send_daily(journal, scope, webhook, *, sender=None, allowed=None):
    from discord_monitor import post_message, webhook_url, WebhookError
    latest=journal.records("DESK","v3_report",scope=scope,limit=1)
    if not webhook or not latest:
        return {"status":"Missing report or webhook"}
    endpoint=webhook_url(webhook)
    lines=[f"Quant Desk shadow research · {scope}"]
    for sym in (s for s in latest[0]["payload"] if is_security(s) and (allowed is None or s in allowed)):
        block=latest[0]["payload"].get(sym,{})
        episodes=block.get("episodes",{})
        paper=block.get("paper",{})
        totals=", ".join(f"{track} {v['closed']} closed, ${v['net']:.2f}" for track,v in paper.items()) or "no closed trades recorded"
        lines.append(f"{sym} · {block.get('recorded',0)} scans · {episodes.get('episodes',0)} price events · "
                     f"{episodes.get('classification',{}).get('missed',0)} missed · "
                     f"{episodes.get('unmatched_warnings',0)} unmatched warnings · {totals}")
    proposal=journal.records("DESK","v3_feedback",scope=scope,limit=1)
    lines.append("Research review · "+(proposal[0]["payload"].get("status","Pending") if proposal else "unavailable"))
    lines.append("Counts cover observed minutes. Changes require independent validation.")
    ident="v3:discord-summary:"+scope
    if not journal.claim_delivery(ident):
        return {"status":"Already claimed"}
    try:
        (sender or post_message)(endpoint,"\n".join(lines)[:1900])
    except WebhookError as exc:
        if exc.retry_after is not None:
            journal.release_throttled_delivery(ident)
            raise
        journal.delivery_state(ident,"unacknowledged")
        return {"status":"Unacknowledged"}
    journal.delivery_state(ident,"sent")
    return {"status":"HTTP acknowledged"}


def paper_daily(journal, now, *, permissions=None, schwab=None, webull=None):
    """Use the existing stage leases and paid-feedback guard, without notifying Discord."""
    if permissions is None:
        records = journal.records("DESK","watch_permissions",scope="watchlist",limit=1)
        saved = records[0]["payload"] if records else {}
    else:
        saved = permissions() if callable(permissions) else permissions
    saved = saved if isinstance(saved,dict) else {}
    permissions = {}
    for key in ("monitor","paper","history","ai","ml"):
        values = saved.get(key)
        permissions[key] = tuple(dict.fromkeys(s for s in values if is_security(s))) if isinstance(values,(list,tuple)) else ()
    permissions["discord"] = ()
    from paper_learning import run
    run(journal,now,permissions,schwab=schwab,webull=webull)
    # Cash archives fetched above may be received seconds after the scheduler tick.
    # Keep stage eligibility on the original clock, including the training holdoff.
    asof = max(now, datetime.now(timezone.utc)) if schwab or webull else now
    return daily(journal, now, permissions=permissions, paper_review=True, report_asof=asof)


def label_path_coverage(rows, symbol, session, cash_paths):
    """Count available price paths only. Never generate labels or replace recorded scans."""
    opened, closed = rth_bounds(session)
    groups = scope_rows(rows)
    # Count another provider's presence only to explain gaps. Never use its bars.
    observed = {}
    for (ticker, day, source, scope, version, mode), series in groups.items():
        if (ticker, day) == (symbol, session):
            observed.setdefault((scope, version, mode), set()).update(series)
    counts = {h: dict(horizon=h, eligible=0, recorded=0, archive_only=0,
                      provider_switch_only=0, missing_scans=0) for h in HORIZONS}
    for (ticker, day, source, scope, version, mode), series in groups.items():
        if (ticker, day) != (symbol, session):
            continue
        path = cash_paths.get(source, {})
        for minute, row in series.items():
            decision = time_or_none(row["origin"])
            if not minute or not decision or not opened < minute <= decision < min(minute + MINUTE, closed):
                continue
            # Match matured(): exclude the partly observed minute after a late decision.
            start = minute if decision == minute else minute + MINUTE
            for h, bucket in counts.items():
                if start + h*MINUTE > closed:
                    continue
                bucket["eligible"] += 1
                future = [start+i*MINUTE for i in range(1, h+1)]
                if all(at in series for at in future):
                    bucket["recorded"] += 1
                    continue
                all_sources = observed[scope, version, mode]
                key = "provider_switch_only" if all(at in all_sources for at in future) else "missing_scans"
                bucket[key] += 1
                if all(at in path for at in future):
                    bucket["archive_only"] += 1
    return dict(metric="Post-close cash coverage only. Archive-only paths overlap the two gap categories. "
                       "No additional training examples or paper fills.",
                providers=sorted(cash_paths), horizons=list(counts.values()))


def blockers(rows):
    reasons = Counter()
    for row in rows:
        if row["payload"].get("decision") not in ("ENTER LONG", "ENTER SHORT"):
            reasons.update({s for s in row["payload"].get("blockers", []) if isinstance(s, str) and s})
    return [{"reason": s, "scans": n} for s, n in reasons.most_common(8)]


def daily(journal,now,*,webhook=None,permissions=None,paper_review=False,report_asof=None):
    if permissions is None:
        settings = journal.records("DESK","watch_permissions",scope="watchlist",limit=1)
        permissions = settings[0]["payload"] if settings else {k: DEFAULT_MONITORED for k in ("history","ai","ml","discord")}
    symbols = tuple(permissions.get("history", ()))
    if not symbols:
        return
    if not (paper_review or enabled("RECORD")): return
    # Dedicated local-only evaluator; this does not enable the general trainer or optional paid review.
    shadow_symbols = tuple(s for s in symbols if s in permissions.get("ml", ()))
    # The hosted Paper worker only starts paper_daily with a shared PostgreSQL journal.
    shadow_on = (paper_review and os.getenv("QD_V3_FORWARD_SHADOW","true").strip().lower() in ("true","yes","1"))
    day=active_session(now)
    days=calendar().sessions_in_range(calendar().session_offset(day.isoformat(),-2),day.isoformat())
    for session in days:
        d=session.date()
        elapsed=(now-rth_bounds(d)[1]).total_seconds()/60
        if elapsed<15:continue
        scope=str(d)
        mode = active_mode()
        for stage,delay in (("report",15),("forward_shadow",30),("training",30),("feedback",45),("replay",60),("discord",65)):
            if elapsed<delay or not enabled("ML") and stage=="training" or not enabled("OPENAI") and stage in ("feedback","replay"):continue
            if stage=="forward_shadow" and (d!=day or not shadow_symbols or not shadow_on):continue
            if stage=="feedback" and not set(symbols).intersection(permissions["ai"]):continue
            if stage=="discord" and (not enabled("DISCORD_REPORT") or not webhook or not permissions["discord"]):continue
            if stage in ("feedback","discord") and d!=day:continue
            if journal.records("DESK","v3_"+stage,scope=scope,limit=1):continue
            if stage == "report":
                coverage = {(s,kind): [r for r in journal.records(s,kind,scope=scope,limit=6000) if live_record(r)]
                            for s in symbols for kind in ("v3_scan","v3_health")}
                if not any(coverage.values()) and not any(journal.records(s,"kli_scan",scope=scope,limit=1) for s in symbols):break
            else:
                reports = journal.records("DESK","v3_report",scope=scope,limit=1)
                if not reports or reports[0]["payload"].get("research_config") != {"version":VERSION, "mode":mode}:
                    continue
            # New report code must not inherit abandoned leases from the broken
            # Counter-based review. Report record IDs still enforce idempotence.
            stage_key = "report.2" if stage=="report" else stage
            lease=claim_stage(journal,d,stage_key,now)
            if not lease:continue
            try:
                if stage=="report":
                    value={"research_config":{"version":VERSION, "mode":mode}}
                    tracks={s:[r for r in coverage[s,"v3_scan"] if same_model(r,VERSION,mode)] for s in symbols}
                    paper=paper_results(journal,scope)
                    for s,rows in tracks.items():
                        labels=matured(rows)
                        health=[r for r in coverage[s,"v3_health"] if same_model(r,VERSION,mode)]
                        events=market_events(rows,health)
                        journal.insert(f"v3:events:{scope}:{s}",s,"v3_events",scope,now,events)
                        counts={k:sum(e["classification"]==k for e in events["events"]) for k in ("early","late","wrong_direction","missed")}
                        value[s]=dict(recorded=len(rows),unavailable=len(health),independent_events=counts,paper=paper.get(s,{}),pricing=pricing_errors(rows),episodes=event_summary(rows),profile=profile(labels),horizons=[summary(labels,h) for h in HORIZONS])
                        value[s]["coverage"] = ("Recorded observations; gaps are not scored" if rows
                                                else "No eligible recorded scans; missed trades cannot be assessed")
                        value[s]["wait_observations"] = count_waits(rows,health)
                        value[s]["wait_reasons"] = blockers([*rows,*health])
                        value[s]["decision_counts"] = dict(Counter(
                            row["payload"].get("decision") or "Unknown" for row in rows))
                        from rank_research import end_of_day
                        from gemini_strategy import abc_outcomes
                        value[s]["contract_selection"] = end_of_day(journal,s,scope,now)
                        value[s]["abc_outcomes"] = abc_outcomes(journal,s,scope,rows)
                        from cash_replay import verified_cash_paths
                        from kli_review import session_review
                        paths = verified_cash_paths(journal,s,scope,report_asof or now)
                        if rows:
                            value[s]["label_path_coverage"] = label_path_coverage(rows,s,scope,paths)
                        kli = session_review(journal,s,scope,now,enabled("ML") and s in permissions.get("ml", ()),
                                             cash_paths=paths)
                        if kli:
                            value[s]["key_level_intelligence"] = kli
                        replay = journal.records(s,"paper_learning_review",scope=scope,limit=1)
                        if replay:
                            value[s]["paper_replay"] = {k:v for k,v in replay[0]["payload"].items() if k != "setups"}
                        if s == "SPX":
                            hourly = next((item for item in value[s]["horizons"] if item["horizon"]==5), {})
                            value[s]["futures_cvd"] = hourly.get("futures_cvd", {"status":"No matched futures observations"})
                        root=os.getenv("QD_V3_ARCHIVE_DIR")
                        if root:archive([*coverage[s,"v3_scan"],*coverage[s,"v3_health"]],root,s,d)
                    value["cross_market"] = {
                        f"{leader}/{follower}": lead_lag(tracks, leader, follower)
                        for leader, follower in permutations(tracks, 2)
                    }
                elif stage=="training":
                    value={}
                    for s in symbols:
                        if s not in permissions["ml"]:
                            continue
                        labels=matured(training_records(journal,s,scope))
                        value[s]=benchmark(labels)
                        value[s]["threshold_search"]=threshold_search(labels)
                        if enabled("ONLINE"):value[s]["online"]=delayed_online(labels)
                elif stage=="forward_shadow":
                    # Paper-only after close, with no calls, writes to trade settings, or historical trial starts.
                    from v3_forward_shadow import track
                    value = {}
                    for s in shadow_symbols:
                        labels = matured(training_records(journal,s,scope,limit=16000))
                        value[s] = track(journal,s,labels,scope,now,VERSION,mode)
                elif stage=="feedback":
                    reports=journal.records("DESK","v3_report",scope=scope,limit=1)
                    if not reports:continue
                    training=journal.records("DESK","v3_training",scope=scope,limit=1)
                    aggregate={s:reports[0]["payload"][s] for s in symbols if s in permissions["ai"] and s in reports[0]["payload"]}
                    if training:
                        for sym in list(aggregate):
                            model=training[0]["payload"].get(sym,{})
                            aggregate[sym]=dict(aggregate.get(sym,{}),model_metrics={
                                k:model[k] for k in ("status","sessions","target","online","threshold_search") if k in model},
                                heldout=model.get("folds",[])[-1:] )
                    value=feedback(journal,d,aggregate)
                elif stage=="discord":
                    value=send_daily(journal,scope,webhook,allowed=permissions["discord"])
                else:
                    previous=journal.records("DESK","v3_feedback",scope=scope,limit=1)
                    proposal=previous[0]["payload"].get("proposal") if previous else None
                    if not proposal:
                        value={"status":"No proposal to evaluate"}
                    else:
                        candidates=[s for s in symbols if s in permissions["ml"] and proposal["ticker"] in ("ALL",s)]
                        if proposal["parameter"] == "contract_rank_profile":
                            from rank_research import replay_rank_proposal
                            value = {s:replay_rank_proposal(journal,s,scope,proposal) for s in candidates}
                        else:
                            value={s:replay_proposal(matured(training_records(journal,s,scope)),proposal) for s in candidates}
                saved_at = report_asof if stage == "report" and report_asof else now
                journal.insert("v3:"+stage+":"+scope,"DESK","v3_"+stage,scope,saved_at,value)
            except Exception:
                release_stage(journal,d,stage_key,lease)
                raise
            finish_stage(journal,d,stage_key,lease)


if __name__=="__main__":
    from research_journal import Journal
    daily(Journal(),datetime.now(timezone.utc))
