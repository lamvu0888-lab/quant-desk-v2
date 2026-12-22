"""Offline comparison; three separately qualified clocks. Never opens a connection."""
import argparse
import json
import math
from collections import Counter
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from . import alert_r5 as E, capture_r5 as C, evidence_identity_r5 as I

def clock_at(t,series):
    t=E.timestamp(t)
    return next((c for c in (series if isinstance(series,list) else [series]) if c is not None and
                 E.timestamp(c["valid_from_utc"])<=t<=E.timestamp(c["valid_through_utc"])),None)

def interval(a,b,ac,bc):
    if a is None or b is None:return None
    x,y=clock_at(a,ac),clock_at(b,bc)
    if x is None or y is None:return None
    u=x["uncertainty_ms"]+y["uncertainty_ms"]
    if u>50:return None
    c=(E.timestamp(b)-E.timestamp(a)).total_seconds()*1000+x["offset_ms"]-y["offset_ms"]
    if c+u<0:return None
    return [max(0,c-u),max(0,c+u)]

def rounded(x):
    return [round(x[0],3),round(x[1],3)] if x is not None else None

def objective(xs):
    upper=sorted(x[1] for x in xs)
    if not upper:return None
    return dict(n=len(upper),p95_upper_ms=round(upper[math.ceil(.95*len(upper))-1],3),
                max_upper_ms=round(upper[-1],3))

def compare(signed_source,win,diagnostics,signed_bounds,producer_clock,key,*,producer_closure_verified=False):
    src=C.checked(signed_source,key)
    bounds=C.checked(signed_bounds,key)
    I.validate(src,"SOURCE");I.validate(win,"WINDOWS")
    E.require(src["scope"]==win["scope"] and src["mode"]==win["mode"],"EVIDENCE_SCOPE")
    C.exact(bounds,{"schema","scope","roots"},"BOUNDS")
    E.require(bounds["schema"]=="QD_R5_COMMIT_BOUNDS_V1" and
              {k:v for k,v in bounds["scope"].items() if k!="source_commit"}==src["scope"] and
              len(bounds["scope"]["source_commit"])==40 and
              all(c in "0123456789abcdef" for c in bounds["scope"]["source_commit"]),"BOUNDS_SCOPE")
    C.exact(bounds["roots"],set(C.ROOTS),"BOUNDS_ROOTS")
    C.exact(diagnostics,set(C.ROOTS),"DIAGNOSTICS")
    producer_clock=C.clock_series(producer_clock)
    # Reuse exact sequence/identity/display validator with clocks intentionally unset.
    identity,_=I.compare(dict(src,clock=None),dict(win,clock=None))
    report={}
    for root in C.ROOTS:
        s=next(x for x in src["streams"] if x["root"]==root)
        w=next(x for x in win["streams"] if x["root"]==root)
        d=diagnostics[root]
        C.exact(d,{"final_watermark","arrival_faults_or_incomplete","unconfirmed_receipts",
                   "receipt_attempts","deduplicated_replays","receipt_to_display_ms"},"DIAGNOSTICS")
        E.require(all(type(d[k]) is int and d[k]>=0 for k in ("arrival_faults_or_incomplete","unconfirmed_receipts","receipt_attempts","deduplicated_replays")),"DIAGNOSTICS")
        entries=bounds["roots"][root]
        E.require(type(entries) is list and len(entries)==len(s["events"]),"BOUNDS_COVERAGE")
        displays={}
        for r in d["receipt_to_display_ms"]:
            C.exact(r,{"sequence","ms"},"DISPLAY_TIME")
            E.require(type(r["sequence"]) is int and r["sequence"] not in displays and I.numeric(r["ms"]) and r["ms"]>=0,"DISPLAY_TIME")
            displays[r["sequence"]]=r["ms"]
        accepted={e["sequence"]:e for e in w["events"] if e["accepted"]}
        samples=[];missing=0;ctrs=[];eligible=0
        for e,b in zip(s["events"],entries):
            C.exact(b,{"sequence","event_id","lower_utc","upper_utc"},"BOUND")
            E.require((b["sequence"],b["event_id"],b["upper_utc"])==(e["sequence"],e["event_id"],e["committed_utc"]) and
                      E.timestamp(src["scope"]["start_utc"])<=E.timestamp(b["lower_utc"])<=E.timestamp(b["upper_utc"])<=E.timestamp(src["scope"]["end_utc"]),"BOUND_IDENTITY")
            if e["event_type"]=="REJECTED":continue
            eligible+=1;seq=e["sequence"];r=accepted.get(seq)
            if not r or seq not in identity["roots"][root]["matched_sequences"]:
                missing+=1;continue
            pub,rec=e["published_utc"],r["received_utc"]
            lo,hi=b["lower_utc"],b["upper_utc"]
            # Commit occurred within save-call bounds. Earliest commit gives conservative upper.
            def commit_to(t,clock):
                a=interval(hi,t,producer_clock,clock);z=interval(lo,t,producer_clock,clock)
                return [a[0],z[1]] if a is not None and z is not None and a[0]<=z[1] else None
            cp=commit_to(pub,src["clock"]);pr=interval(pub,rec,src["clock"],win["clock"])
            cr=commit_to(rec,win["clock"]);rd=displays.get(seq)
            if any(x is None for x in (cp,pr,cr,rd)):missing+=1
            else:ctrs.append(cr)
            samples.append(dict(sequence=seq,event_id=e["event_id"],commit_to_publication_ready_ms=rounded(cp),
                                publication_ready_to_full_receipt_ms=rounded(pr),commit_to_full_receipt_ms=rounded(cr),
                                receipt_to_display_monotonic_ms=rd))
        diag_ok=(d["final_watermark"]==s["watermark"] and d["receipt_attempts"]==len(w["events"]) and
                 d["deduplicated_replays"]==sum(not e["accepted"] for e in w["events"]) and
                 d["arrival_faults_or_incomplete"]==d["unconfirmed_receipts"]==0 and
                 set(displays)=={e["sequence"] for e in w["events"] if e["accepted"] and e["display_count"]==1})
        m=objective(ctrs);ident=identity["roots"][root]
        good=(ident["identity"]=="MATCHED" and diag_ok and eligible>0 and missing==0 and
              m is not None and m["p95_upper_ms"]<=500 and m["max_upper_ms"]<=2000)
        report[root]=dict(identity=ident["identity"],eligible=eligible,unmeasured=missing,
                          source_missing=ident["source_missing"],windows_missing=ident["windows_missing"],
                          duplicate_receipt_sequences=ident["duplicate_receipt_sequences"],
                          duplicate_displays=ident["display_count_mismatch"],identity_conflicts=ident["identity_conflicts"],
                          diagnostics_complete=diag_ok,commit_to_receipt_objective=m,samples=samples,pass_offline=good)
    good=all(x["pass_offline"] for x in report.values())
    # Live data still requires operator provenance and independent producer no-fault review.
    status=("SYNTHETIC_COMPARISON_PASS" if src["mode"]=="SYNTHETIC" else "SANITIZED_COMPARISON_PASS") if good and producer_closure_verified is True else "NOT_ACCEPTED"
    return dict(schema="QD_R5_SEPARATE_EVIDENCE_COMPARISON_V1",status=status,source_commit=bounds["scope"]["source_commit"],
                mode=src["mode"],scope=src["scope"],producer_closure_verified=producer_closure_verified is True,roots=report,
                limitations=["Publication-ready is before durable publication-sidecar write and serialization, not wire-send.",
                             "Commit bounds use save-call entry and return, not a database-server exact commit timestamp.",
                             "Clock offsets are local minus UTC; independently qualified producer/publisher/Windows evidence is required.",
                             "Windows export relies on locally verified receipt/display journal; capture does not prove broker execution."])

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ("source","windows","diagnostics","bounds","producer-clock","public-key"):p.add_argument("--"+name,required=True)
    p.add_argument("--producer-closure-reviewed",action="store_true")
    a=p.parse_args()
    try:
        keypath=Path(a.public_key);E.require(keypath.stat().st_size<=128,"KEY_SIZE")
        key=Ed25519PublicKey.from_public_bytes(bytes.fromhex(keypath.read_text().strip()))
        vals=[I.read_input(getattr(a,n))[0] for n in ("source","windows","diagnostics","bounds","producer_clock")]
        result=compare(*vals,key,producer_closure_verified=a.producer_closure_reviewed)
        code=0 if result["status"].endswith("COMPARISON_PASS") else 2
    except Exception:
        result=dict(status="INVALID_OR_UNSAFE_INPUT");code=3
    print(json.dumps(result,indent=2,sort_keys=True));return code

if __name__=="__main__":raise SystemExit(main())
