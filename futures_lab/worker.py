"""Elected paper-worker side task. Verified Globex candles and Schwab quote paper fills."""
from datetime import datetime, timedelta, timezone
from contextlib import nullcontext
from .engine import (VERSION,SPEC,TICK,FEE,DAILY,STRATEGIES,normalize_bars,
                     research_signals,replay,entry,pnl,summarize,time_of,num,aligned,same_contract,contract_key)
import hashlib
import json
import re
from . import evidence_store_r5 as evidence

KIND="futures_lab_session_v1"
EXIT_POLICY="structural-session-only-v1"
def quote(root,body,now,contract,*,diagnostics=None):
    """Only exact active quarterly contract, fresh two-sided sized tick-aligned book."""
    def stage(name):
        if diagnostics is not None: diagnostics["quote_check"]=name
    stage("contract identity")
    try:
        keys=[k for k in body if k=="/"+root or re.fullmatch("/"+root+r"[HMUZ]\d{2}",k)]
        if len(keys)!=1: return None
        obj=body[keys[0]];ref=obj["reference"];q=obj["quote"]
        stage("real-time active flag")
        if obj.get("assetMainType")!="FUTURE" or obj.get("realtime") is not True or ref.get("futureIsActive") is not True: return None
        stage("quarterly contract")
        active=ref.get("futureActiveSymbol") or obj.get("symbol")
        if not active: return None
        active="/"+active.lstrip("/")
        month,year=contract_key(root,active)
        if len(year)!=2 or (int(year)+2000-now.year)*12+dict(H=3,M=6,U=9,Z=12)[month]-now.month not in range(0,13): return None
        if keys[0] not in ("/"+root,active) or obj.get("symbol") not in ("/"+root,active) or not same_contract(root,contract,active): return None
        stage("multiplier or expiration")
        if ref.get("futureMultiplier") is not None and num(ref["futureMultiplier"])!=SPEC[root]: return None
        if ref.get("futureExpirationDate") is not None and time_of(ref["futureExpirationDate"])<=now: return None
        stage("source integrity")
        if any(x.get("delayed") or x.get("stale") or x.get("sandbox") or x.get("source") in ("sandbox","demo","preview") for x in (obj,ref,q)): return None
        stage("quote age")
        bt=time_of(q.get("bidTime") or q["quoteTime"]);at=time_of(q.get("askTime") or q["quoteTime"])
        if not all(timedelta(0)<=now-t<=timedelta(seconds=5) for t in (bt,at)): return None
        stage("price, size or spread")
        bid,ask,bs,az=(num(q[k]) for k in ("bidPrice","askPrice","bidSize","askSize"))
        if not (0<bid<=ask and ask-bid<=4*TICK and bs>=1 and az>=1 and aligned(bid) and aligned(ask)): return None
        stage("verified")
        return dict(contract=active,bid=bid,ask=ask,bid_size=bs,ask_size=az,at=min(bt,at).isoformat(),observed=now.isoformat(),source="Schwab")
    except (KeyError,TypeError,ValueError,OverflowError,AttributeError,OSError): return None

def independent_book(root,raw,received,diagnostics=None):
    if not isinstance(raw,dict): return None
    for obj in raw.values():
        if isinstance(obj,dict):
            ref=obj.get("reference") or {}
            if not isinstance(ref,dict): continue
            code=ref.get("futureActiveSymbol") or obj.get("symbol")
            if isinstance(code,str) and re.fullmatch("/?"+root+r"[HMUZ]\d{2}",code):
                return quote(root,raw,received,code,diagnostics=diagnostics)
    return None

def blank(day):
    return dict(version=VERSION,session=day,mode="PAPER_ONLY",real_trading=False,
                contract=None,bars=[],positions={},pending={},trades={s:[] for s in STRATEGIES},
                evaluations={s:0 for s in STRATEGIES},rejections={},last_bar=None,status="waiting",replay=None)
def reject(s,name):
    s["rejections"][name]=s["rejections"].get(name,0)+1
def record_decision(root,s,name,sig,now,state,reason):
    key="|".join((root,s["session"],s["version"],name,sig["time"]))
    ident=hashlib.sha256(key.encode()).hexdigest()
    s.setdefault("decisions",[]).append(dict(signal_id=ident,name=name,at=now.isoformat(),
        state=state,reason=reason,score=sig["score"],side=sig["side"],entry=sig["entry"],
        stop=sig["stop"],target=sig["target"],contract=s["contract"],bar=sig["time"]))
    return ident

def cancel_pending(root,s,now,reason):
    for name,sig in s["pending"].items():
        record_decision(root,s,name,sig,now,"rejected",reason)
        reject(s,reason)
    s["pending"]={}

def execute_pending(root,s,book,now,opened,closed,*,path="scan-15s"):
    """Same exact paper-only entry gates; independent of closed-bar evaluation."""
    if s["mode"]!="PAPER_ONLY" or s.get("real_trading") is not False:
        raise ValueError("paper-only invariant")
    if not opened<=now<closed:
        cancel_pending(root,s,now,"session closed")
        return
    if book and (not opened<=time_of(book["at"])<=now or now-time_of(book["at"])>timedelta(seconds=5)
                 or s.get("contract") and not same_contract(root,s["contract"],book["contract"])):
        book=None
    for name,sig in list(s["pending"].items()):
        if now-time_of(sig["seen_at"])>timedelta(seconds=65) or now>=closed-timedelta(minutes=5):
            record_decision(root,s,name,sig,now,"rejected","expired signal")
            reject(s,"expired signal");del s["pending"][name];continue
        if not book or time_of(book["at"])<=time_of(sig["seen_at"]): continue
        px=book["ask"] if sig["side"]==1 else book["bid"]
        p=entry(root,sig,px)
        remaining=DAILY+sum(t["pnl"] for t in s["trades"][name])
        if p and p["risk"]<=remaining and name not in s["positions"]:
            record_decision(root,s,name,sig,now,"filled","verified paper quote")
            s["positions"][name]=dict(**p,contract=book["contract"],filled_at=book["at"],fill_source=book["source"],
                execution_path=path,paper_decided_at=now.isoformat(),
                signal_to_decision_ms=round((now-time_of(sig["seen_at"])).total_seconds()*1000),
                execution_quote_observed_at=book.get("observed"),exit_policy=EXIT_POLICY)
        else:
            record_decision(root,s,name,sig,now,"rejected","risk/price gate")
            reject(s,"risk/price gate")
        del s["pending"][name]

def execute_exits(root,s,book,now,opened,closed,*,path="scan-15s"):
    """Structural stop/target and session cutoff for new fills; legacy fills unchanged."""
    if s["mode"]!="PAPER_ONLY" or s.get("real_trading") is not False:
        raise ValueError("paper-only invariant")
    if not opened<=now<closed or not book:
        return
    if not opened<=time_of(book["at"])<=now or now-time_of(book["at"])>timedelta(seconds=5):
        return
    for name,p in list(s["positions"].items()):
        if not book or not same_contract(root,p["contract"],book["contract"]) or time_of(book["at"])<=time_of(p["filled_at"]): continue
        px=book["bid"] if p["side"]==1 else book["ask"]
        # Old or unknown policies retain the exit rules in force when filled.
        # Keep the cutoff's canonical "time" reason for existing ledger/R5 consumers.
        legacy_timeout=(p.get("exit_policy")!=EXIT_POLICY and now-time_of(p["filled_at"])>=timedelta(minutes=30))
        reason=("stop" if p["side"]*(px-p["stop"])<=0 else "target" if p["side"]*(px-p["target"])>=0 else
                "time" if now>=closed-timedelta(minutes=5) or legacy_timeout else None)
        if reason:
            s["trades"][name].append(dict(**p,exit=px,exit_at=book["at"],exit_reason=reason,pnl=pnl(root,p,px),
                exit_decided_at=now.isoformat(),exit_execution_path=path,
                exit_quote_to_decision_ms=round((now-time_of(book["at"])).total_seconds()*1000)))
            del s["positions"][name]

def advance(root,s,bars,book,now,opened,closed,cash_open=None,*,verification=None):
    """Never recreate missed entries; only a quote after observation may fill a pending signal."""
    if s["mode"]!="PAPER_ONLY" or s.get("real_trading") is not False: raise ValueError("paper-only invariant")
    if not opened<=now<closed:
        cancel_pending(root,s,now,"session closed")
        return
    if book and (not opened<=time_of(book["at"])<=now or now-time_of(book["at"])>timedelta(seconds=5)
                 or s.get("contract") and not same_contract(root,s["contract"],book["contract"])):
        book=None
    execute_exits(root,s,book,now,opened,closed)
    execute_pending(root,s,book,now,opened,closed)
    if not bars or bars[-1]["time"]==s["last_bar"]: return
    s["last_bar"]=bars[-1]["time"]
    if (not timedelta(0)<=now-time_of(bars[-1]["time"])<=timedelta(seconds=85) or now>=closed-timedelta(minutes=6)):
        reject(s,"stale/incomplete closed bars or cutoff");return
    if verification is None:
        signals, count, complete = research_signals(bars,opened,cash_open)
    else:
        # Capture the one real evaluation, before downstream eligibility rules.
        from time import perf_counter_ns
        from . import asof_r4
        from pathlib import Path
        started = datetime.now(timezone.utc)
        start_ns = perf_counter_ns()
        signals, count, complete = research_signals(bars,opened,cash_open)
        elapsed_ms = (perf_counter_ns()-start_ns)/1e6
        try:
            verification.append(asof_r4.build(root,s,bars,signals,count,complete,opened,closed,cash_open,
                now,started,elapsed_ms,hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),quote_verified=bool(book)))
        except Exception:
            asof_r4.warning()
    s.update(continuous_minutes=count,anchor_complete=complete)
    for name,sig in signals.items():
        s["evaluations"][name]+=1
        if name not in s["positions"] and name not in s["pending"] and sum(t["pnl"] for t in s["trades"][name])>-DAILY:
            ident=record_decision(root,s,name,sig,now,"pending",sig["reason"])
            s["pending"][name]=dict(**sig,seen_at=now.isoformat(),signal_id=ident)
        else:
            reason="existing position" if name in s["positions"] else "pending signal" if name in s["pending"] else "daily loss"
            record_decision(root,s,name,sig,now,"rejected",reason)
            reject(s,reason)
def save(j,root,day,now,s,*,verified_receipt=False,evidence_ticket=None):
    # The old journal-backed R5 outbox is intentionally not invoked.
    return evidence.record_save(_save_incumbent,j,root,day,now,s,verified_receipt=verified_receipt,
                                ticket=evidence_ticket,worker_file=__file__)

def _save_incumbent(j,root,day,now,s,*,verified_receipt=False,commit_probe=None):
    ident=f"{KIND}:{root}:{day}"
    with j.connection() as db:
        q=s.get("quote")
        if q and (q.get("observed")==now.isoformat() or verified_receipt and
                  time_of(q["at"])<=time_of(q["observed"])<=now and now-time_of(q["at"])<=timedelta(seconds=5)):
            key=f'futures_book_v1:{root}:{q["contract"]}:{q["at"]}'
            if j._insert(db,key,root,"futures_book_v1",day,time_of(q["observed"]),q):
                s["quote_count"]=s.get("quote_count",0)+1
        db.execute(j.sql("INSERT INTO qd25_observation(id,symbol,kind,scope,origin,payload) VALUES(?,?,?,?,?,?) "
                         "ON CONFLICT(id) DO UPDATE SET origin=excluded.origin,payload=excluded.payload"),
                   (ident,root,KIND,day,now.isoformat(timespec="microseconds"),json.dumps(s,allow_nan=False,separators=(",",":"))))
        # The journal commits on context exit. No evidence I/O inside the transaction.
        if commit_probe is not None:
            commit_probe(db)

def collect(root,s,feed,streamed,sample,opened,closed,now):
    """Append only. Retain exact prior observations across rolling Webull requests/restarts."""
    snap=feed.snapshot if feed and not feed.error else None
    webull_ok=snap and not snap.meta.get("sandbox") and snap.meta.get("delay_minutes")==0
    source=s.get("bar_source")
    if source=="Webull" or (not source and webull_ok and
                            (not sample or same_contract(root,feed.obj.get("contract"),sample["contract"]))):
        if not webull_ok: raise ValueError("unverified feed")
        code=feed.obj["contract"]
        if snap.meta.get("symbol")!=code: raise ValueError("contract mismatch")
        contract_key(root,code)
        incoming=normalize_bars(feed.obj["points"],opened,closed,now)
        source="Webull"
    else:
        code=(sample or {}).get("contract") or s.get("contract")
        if not code: raise ValueError("Schwab book unavailable")
        if any(b is None for b in streamed): raise ValueError("bar history revised or truncated")
        incoming=normalize_bars(streamed,opened,closed,now)
        source="Schwab"
    if s["contract"] and s["contract"]!=code: raise ValueError("rollover: no mixed histories")
    if not incoming: raise ValueError("no completed bars")
    previous={b["time"]:b for b in s["bars"]}
    for bar in incoming:
        if bar["time"] in previous and previous[bar["time"]]!=bar:
            raise ValueError("bar history revised or truncated")
        if s["bars"] and bar["time"]<=s["bars"][-1]["time"] and bar["time"] not in previous:
            continue  # Never retroactively fill a gap that affected paper decisions.
        previous[bar["time"]]=bar
    bars=list(previous.values())
    if now-time_of(bars[-1]["time"])>timedelta(seconds=85):
        raise ValueError("stale bars")
    s.update(bars=bars,contract=code,bar_source=source)


def cycle(j,webull,schwab,now,assert_lock=lambda:None,stopping=None,*,coordinator=None):
    from market_session import rth_bounds
    from . import asof_r4
    # The legacy R4 verification archive writes to the primary journal.
    # Keep it off in this dedicated-evidence candidate, even if its old flag is set.
    capture_asof = False
    from .sessions import window
    current=window(now)
    if not current: return
    date,opened,closed=current
    day=str(date)
    cash=rth_bounds(date)
    cash_open=cash[0] if cash else None
    raw={}
    stream=getattr(schwab,"paper_stream",None)
    if now<closed and schwab:
        try: raw=schwab.client._get("/quotes",{"symbols":"/MES,/MNQ","fields":"quote,reference"})
        except Exception: pass
    if coordinator and getattr(coordinator,"sampler",None) is not None and raw:
        try:coordinator.sampler.ingest(raw,datetime.now(timezone.utc))
        except Exception:pass
    for root in SPEC:
        if stopping and stopping.is_set(): return
        prior=j.records(root,KIND,scope=day,limit=1)
        evidence_ticket=evidence.snapshot(prior[0]["payload"] if prior else None,__file__)
        s=prior[0]["payload"] if prior else blank(day)
        if not prior:
            previous=j.records(root,KIND,limit=1)
            if previous and (previous[0]["payload"].get("positions") or previous[0]["payload"].get("status")=="prior session unresolved; entries blocked"):
                s["status"]="prior session unresolved; entries blocked"
            s["version"]=VERSION+"-globex.1"
        received=datetime.now(timezone.utc)
        if received<opened or received>=closed+timedelta(minutes=30): return
        s.update(opened=opened.isoformat(),closed=closed.isoformat())
        if s["status"]=="prior session unresolved; entries blocked":
            if not prior:
                assert_lock();save(j,root,day,received,s,evidence_ticket=evidence_ticket)
            continue
        trading=opened<=received<closed
        s["quote_check"]=("quote unavailable" if not raw else "active symbol missing") if trading else "closed"
        sample=independent_book(root,raw,received,s) if trading else None
        if sample and time_of(sample["at"])<opened: sample=None
        s["quote"]=sample
        try:
            streamed=[]
            contract=(sample or {}).get("contract") or s["contract"]
            if contract and stream and hasattr(stream,"lab_bars") and s.get("bar_source")!="Webull":
                streamed=stream.lab_bars(day,root,"/"+contract.lstrip("/"))
            feed=None
            if webull and s.get("bar_source")!="Schwab":
                feed=webull.globex_activity(root,day)
                s["webull_check"]=("access denied" if feed.error and feed.error.status=="FUTURES ACCESS DENIED"
                                   else "unavailable" if feed.error else "received" if feed.snapshot else "waiting")
            collect(root,s,feed,streamed,sample,opened,closed,min(received,closed))
            if sample and not same_contract(root,s["contract"],sample["contract"]):
                raise ValueError("contract mismatch")
            s["status"]=s["bar_source"]+(" · verified bars and quote" if sample else " · verified bars; quote unavailable, fills blocked")
            ready=True
        except Exception as exc:
            detail=str(exc) if str(exc) in ("Schwab book unavailable","stale bars","bar history revised or truncated","rollover: no mixed histories","contract mismatch","no completed bars","unverified feed","invalid futures bar","contract identity") else type(exc).__name__
            s["status"]="data blocked: "+detail
            ready=False
        from paper_stream_guard import REASONS
        reason = getattr(stream, "reason", None)
        s["stream_reason"] = reason if isinstance(reason, str) and reason in REASONS else None
        # Read only previously committed options context outside the execution lock.
        external={}
        parity_enabled=bool(coordinator and getattr(coordinator,"parity",False))
        if parity_enabled and ready and trading and s["bars"] and s["bars"][-1]["time"]!=(s.get("parity") or {}).get("last_bar"):
            try:
                from .parity import external_context
                external=external_context(j,root,day,received,cash,s["bars"][-1]["time"])
                if coordinator.sampler is not None:
                    sampled=coordinator.sampler.features(root,s["contract"],s["bars"][-1]["time"],received)
                    if sampled:external["_sampled_native"]=sampled
            except Exception:
                pass
        # A prior unresolved research book must not silently restart; baseline is independent.
        parity_prior_block=False
        if parity_enabled and not prior:
            previous=j.records(root,KIND,limit=1)
            old=(previous[0]["payload"].get("parity") or {}) if previous else {}
            parity_prior_block=bool(old.get("positions") or old.get("prior_unresolved"))
        # Network reads and bar normalization stay outside the execution lock.
        # The fast loop changes only pending/positions/ledger/decisions/quote.
        # Re-read the committed row, merge exclusively scan-owned fields,
        # then run the legacy fallback/exit/strategy pass atomic with fast fills.
        verification = [] if capture_asof else None
        with coordinator.guard(root) if coordinator else nullcontext():
            if coordinator:
                latest=j.records(root,KIND,scope=day,limit=1)
                if bool(latest)!=bool(prior):
                    raise RuntimeError("futures session changed during scan")
                evidence_ticket=evidence.snapshot(latest[0]["payload"] if latest else None,__file__)
                if latest:
                    current=latest[0]["payload"]
                    if current.get("version")!=s.get("version") or current.get("session")!=day:
                        raise RuntimeError("futures session identity changed during scan")
                    for field in ("opened","closed","bars","contract","bar_source","status",
                                  "quote","quote_check","webull_check","stream_reason"):
                        if field in s:
                            if field=="quote" and s[field] and current.get(field) and time_of(current[field]["at"])>time_of(s[field]["at"]):
                                continue
                            current[field]=s[field]
                    s=current
            if not trading:
                if s["bars"] and (not s.get("replay") or s["replay"].get("bars")!=len(s["bars"])):
                    s["replay"]=replay(root,s["bars"],opened,closed,cash_open)
                    s["replay"]["bars"]=len(s["bars"])
                cancel_pending(root,s,received,"session closed")
                s["status"]="closed; unresolved simulated positions" if s["positions"] else "closed"
            else:
                if not ready: cancel_pending(root,s,received,"feed blocked")
                # Recheck quote age after reads and normalization. Never submit or infer an exit.
                at=datetime.now(timezone.utc)
                book=quote(root,raw,at,s["contract"],diagnostics=s) if s["contract"] and sample else None
                if s["contract"] and not book:
                    s["quote"]=None
                    if ready: s["status"]=s["bar_source"]+" · verified bars; quote unavailable, fills blocked"
                advance(root,s,s["bars"] if ready else [],book,at,opened,closed,cash_open,verification=verification)
            # Research state is separate from the incumbent ledger and failure
            # cannot prevent a valid baseline save. Never backfill old signals.
            if parity_enabled or s.get("parity"):
                from copy import deepcopy
                from . import parity
                p=s.get("parity")
                try:
                    if not p and parity_enabled and trading and (ready or parity_prior_block):
                        p=parity.blank(day,s["contract"],at)
                        if s["bars"]:p["initial_bar"]=p["last_bar"]=s["bars"][-1]["time"]
                        if parity_prior_block: p["prior_unresolved"]=True
                    if p:
                        p=deepcopy(p)
                        if p.get("prior_unresolved"):
                            p["status"]="Prior research position unresolved · entries blocked"
                        elif not trading:
                            cancel_pending(root,p,received,"session closed")
                            p["status"]="Closed · unresolved research positions" if p["positions"] else "Closed"
                        elif not parity_enabled or not ready or not same_contract(root,p["contract"],s["contract"]):
                            cancel_pending(root,p,at,"research disabled or feed blocked")
                            execute_exits(root,p,book,at,opened,closed)
                            p["status"]="Partial · research entries blocked"
                            p["coverage_partial"]=True
                        else:
                            # Keep only as-of context; never attach later options observations.
                            parity.advance(root,p,s["bars"],book,at,opened,closed,cash_open,external)
                            p["status"]="Forward paper research"
                        s["parity"]=p
                except Exception as exc:
                    # Drop pending research rather than authorize a stale candidate.
                    if s.get("parity"):
                        cancel_pending(root,s["parity"],at if trading else received,"research error")
                        s["parity"]["status"]="Partial · "+type(exc).__name__
                        s["parity"]["coverage_partial"]=True
                    else:
                        s["parity_issue"]="Research unavailable · "+type(exc).__name__
            if stopping and stopping.is_set(): return
            assert_lock()
            # In fast mode persist the actual revalidated receipt/upsert time.
            saved_at=datetime.now(timezone.utc) if coordinator else received
            save(j,root,day,saved_at,s,verified_receipt=bool(coordinator and s.get("quote")),evidence_ticket=evidence_ticket)
            if coordinator: coordinator.observe(root,day,s)
        # Persist only after incumbent paper save succeeds. A separate insert
        # cannot roll back or mutate the primary ledger; archive failures are
        # explicitly missing evidence and must not trigger re-evaluation.
        if verification:
            try:
                asof_r4.persist(j,verification[0])
            except Exception:
                asof_r4.warning()
        if ready and trading:
            try:
                from orb_observer import futures
                futures(j, root, day, cash_open, saved_at, s)
            except Exception as exc:
                print("ORB futures shadow unavailable", type(exc).__name__)
    if stream and stopping is not None and hasattr(stream,"start_lab"):
        assert_lock()
        stream.start_lab(date,opened,closed,lambda: not stopping.is_set())
