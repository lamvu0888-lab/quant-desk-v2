"""Read-only, fixed ET entry-time analysis of saved futures worker paper fills.

Do not use replay, current quotes as closed fills, or future decisions as trades.
All monetary arithmetic is integer cents; unknown coverage never becomes zero.
"""
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from pathlib import Path
import json
import re
import sqlite3

from .engine import SPEC, STRATEGIES, time_of, same_contract
from .performance import realized, mark
from .sessions import ET, bounds, calendar
from .worker import KIND

QUOTE_KIND = "futures_book_v1"
# Both engine versions audited at f7f655c5 and d1442fc1. The recorded
# simulator uses one contract, exact observed bid/ask, $1.25 per side;
# no separately charged replay slippage. Never inherit future engine constants.
MODELS = {
    "futures-paper.1": {"MES": Decimal("5"), "MNQ": Decimal("2"), "fee": Decimal("1.25"), "session": "cash"},
    "futures-paper.1-globex.1": {"MES": Decimal("5"), "MNQ": Decimal("2"), "fee": Decimal("1.25"), "session": "globex"},
}
TICK = Decimal("0.25")
# Descriptive minimums, NOT strategy promotion criteria.
MIN_TRADES, MIN_SESSIONS, MIN_SIGNALS = 30, 10, 10
HOLDOUT_MIN_SESSIONS = 5
ZERO_COVERAGE = "Verified"
UTC = timezone.utc


def dollars(cents):
    return None if cents is None else cents / 100


def dec(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError("invalid number")
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("invalid number") from None
    if not d.is_finite():
        raise ValueError("nonfinite number")
    return d


def cents(value):
    d = dec(value)*100
    if d != d.to_integral_value():
        raise ValueError("non-cent P/L")
    return int(d)


def minute(t):
    return time_of(t).replace(second=0,microsecond=0)


def clock_bin(t, width):
    """Clock-aligned, half-open bins; UTC timestamps converted before grouping."""
    if width not in (30,60):
        raise ValueError("fixed 30/60-minute bins only")
    local = time_of(t).astimezone(ET)
    stamp = local.hour*60+local.minute
    return stamp//width*width


def bin_labels(width):
    if width not in (30,60):
        raise ValueError("fixed 30/60-minute bins only")
    # 18:00 previous evening through 17:00 on the session date. Maintenance
    # 17:00–18:00 isn't an entry window.
    return list(range(18*60,24*60,width))+list(range(0,17*60,width))


def label(start,width):
    def hhmm(n):
        n %= 1440
        return f"{n//60:02d}:{n%60:02d}"
    return f"{hhmm(start)}–{hhmm(start+width)}"


def iso_day(value):
    d=date.fromisoformat(value)
    if d.isoformat()!=value:
        raise ValueError("noncanonical trade date")
    return d


def scheduled_days(first,last):
    """The existing CMES calendar is the source of trade dates, including holidays."""
    begin,end=iso_day(first),iso_day(last)
    if end<begin:
        return []
    dates=calendar().sessions_in_range(begin.isoformat(),end.isoformat())
    return [d.date().isoformat() for d in dates if bounds(d.date()) is not None]


def choose_days(saved, chosen, period):
    if not saved:
        return []
    if period=="Selected session":
        return [chosen]
    if period=="All available history":
        return scheduled_days(min(saved),max(saved))
    if period not in ("Last 5 sessions","Last 20 sessions"):
        raise ValueError("unknown date range")
    n=5 if period=="Last 5 sessions" else 20
    end=iso_day(chosen)
    # Include scheduled dates missing from the journal rather than compressing
    # an interrupted feed into five deceptively complete observations.
    history=scheduled_days((end-timedelta(days=max(45,n*4))).isoformat(),chosen)
    return history[-n:]


def read_only_connection(path,dsn):
    """Never initialize or create the journal, even if it is missing."""
    if dsn:
        import psycopg
        return psycopg.connect(dsn,connect_timeout=4,
            options="-c statement_timeout=4500 -c default_transaction_read_only=on")
    return sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)


def _where(db,roots,kind,first=None,last=None):
    if not roots or any(r not in SPEC for r in roots):
        raise ValueError("unsupported root")
    p="?" if isinstance(db,sqlite3.Connection) else "%s"
    args=[*roots,kind]
    clause=f"symbol IN ({','.join(p for _ in roots)}) AND kind={p}"
    if first is not None:
        clause+=f" AND scope>={p} AND scope<={p}"
        args += [first,last]
    return clause,args


def available_dates(connect,roots):
    with closing(connect()) as db:
        where,args=_where(db,roots,KIND)
        rows=db.execute("SELECT DISTINCT scope FROM qd25_observation WHERE "+where+" ORDER BY scope DESC",args)
        return [scope for (scope,) in rows if iso_day(scope)]


def _obj(raw):
    if isinstance(raw,(str,bytes)):
        return json.loads(raw)
    if not isinstance(raw,dict):
        raise ValueError("invalid journal payload")
    return raw


def load_records(connect,roots,days):
    """One bounded read per kind. No arbitrary history LIMIT or data mutation.

    Quote evidence is projected to one stored quote per UTC minute per root/session.
    Selecting a representative may conservatively understate coverage if it fails
    validation. All saved closed fills remain available from the session snapshot.
    """
    if not days:
        return [],[]
    allowed=set(days)
    snapshots=[];quotes=[]
    with closing(connect()) as db:
        where,args=_where(db,roots,KIND,min(days),max(days))
        for root,scope,origin,raw in db.execute(
                "SELECT symbol,scope,origin,payload FROM qd25_observation WHERE "+where,args):
            if scope in allowed:
                try: obj=_obj(raw)
                except (ValueError,TypeError): obj={}
                snapshots.append((root,scope,origin,obj))
        where,args=_where(db,roots,QUOTE_KIND,min(days),max(days))
        # Timestamp key from the stored authoritative quote, not a later
        # journal row's origin. Worker uses canonical UTC ISO timestamps.
        if isinstance(db,sqlite3.Connection):
            stamp="substr(json_extract(payload,'$.at'),1,16)"
            source="payload"
        else:
            stamp="substring((payload::jsonb->>'at') from 1 for 16)"
            source="payload"
        # Keep returned data volume proportional to covered minutes, not ticks.
        sql=(f"SELECT symbol,scope,MIN({source}) FROM qd25_observation WHERE {where} "
             f"GROUP BY symbol,scope,{stamp}")
        for root,scope,raw in db.execute(sql,args):
            if scope in allowed:
                try: obj=_obj(raw)
                except (ValueError,TypeError): continue
                quotes.append((root,scope,obj))
    return snapshots,quotes


@dataclass(frozen=True)
class Trade:
    root:str
    day:str
    strategy:str
    version:str
    signal_id:str|None
    signal_time:datetime|None
    audit_id:str
    journal_key:str
    contract:str
    side:int
    qty:int
    filled:datetime
    exited:datetime
    entry:float
    exit:float
    net:int
    gross:int
    fees:int
    reference_ticks:float|None
    exit_reason:str

    @property
    def signal_cluster(self):
        # Deliberately shared across strategy books, and across roots if
        # pooled: same session and source signal timestamp is one cluster.
        return (self.day,self.signal_time) if self.signal_time is not None else None


@dataclass
class Session:
    root:str
    day:str
    scheduled:tuple|None
    observed:bool=False
    version:str|None=None
    origin:object=None
    payload:dict|None=None
    scope_bounds:tuple|None=None
    bars:set=field(default_factory=set)
    quotes:set=field(default_factory=set)
    trades:list=field(default_factory=list)
    ledger:int|None=None
    duplicates:int=0
    duplicate_net:int=0
    excluded:int=0
    excluded_net:int|None=0
    issues:list=field(default_factory=list)

    @property
    def reconciled(self):
        if self.ledger is None or self.excluded_net is None:
            return None
        return self.ledger==sum(t.net for t in self.trades)+self.duplicate_net+self.excluded_net


def _session_scope(s,day,schedule,rth):
    model=MODELS.get(s.get("version"))
    if not model or not schedule:
        return None
    expected=rth(iso_day(day)) if model["session"]=="cash" else schedule
    if not expected:
        return None
    if s.get("opened") is not None or s.get("closed") is not None:
        saved=(time_of(s["opened"]),time_of(s["closed"]))
        if saved!=expected:
            return None
    return expected


def _maybe_time(v):
    try: return time_of(v)
    except (TypeError,KeyError,ValueError,OverflowError,OSError): return None


def _trade_key(root,day,name,t):
    # Saved signal id is available in the Globex version. Legacy fills retain
    # their recorded signal time. No synthetic trade ID is represented as saved.
    signal_time=_maybe_time(t.get("time"))
    signal=signal_time.isoformat() if signal_time else t.get("signal_id") or t.get("seen_at")
    if not isinstance(signal,str) or not signal:
        raise ValueError("missing saved signal identity")
    fill=_maybe_time(t.get("filled_at"))
    if fill is None:
        raise ValueError("missing actual fill timestamp")
    return (root,day,name,signal,fill.isoformat())


def _parse_trade(root,day,name,s,t,scope):
    if not scope or name not in STRATEGIES:
        raise ValueError("unverified version/session/strategy")
    model=MODELS[s["version"]]
    filled,exited=time_of(t["filled_at"]),time_of(t["exit_at"])
    if not scope[0]<=filled<exited<scope[1]:
        raise ValueError("fill/exit outside recorded session")
    code=t["contract"]
    if not isinstance(code,str) or not re.fullmatch(r"/?"+root+r"[HMUZ]\d{1,2}",code):
        raise ValueError("not an exact futures delivery contract")
    if not same_contract(root,s.get("contract"),code):
        raise ValueError("contract mismatch")
    if t.get("fill_source")!="Schwab" or type(t["qty"]) is not int or t["qty"]!=1:
        raise ValueError("fill provenance or engine quantity mismatch")
    if type(t["side"]) is not int or t["side"] not in (1,-1):
        raise ValueError("invalid side")
    entry,exit=dec(t["fill"]),dec(t["exit"])
    if not all(x>0 and x%TICK==0 for x in (entry,exit)):
        raise ValueError("invalid tick-aligned fill price")
    gross=int((exit-entry)*t["side"]*model[root]*100)
    fees=int(2*model["fee"]*100)
    net=cents(t["pnl"])
    if net!=gross-fees:
        raise ValueError("saved net P/L disagrees with version-specific costs")
    signal_time=_maybe_time(t.get("time"))
    seen=_maybe_time(t.get("seen_at"))
    if (signal_time is not None and signal_time>filled) or (seen is not None and seen>=filled):
        raise ValueError("signal chronology mismatch")
    sig=t.get("signal_id")
    if sig is not None and (not isinstance(sig,str) or not re.fullmatch(r"[a-f0-9]{64}",sig)):
        raise ValueError("invalid saved signal ID")
    ref=None
    if t.get("entry") is not None:
        reference=dec(t["entry"])
        if reference>0 and reference%TICK==0:
            ref=float((entry-reference)*t["side"]/TICK)
    key=_trade_key(root,day,name,t)
    audit=sha256(json.dumps([*key,exited.isoformat(),str(entry),str(exit)],separators=(",",":")).encode()).hexdigest()
    return Trade(root,day,name,s["version"],sig,signal_time,audit,f"{KIND}:{root}:{day}",code,t["side"],t["qty"],
                 filled,exited,float(entry),float(exit),net,gross,fees,ref,str(t.get("exit_reason") or ""))


def _coverage_bars(payload,scope):
    # Legacy cash worker wrote verified Webull bars without a bar_source
    # label (including after-close archives); these are partial evidence
    # only unless corroborated by actual saved quote observations.
    if not scope or (payload.get("bar_source") not in ("Schwab","Webull")
                     and not (payload.get("version")=="futures-paper.1" and payload.get("bar_source") is None)):
        return set()
    result=set();bad=set()
    for row in payload.get("bars",[]):
        try:
            at=time_of(row["time"])
            if at!=minute(at) or not scope[0]<at<=scope[1]:
                continue
            o,h,l,c,v=(dec(row[k]) for k in ("open","high","low","close","volume"))
            if not (0<l<=min(o,c)<=max(o,c)<=h and v>=0 and all(x%TICK==0 for x in (o,h,l,c))):
                bad.add(at);continue
            if at in result: bad.add(at)
            result.add(at)
        except (KeyError,TypeError,ValueError,OverflowError):
            continue
    # Bar timestamps represent the completed minute END.
    return {at-timedelta(minutes=1) for at in result-bad}


def _quote_minute(root,payload,q,scope):
    try:
        if not scope or q["source"]!="Schwab" or not same_contract(root,payload["contract"],q["contract"]):
            return None
        at,obs=time_of(q["at"]),time_of(q["observed"])
        if not scope[0]<=at<scope[1] or not timedelta(0)<=obs-at<=timedelta(seconds=5):
            return None
        bid,ask=dec(q["bid"]),dec(q["ask"])
        if not (0<bid<=ask and ask-bid<=4*TICK and bid%TICK==ask%TICK==0
                and min(dec(q["bid_size"]),dec(q["ask_size"]))>=1):
            return None
        return minute(at)
    except (TypeError,KeyError,ValueError,OverflowError):
        return None


def _read_session(session,records,rth):
    if not records:
        session.issues.append("No worker snapshot")
        return
    # The worker writes one deterministic row per symbol/session. Identical
    # copies are harmless; different snapshots under the same scope are not
    # assumed to be an append-only ledger.
    origin,s=records[0]
    if any(other!=s for _,other in records[1:]):
        session.issues.append("Conflicting session snapshots; withheld")
        return
    if len(records)>1:
        session.issues.append("Identical session copies ignored")
    session.observed=True;session.origin=origin
    if s.get("mode")!="PAPER_ONLY" or s.get("real_trading") is not False or s.get("session")!=session.day:
        session.issues.append("Non-paper or mismatched snapshot; withheld")
        return
    session.payload=s
    session.version=s.get("version")
    try:
        session.scope_bounds=_session_scope(s,session.day,session.scheduled,rth)
    except (TypeError,KeyError,ValueError,OverflowError):
        session.scope_bounds=None
    if not session.scope_bounds:
        session.issues.append("Unknown engine or session bounds")
    session.bars=_coverage_bars(s,session.scope_bounds)
    if not isinstance(s.get("trades"),dict) or not all(isinstance(v,list) for v in s["trades"].values()):
        session.issues.append("Missing closed-trade ledger")
        return
    # The exact same raw ledger calculation used by the existing dashboard.
    try:
        session.ledger=realized(s["trades"])
    except (KeyError,TypeError,ValueError,OverflowError):
        session.ledger=None
        session.issues.append("Raw ledger unavailable")
    # Group identical signals/fills BEFORE parsing. Conflicting duplicates
    # are all excluded, never choose the more profitable version.
    groups=defaultdict(list);invalid=[]
    for name,ts in s["trades"].items():
        for t in ts:
            try:
                groups[_trade_key(session.root,session.day,name,t)].append((name,t))
            except (TypeError,AttributeError,KeyError,ValueError,OverflowError):
                invalid.append(t)
    def exclude(t):
        session.excluded+=1
        try:
            if session.excluded_net is not None:
                session.excluded_net+=cents(t["pnl"])
        except (TypeError,KeyError,ValueError,OverflowError):
            session.excluded_net=None
    for t in invalid: exclude(t)
    for data in groups.values():
        name,t=data[0]
        if any(other!=t for _,other in data[1:]):
            session.issues.append("Conflicting duplicate fills")
            for _,other in data:exclude(other)
            continue
        try:
            trade=_parse_trade(session.root,session.day,name,s,t,session.scope_bounds)
        except (KeyError,TypeError,ValueError,OverflowError,AttributeError):
            for _,other in data:exclude(other)
            continue
        session.trades.append(trade)
        session.duplicates+=len(data)-1
        session.duplicate_net+=trade.net*(len(data)-1)
    if session.duplicates: session.issues.append("Repeated fill rows removed")
    if session.excluded: session.issues.append("Unverified fill rows excluded")
    if session.reconciled is False: session.issues.append("Ledger reconciliation mismatch")


def analyze(roots,days,snapshots,quotes,*,schedule=bounds,rth=None):
    """Build one evidence object for both UI locations. No journal write path."""
    if rth is None:
        from market_session import rth_bounds
        rth=rth_bounds
    records=defaultdict(list)
    for root,day,origin,payload in snapshots:
        records[root,day].append((origin,payload))
    sessions={}
    for root in roots:
        for day in days:
            obj=Session(root,day,schedule(iso_day(day)))
            _read_session(obj,records[root,day],rth)
            sessions[root,day]=obj
    for root,day,q in quotes:
        session=sessions.get((root,day))
        if session and session.payload:
            m=_quote_minute(root,session.payload,q,session.scope_bounds)
            if m is not None:session.quotes.add(m)
    return Analysis(tuple(roots),tuple(days),sessions)


@dataclass
class Analysis:
    roots:tuple
    days:tuple
    sessions:dict

    @property
    def trades(self):
        return [t for session in self.sessions.values() for t in session.trades]

    def subset(self,roots=None,days=None):
        roots=tuple(self.roots if roots is None else roots);days=tuple(self.days if days is None else days)
        return Analysis(roots,days,{(r,d):self.sessions[r,d] for r in roots for d in days})


def _expected_minutes(s):
    if not s.scheduled:
        return []
    start,end=s.scheduled
    out=[]
    while start<end:
        out.append(start)
        start+=timedelta(minutes=1)
    return out


def coverage(a,width):
    """Per root, ending trade date and fixed clock bin. A minute is fully
    observed only when it has a valid completed bar AND a persisted valid quote.
    Not a guarantee of continuous tick or scan coverage."""
    result={}
    for (root,day),s in a.sessions.items():
        rows=defaultdict(lambda:[0,0,0])
        for m in _expected_minutes(s):
            v=rows[clock_bin(m,width)]
            v[0]+=1
            if m in s.bars or m in s.quotes:v[1]+=1
            if m in s.bars and m in s.quotes:v[2]+=1
        # Known recorded fills are evidence even if retained minute samples
        # aren't available. They do not certify a zero-trade period.
        counts=defaultdict(int)
        for t in s.trades:counts[clock_bin(t.filled,width)]+=1
        integrity=(s.payload is not None and s.reconciled is True and not s.excluded
                   and not s.duplicates and not s.issues and s.payload.get("positions")=={}
                   and s.payload.get("pending")=={} and set(s.payload.get("trades",{}))==set(STRATEGIES)
                   and s.payload.get("status")=="closed" and bool(s.scope_bounds))
        for k in bin_labels(width):
            expected,seen,full=rows[k]
            status=("Not scheduled" if expected==0 else
                    "Verified" if full==expected and integrity else
                    "Partial" if seen or counts[k] else "Unavailable")
            result[root,day,k]=(status,expected,full)
    return result


def _coverage_state(items,n):
    eligible=[x for x in items if x[1]>0]
    if not eligible:return "Not scheduled"
    if all(x[0]=="Verified" for x in eligible):return "Verified"
    if n or any(x[0] in ("Verified","Partial") for x in eligible):return "Partial"
    return "Unavailable"


def statistics(trades,state):
    if not trades and state!="Verified":
        return dict(net=None,closed=None,wins=None,losses=None,breakevens=None,win_rate=None,
                    average=None,profit_factor=None,no_losses=False)
    pnl=[t.net for t in trades]; n=len(pnl)
    wins=sum(x>0 for x in pnl);losses=sum(x<0 for x in pnl);gross_loss=-sum(x for x in pnl if x<0)
    return dict(net=sum(pnl),closed=n,wins=wins,losses=losses,breakevens=n-wins-losses,
                win_rate=100*wins/n if n else None,average=sum(pnl)/n if n else None,
                profit_factor=sum(x for x in pnl if x>0)/gross_loss if gross_loss else None,
                no_losses=bool(n and wins and not losses))


def evidence(trades):
    """Concentration and leave-one-cluster-out checks; no model promotion."""
    days=defaultdict(int);signals=defaultdict(int);missing=0
    for t in trades:
        days[t.day]+=t.net
        if t.signal_cluster is None:missing+=1
        else:signals[t.signal_cluster]+=t.net
    total=sum(t.net for t in trades)
    def removal(groups):
        positive=[v for v in groups if v>0]
        if not positive:return None,None
        largest=max(positive)
        return total-largest,largest/sum(positive)
    day_removed,day_share=removal(days.values())
    signal_removed,signal_share=removal(signals.values()) if not missing else (None,None)
    trade_removed,trade_share=removal([t.net for t in trades])
    worst=min(days,key=lambda d:(days[d],d)) if days else None
    enough=len(trades)>=MIN_TRADES and len(days)>=MIN_SESSIONS and len(signals)>=MIN_SIGNALS and not missing
    shares=[x for x in (day_share,signal_share,trade_share) if x is not None]
    positive_days=sum(v>0 for v in days.values());negative_days=sum(v<0 for v in days.values())
    dominated=any(x>=.5 for x in shares)
    if not enough: status="Collecting evidence"
    elif dominated:status="Concentrated · review required"
    elif positive_days and negative_days:status="Mixed sessions · review required"
    else:status="Same-sign observed sessions · review required"
    return dict(sessions=len(days),signals=len(signals),missing_signals=missing,positive_sessions=positive_days,
                negative_sessions=negative_days,worst_session=worst,worst_session_net=days.get(worst),
                ex_best_day=day_removed,ex_best_signal=signal_removed,ex_best_trade=trade_removed,
                best_day_share=day_share,best_signal_share=signal_share,best_trade_share=trade_share,
                dominated=dominated,research_status=status)


def windows(a,width,*,strategy=None,by_day=False,cov=None):
    """Aggregate exact closed-fill outcomes into fixed entry windows."""
    cov=coverage(a,width) if cov is None else cov
    grouped=defaultdict(list)
    for t in a.trades:
        if strategy is None or t.strategy==strategy:
            grouped[(t.root,t.day,clock_bin(t.filled,width))].append(t)
    dates=[(d,) for d in a.days] if by_day else [a.days]
    result=[]
    for root in a.roots:
        for selected in dates:
            for k in bin_labels(width):
                ts=[t for d in selected for t in grouped[root,d,k]]
                cells=[cov[root,d,k] for d in selected]
                state=_coverage_state(cells,len(ts))
                result.append(dict(root=root,day=selected[0] if by_day else None,bin=k,window=label(k,width),
                    coverage=state,scheduled_minutes=sum(x[1] for x in cells),verified_minutes=sum(x[2] for x in cells),
                    **statistics(ts,state),**evidence(ts)))
    return result


def best_worst(rows):
    # A window needs at least one audited fill; an unavailable/zero-trade
    # interval is not ranked as a profitable or losing strategy.
    valid=[r for r in rows if r["closed"] and r["net"] is not None]
    if not valid:return None,None
    # Deterministic clock tie-break, never optimize window boundaries.
    return max(valid,key=lambda r:(r["net"],-r["bin"])),min(valid,key=lambda r:(r["net"],r["bin"]))


def daily(a):
    records=[]
    cov=coverage(a,60)
    for (root,day),s in sorted(a.sessions.items()):
        cells=[cov[root,day,k] for k in bin_labels(60)]
        expected=sum(x[1] for x in cells)
        full=sum(x[2] for x in cells)
        state=_coverage_state(cells,len(s.trades))
        records.append(dict(root=root,day=day,coverage=state,scheduled_minutes=expected,verified_minutes=full,
                            **statistics(s.trades,state)))
    return records


def exit_dates(a):
    groups=defaultdict(list)
    for t in a.trades:groups[t.root,t.exited.astimezone(ET).date().isoformat()].append(t)
    # Observed exit-date buckets only; never fill missing days with zero.
    return [dict(root=r,day=d,**statistics(ts,"Partial")) for (r,d),ts in sorted(groups.items())]


def reconciliation(a):
    out=[]
    for root in a.roots:
        rows=[s for (r,_),s in a.sessions.items() if r==root]
        known=[s for s in rows if s.ledger is not None]
        ledger=sum(s.ledger for s in known) if known else None
        audited=sum(t.net for s in rows for t in s.trades)
        duplicate=sum(s.duplicate_net for s in rows)
        excluded=sum(s.excluded_net for s in rows) if all(s.excluded_net is not None for s in rows) else None
        diff=None if ledger is None or excluded is None else ledger-audited-duplicate-excluded
        status=("Unavailable" if not known else "Reconciled" if diff==0 and len(known)==len(rows)
                and all(s.reconciled is True and not s.excluded and not s.duplicates for s in rows) else "Partial / review")
        out.append(dict(root=root,ledger=ledger,audited=audited if any(s.trades for s in rows) or (
            known and all(s.reconciled is True for s in known) and len(known)==len(rows)) else None,
            duplicate_net=duplicate,excluded_net=excluded,difference=diff,
            duplicates=sum(s.duplicates for s in rows),excluded=sum(s.excluded for s in rows),
            ledger_sessions=len(known),scheduled_sessions=len(rows),status=status))
    return out


def open_snapshots(a,now):
    """Latest selected snapshot per root, never sum stale historical opens."""
    result=[]
    for root in a.roots:
        candidates=[s for (r,_),s in a.sessions.items() if r==root and s.payload is not None]
        if not candidates:
            result.append(dict(root=root,day=None,count=None,unrealized=None,positions=[],status="Unavailable"))
            continue
        s=max(candidates,key=lambda x:x.day);p=s.payload
        if not isinstance(p.get("positions"),dict):
            result.append(dict(root=root,day=s.day,count=None,unrealized=None,positions=[],status="Unavailable"));continue
        unresolved="unresolved" in str(p.get("status",""))
        q=p.get("quote")
        if unresolved or not s.scope_bounds or now>=s.scope_bounds[1] or s.day!=max(a.days):
            q=None
        positions=[]
        for name,pos in p["positions"].items():
            if not isinstance(pos,dict):continue
            value=mark(root,pos,q,p.get("contract"),now)
            positions.append(dict(root=root,day=s.day,strategy=name,contract=pos.get("contract"),
                 qty=pos.get("qty"),entry=pos.get("fill"),filled_at=_maybe_time(pos.get("filled_at")),unrealized=value))
        net=None if unresolved or len(positions)!=len(p["positions"]) or any(x["unrealized"] is None for x in positions) else sum(x["unrealized"] for x in positions)
        result.append(dict(root=root,day=s.day,count=len(p["positions"]),unrealized=net,positions=positions,
                           status="Unavailable mark" if net is None else "Observed snapshot"))
    return result


def chronological(a):
    """Whole ending-session split: first 70% development, last 30% held out.
    No selection on held-out results. Require >=5 held-out dates and >=10
    development dates before displaying the split; per-window support still
    must be reported. This is descriptive forward evidence, never validation."""
    days=sorted(a.days)
    split=int(len(days)*.7)
    if split<MIN_SESSIONS or len(days)-split<HOLDOUT_MIN_SESSIONS:
        return None
    dev,hold=a.subset(days=days[:split]),a.subset(days=days[split:])
    # Missing calendar dates alone are not sufficient history. Require
    # independent dated saved outcomes on both sides of the chronological split.
    for root in a.roots:
        early=[t for t in dev.trades if t.root==root]
        late=[t for t in hold.trades if t.root==root]
        if (len(early)<MIN_TRADES or len({t.day for t in early})<MIN_SESSIONS
                or len(late)<MIN_SIGNALS or len({t.day for t in late})<HOLDOUT_MIN_SESSIONS):
            return None
    return dev,hold
