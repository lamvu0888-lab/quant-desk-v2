"""Windows separate, read-only observation and independent local strategy comparison.
No real order methods in this release. Any uncertain live schema blocks progression.
"""
from datetime import timedelta,timezone
from getpass import getpass
from pathlib import Path
from time import monotonic,perf_counter_ns
import argparse,json,re,sys
from futures_lab.sessions import window
from futures_lab import engine
from .market import require,GateError,utcnow,verified_quote,normalize_history
from .transport import ReadOnlyAPI,confirmed_practice
from .hub import Hub
from .local_engine import LocalEngine,prepare
from .research import PROTO,Receiver,unseal,secret,now_ms

def save_summary(path,obj):
    p=Path(path)
    p.parent.mkdir(parents=True,exist_ok=True)
    require(not p.exists(),"evidence already exists; use new directory")
    with p.open("x",encoding="utf-8") as f:json.dump(obj,f,indent=2,allow_nan=False)

def observe(args):
    api=ReadOnlyAPI();user=market=None
    result=dict(mode="READ_ONLY",order_requests=0,account_verified=False,contracts={},quotes={},local_decisions=[],
                timings=[],status="STOPPED")
    try:
        api.login(input("TopstepX username (local only): ").strip(),getpass("API key (hidden): "))
        accounts=api.accounts()
        require(accounts,"no visible Practice-labelled account")
        for i,a in enumerate(accounts,1):print(f"{i}. {a['name']} (local only)")
        ix=int(input("Select the Practice account visible in TopstepX: "))
        require(1<=ix<=len(accounts),"invalid account selection")
        account=accounts[ix-1]
        result["position_snapshot"]=api.inspect(account)
        contracts={root:api.contract(root) for root in ("MES","MNQ")}
        result["contracts"]={r:{"contract":c.name,"tick":c.tick,"tick_value":c.tick_value} for r,c in contracts.items()}
        print("Practice account selected; snapshot and instrument identity checked.")
        user=Hub("user",api._token)
        user.subscribe("SubscribeAccounts")
        for method in ("SubscribeOrders","SubscribePositions","SubscribeTrades"):user.subscribe(method,account["id"])
        until=monotonic()+25
        while monotonic()<until:
            event=user.next(timeout=2)
            if event and event[0]=="GatewayUserAccount":
                require(len(event[1])==1 and isinstance(event[1][0],dict),"unknown account event schema")
                update=event[1][0]
                if update.get("id")==account["id"]:
                    require(confirmed_practice(account,update),"Practice simulation/visibility not confirmed")
                    result["account_verified"]=True
                    break
        # Account callbacks might be change-only; do not fabricate initial update.
        print("Simulated account hub confirmation:",result["account_verified"])
        market=Hub("market",api._token)
        for c in contracts.values():market.subscribe("SubscribeContractQuotes",c.id)
        local=LocalEngine();next_history={r:0. for r in contracts};candidates={};byid={c.id:c for c in contracts.values()}
        until=monotonic()+args.seconds
        while monotonic()<until:
            event=market.next(timeout=2)
            if not event:continue
            target,argv=event
            if target!="GatewayQuote":continue
            require(len(argv)==2 and argv[0] in byid,"unknown quote subscription identity")
            c=byid[argv[0]]
            received=utcnow()
            try:q=verified_quote(c,argv[0],argv[1],received)
            except (GateError,ValueError,KeyError,TypeError):
                # A stale/invalid quote must never be interpreted as a fill.
                result.setdefault("quote_rejections",0);result["quote_rejections"]+=1;continue
            r=c.root
            result["quotes"][r]=result["quotes"].get(r,0)+1
            if args.bar_semantics and monotonic()>=next_history[r]:
                next_history[r]=monotonic()+60
                session=window(received)
                if session and session[1]<=received<session[2]-timedelta(minutes=6):
                    end=received.replace(second=0,microsecond=0)
                    try:
                        rows=api.history(c,session[1],end)
                        checked_at=utcnow()
                        bars=normalize_history(rows,session[1],session[2],checked_at,args.bar_semantics)
                        # The shared strategy module resets at cash open; use XNYS calendar.
                        from exchange_calendars import get_calendar
                        cal=get_calendar("XNYS")
                        cash=cal.session_open(str(session[0])).to_pydatetime() if cal.is_session(str(session[0])) else None
                        candidates[r]=local.evaluate(c,bars,checked_at,session[1],session[2],cash)
                        for d in candidates[r]:
                            result["local_decisions"].append(dict(id=d.id,root=r,strategy=d.strategy,version=d.version,
                                bar=d.bar_at,side=d.side,score=d.score,evaluation_ms=d.evaluation_ms))
                    except (GateError,ValueError,KeyError,TypeError):
                        result.setdefault("bar_rejections",0);result["bar_rejections"]+=1
            if r in candidates:
                outstanding=[]
                for d in candidates[r]:
                    if q.at<=d.created:
                        outstanding.append(d);continue
                    try:
                        order=prepare(d,q,utcnow())
                        result.setdefault("local_prepared",[]).append({k:order[k] for k in ("execution_id","root","strategy","prepare_ms","planned_risk")})
                    except GateError:continue
                candidates[r]=outstanding
            if args.seconds<=60 and all(result["quotes"].get(r,0)>0 for r in contracts) and not args.bar_semantics:break
        result["status"]="READ_ONLY_VERIFIED" if result["account_verified"] and all(result["quotes"].get(r,0)>0 for r in contracts) else "READ_ONLY_INCOMPLETE"
    except (GateError,ValueError,KeyError,TypeError,KeyboardInterrupt):
        result["status"]="STOPPED_ON_VALIDATION_OR_TRANSPORT"
    finally:
        if user:user.close()
        if market:market.close()
        result["timings"]=api.timings
        api.close()
        save_summary(args.output,result)
        print("Status:",result["status"],"; sanitized summary written. No order requests.")
    return 0 if result["status"]=="READ_ONLY_VERIFIED" else 2

def research_watch(args):
    from websockets.sync.client import connect
    from urllib.parse import urlparse
    base=input("Separate futures research relay URL: ").strip().rstrip("/")
    u=urlparse(base)
    require(u.scheme=="wss" and u.netloc and not u.username and not u.password and not u.query and not u.fragment
            and not u.path and "paper-mirror-8" not in u.netloc and "vanquish" not in u.netloc.lower(),"separate futures WSS relay required")
    view=getpass("Futures observer key: ");secret(view)
    pk=input("Futures publisher public key: ").strip();secret(pk)
    receiver=Receiver();out=[];status="STOPPED"
    try:
        with connect(base+"/observe",additional_headers={"Authorization":"Bearer "+view},compression=None,
                     open_timeout=8,close_timeout=1,ping_interval=12,ping_timeout=10) as ws:
            require(ws.recv(timeout=8)==PROTO,"wrong relay")
            print("AUTHENTICATED research-only. No order capabilities.")
            until=monotonic()+args.seconds
            while monotonic()<until:
                try:frame=ws.recv(timeout=min(5,max(.1,until-monotonic())))
                except TimeoutError:continue
                wall=now_ms();start=perf_counter_ns()
                obj=unseal(frame,pk,view);e=receiver.verify(obj)
                out.append(dict(signal_id=e["signal_id"],root=e["root"],strategy=e["name"],state=e["state"],
                    source_at=e["at"],hook_ms=obj["hook_ms"],published_ms=obj["published_ms"],pc_received_ms=wall,
                    clock_uncorrected_delivery_ms=wall-obj["published_ms"],verification_ms=(perf_counter_ns()-start)/1e6))
            status="OBSERVED"
    except (GateError,ValueError,KeyError,KeyboardInterrupt,ConnectionError):status="STOPPED"
    except Exception:status="STOPPED"
    save_summary(args.output,dict(mode="RESEARCH_ONLY",status=status,events=out,order_requests=0))
    print(status,"— no execution; saved sanitized research observations.")
    return 0 if status=="OBSERVED" else 2

def main():
    p=argparse.ArgumentParser()
    p.add_argument("mode",choices=["observer","research","practice-gate"])
    p.add_argument("--seconds",type=int,default=60)
    p.add_argument("--output",required=True)
    p.add_argument("--bar-semantics",choices=["start","end"])
    a=p.parse_args()
    require(1<=a.seconds<=7200,"test duration out of range")
    if a.mode=="practice-gate":
        print("Practice order endpoints are LOCKED pending actual account/bracket/market schema verification. Run Observer first.")
        return 3
    return observe(a) if a.mode=="observer" else research_watch(a)
if __name__=="__main__":raise SystemExit(main())
