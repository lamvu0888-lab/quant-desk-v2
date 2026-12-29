"""Read-only learning diagnostics; saved ledger facts, not strategy decisions."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from math import isfinite, ceil
from statistics import median
from html import escape


def finite(v):
    return v if type(v) in (int,float) and isfinite(v) else None


def stamp(v):
    try:
        t=datetime.fromisoformat(v)
        return t.astimezone(timezone.utc) if t.tzinfo else None
    except (TypeError,ValueError,OverflowError):
        return None


def elapsed(a,b):
    a,b=stamp(a),stamp(b)
    return (b-a).total_seconds()*1000 if a and b and b>=a else None


def option_timing(t):
    """Origin is the persisted reservation time, not the ranking origin."""
    r=(t.get("plan") or {}).get("contract_recommendation") or {}
    selected=r.get("selected") or {}
    queued,first,opened,expires=t.get("origin"),t.get("first_fill_check"),t.get("opened"),r.get("expires_at")
    q,f,e=map(stamp,(queued,first,expires))
    return dict(day=t.get("session"),strategy=t.get("track") or "Unrecorded",state=t.get("state"),
                reason=t.get("reason") or "Unrecorded",rank_to_queue_ms=elapsed(r.get("origin"),queued),
                queue_to_first_ms=elapsed(queued,first),queue_to_fill_ms=elapsed(queued,opened),
                ranked_quote_age_ms=elapsed(selected.get("quote_at"),queued),
                fill_quote_age_ms=elapsed(t.get("entry_quote_at"),opened),
                expired_before_first=(f>=e if q and f and e and q<=f else None))


def option_exit(t):
    """Single-contract gross excursion comparison only, not an executable exit.
    Partial fills have different exposure over time; no giveback estimate."""
    out={}
    mfe,mae=finite(t.get("mfe_per_contract")),finite(t.get("mae_per_contract"))
    if mfe is not None and mfe>=0:out["mfe_per_contract"]=mfe
    if mae is not None and mae<=0:out["mae_per_contract"]=mae
    fills=t.get("fills") or []
    if (t.get("qty")==1 and len(fills)==1 and fills[0].get("qty")==1
            and finite(t.get("entry_ask")) is not None and finite(fills[0].get("bid")) is not None
            and finite(t.get("multiplier")) is not None and t["multiplier"]>0
            and t["entry_ask"]>0 and fills[0]["bid"]>0 and mfe is not None and mfe>=0):
        gross=(fills[0]["bid"]-t["entry_ask"])*t["multiplier"]
        # Inconsistent MFE evidence does not establish peak potential.
        if mfe+1e-6>=gross:
            out["gross_peak_less_exit"]=max(0.,mfe-gross)
    return out


def distribution(values):
    xs=sorted(x for x in values if finite(x) is not None and x>=0)
    return (len(xs),median(xs),xs[ceil(.95*len(xs))-1],xs[-1]) if xs else (0,None,None,None)


def overlap_groups(rows):
    buckets=defaultdict(list)
    for r in rows:
        if r.get("bar") is not None:
            buckets[(r["root"],r["day"],r["book"],r["bar"])].append(r)
    multi=[v for v in buckets.values() if len(v)>1]
    return dict(known=sum(map(len,buckets.values())),clusters=len(buckets),multiple=len(multi),
                max_members=max(map(len,buckets.values()),default=0),
                multiple_rows=sum(map(len,multi)))


def family_pairs(rows):
    buckets=defaultdict(set)
    for r in rows:
        if r.get("bar") is not None:
            buckets[(r["root"],r["day"],r["book"],r["bar"])].add(r["strategy"])
    pairs=Counter()
    for names in buckets.values():
        a=sorted(names)
        for i,name in enumerate(a):
            for other in a[i+1:]:pairs[name,other]+=1
    return pairs.most_common(12)


def package(rows,timing,context_count=0):
    """Separate historical telemetry from prospective PR #121 outcomes."""
    import profit_quality as q
    p=['<h4>Research diagnostics · selected date / book</h4>']
    if rows:
        o=overlap_groups(rows)
        p.append(f'<div class="box"><b>Signal overlap</b><p>{o["known"]}/{len(rows)} fills have a saved signal timestamp · '
                 f'{o["clusters"]} distinct book/time clusters · {o["multiple"]} multi-fill clusters · maximum {o["max_members"]} fills/cluster. '
                 'Time alignment does not establish independent risk or same direction.</p></div>')
        pairs=family_pairs(rows)
        if pairs:
            p.append(q.table(["Same-minute strategies","Shared signal times"],
                [[escape(a+" / "+b),str(n)] for (a,b),n in pairs]))
        p.append('<h4>Strategy × regime · outcome statistics</h4>')
        lines=[]
        grouped=defaultdict(list)
        for r in rows:grouped[r["strategy"],r["regime"]].append(r)
        for (name,regime),items in sorted(grouped.items()):
            s=q.summarize(items)
            lines.append([escape(name),escape(regime),str(s["days"]),str(s["n"]),q.net_cell(s["total"]),
                          q.ratio(s["pf"]),q.net_cell(s["ev"]),f'{s["win"]:.1%}',q.dollars(s["dd"])])
        p.append(q.table(["Strategy","Regime","Days","N","Net","PF","EV","Win","Max DD"],lines))
        p.append('<h4>Exit learning · recorded excursions</h4>')
        lines=[]
        for reason,items in sorted(q.groups(rows,"exit").items()):
            s=q.summarize(items)
            line=[escape(reason),str(s["n"]),q.net_cell(s["total"]),q.ratio(s["pf"])]
            for key in ("mfe_per_contract","mae_per_contract","gross_peak_less_exit"):
                vals=[r[key] for r in items if finite(r.get(key)) is not None]
                line.append(f'${median(vals):,.2f} (n={len(vals)})' if vals else "—")
            lines.append(line)
        p.append(q.table(["Exact exit reason","N","Net","PF","Median MFE / lot","Median MAE / lot",
                          "Median sampled peak less gross exit"],lines))
        p.append('<p>Excursions are recorded marks, not guaranteed fills. Post-stop recovery and alternative exit P/L '
                 'remain unavailable without a mature exact-contract post-exit tape. No counterfactual inferred.</p>')
    if timing:
        states=Counter(t["state"] for t in timing)
        expires=sum(t["expired_before_first"] is True for t in timing)
        known=sum(t["expired_before_first"] is not None for t in timing)
        p.append(f'<h4>Options execution · persisted terminal candidates</h4><p>{len(timing)} candidates · '
                 f'{states["CLOSED"]} closed · {states["SKIPPED"]} skipped · '
                 f'{expires}/{known} known first checks at or after ranking expiry. Only terminal ledger records; not all scans.</p>')
        reasons=Counter(t["reason"] for t in timing if t["state"]=="SKIPPED")
        if reasons:p.append(q.table(["Terminal rejection","Count"],[[escape(k),str(v)] for k,v in reasons.most_common()]))
    p.append('<h4>Execution latency · milliseconds</h4>')
    lines=[]
    for key,label in (("rank_to_queue_ms","Rank origin → reservation"),("queue_to_first_ms","Reservation → first fill check"),
                      ("queue_to_fill_ms","Reservation → actual fill"),("ranked_quote_age_ms","Rank quote age at reservation"),
                      ("fill_quote_age_ms","Entry quote age at fill")):
        n,m,p95,mx=distribution([t.get(key) for t in timing])
        if n:lines.append([label,str(n),*[f"{v:,.0f}" for v in (m,p95,mx)]])
    for key,label in (("signal_to_decision_ms","Futures seen → paper decision"),("entry_latency_ms","Recorded option entry latency")):
        n,m,p95,mx=distribution([r.get(key) for r in rows])
        if n:lines.append([label,str(n),*[f"{v:,.0f}" for v in (m,p95,mx)]])
    p.append(q.table(["Stage","N","Median","P95","Max"],lines) if lines else '<p>No verified timing samples.</p>')
    p.append('<h4>Experiment tracker</h4>')
    has_time=any(r.get("half") for r in rows)
    has_exit=any("mfe_per_contract" in r or "mae_per_contract" in r for r in rows)
    p.append(q.table(["Experiment","Current evidence","Outcome status"],[
        ["Regime fusion PR #121","Timestamp overlap is retrospective","Prospective independent fills unavailable"],
        ["GEX / futures context","Overview → Futures / GEX relationship","Model and co-movement only"],
        ["Earlier entry","Saved execution timing" if lines else "Unavailable","No matched latency counterfactual"],
        ["Adaptive exits","Saved excursions" if has_exit else "Exit reasons only","Post-stop simulation unavailable"],
        ["Time-of-day","Fixed ET bins" if has_time else "Unavailable","Descriptive; no promoted filter"],
        ["Cash context for futures",f"{context_count} archived decision audit records across loaded sessions" if context_count else "Unavailable","Attribution only; not an independent fill comparison"]]))
    return ''.join(p)
