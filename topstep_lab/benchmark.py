"""Eight-case offline benchmark. No authentication, network, or actual order requests."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from time import perf_counter_ns
from statistics import median,mean
from random import Random
from dataclasses import asdict
import argparse,json,math
from .market import resolve,verified_quote,GateError,require
from .local_engine import Decision,prepare,LocalEngine
from .execution import Ledger,MockPractice
from .research import Sender,Receiver,seal,unseal,pubkey
from futures_lab import engine

def fixture(root):
    return resolve(root,[dict(id="CON.F.US."+root+".H27",name=root+"H7",symbolId="F.US."+root,
       activeContract=True,tickSize=.25,tickValue=engine.SPEC[root]*.25)])
def metrics(values):
    if not values:return None
    values=sorted(values)
    return dict(n=len(values),minimum=min(values),median=median(values),mean=mean(values),
                p95=values[math.ceil(len(values)*.95)-1] if len(values)>=20 else None,
                p99=values[math.ceil(len(values)*.99)-1] if len(values)>=100 else None,maximum=max(values))
def run(output):
    p=Path(output)
    p.mkdir(parents=True,exist_ok=False)
    cases=[];result={"mode":"OFFLINE_MOCK","actual_api_requests":0,"actual_orders":0,"cases":cases,"status":"RUNNING"}
    t=datetime(2026,12,21,15,tzinfo=timezone.utc)
    try:
        for i,(root,side,qty,scenario) in enumerate([
            ("MES",1,1,"roundtrip"),("MES",-1,1,"roundtrip"),
            ("MNQ",1,1,"roundtrip"),("MNQ",-1,1,"roundtrip"),
            ("MES",1,1,"cancel"),("MNQ",-1,1,"reject"),
            ("MES",-1,2,"roundtrip"),("MNQ",1,1,"timeout")],1):
            c=fixture(root);px=6000 if root=="MES" else 22000
            d=Decision(f"{i:064x}",c,"synthetic fixture",engine.VERSION,t.isoformat(),t,side,px,px-side*2,px+side*5,80,0.)
            book=dict(symbol=c.symbol,timestamp=(t+timedelta(milliseconds=5)).isoformat(),bestBid=px-.25,bestAsk=px)
            at=t+timedelta(milliseconds=6);start=perf_counter_ns()
            q=verified_quote(c,c.id,book,at);quote_ms=(perf_counter_ns()-start)/1e6
            plan=prepare(d,q,at,qty)
            db=Ledger(p/f"case-{i}.sqlite")
            try:
                mstart=perf_counter_ns()
                state,stored,filled,exited=MockPractice(db).run(plan,scenario)
                elapsed=(perf_counter_ns()-mstart)/1e6
                events=[dict(action=x[0],elapsed_ms=x[1]) for x in db.db.execute("SELECT action,ms FROM events ORDER BY rowid")]
                expected={"roundtrip":"CLOSED","cancel":"CANCELLED","reject":"REJECTED","timeout":"UNKNOWN"}[scenario]
                require(state==expected and stored==plan,"mock lifecycle mismatch")
                require((filled==exited==qty) if scenario=="roundtrip" else (filled==exited==0),"quantity mismatch")
                case=dict(case=i,root=root,contract=c.name,side=side,quantity=qty,scenario=scenario,actual_state=state,expected_state=expected,
                          filled=filled,exited=exited,quote_validation_ms=quote_ms,prepare_ms=plan["prepare_ms"],
                          mock_lifecycle_ms=elapsed,mock_durable_dispatch_ms=events[0]["elapsed_ms"],events=events,passed=True)
                cases.append(case)
                (p/f"case-{i}.json").write_text(json.dumps(case,indent=2),encoding="utf-8")
            finally:db.close()
        result["status"]="PASS"
    except Exception:
        result["status"]="FAIL"
        raise
    finally:
        for stage in ("quote_validation_ms","prepare_ms","mock_durable_dispatch_ms","mock_lifecycle_ms"):
            result[stage]=metrics([x[stage] for x in cases])
        result["accuracy"]={"matching":sum(x["passed"] for x in cases),"total_expected":8}
        (p/"Summary.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    return result
def main():
    a=argparse.ArgumentParser();a.add_argument("--output",required=True)
    result=run(a.parse_args().output)
    print(json.dumps(result,indent=2))
if __name__=="__main__":main()
