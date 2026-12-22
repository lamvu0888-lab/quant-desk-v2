"""Offline-only comparison of independently exported, already authorized sanitized R5 evidence.
No networking, database, credentials, or broker route. Exit 0 = comparison pass; 2 = mismatch/
incomplete/latency unverified; 3 = malformed or unsafe evidence. Synthetic pass is never live pass.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import sys
import uuid

MAX_BYTES = 12 * 1024 * 1024
MAX_SEQ = 100000
ROOTS = ("MES", "MNQ")
TYPES = ("PENDING", "PAPER_FILLED", "CANCELLED", "PAPER_EXIT", "REJECTED")
HEX = re.compile(r"[0-9a-f]{64}\Z")
COMMON = {"sequence", "event_id", "original_signal_id", "payload_sha256",
          "content_sha256", "event_type"}
HEADER = {"schema", "kind", "mode", "scope", "safety", "clock", "streams"}
SAFETY = {"practice_gate":"LOCKED", "combine_gate":"LOCKED", "account_requests":0,
          "order_requests":0, "production_writes":0}
SCHEMA = "QD_R5_SANITIZED_ALERT_COMPARISON_V1"

def require(ok, code):
    if not ok: raise ValueError(code)

def exact(x, keys, code):
    require(type(x) is dict and set(x) == keys, code)

def integer(x, lo, hi):
    return type(x) is int and lo <= x <= hi

def numeric(x):
    return type(x) in (int, float) and math.isfinite(x)

def timestamp(x):
    require(type(x) is str and len(x) <= 40, "UTC_TIMESTAMP")
    try: t = datetime.fromisoformat(x)
    except ValueError: raise ValueError("UTC_TIMESTAMP") from None
    require(t.tzinfo is not None and t.utcoffset() == timezone.utc.utcoffset(t), "UTC_TIMESTAMP")
    return t

def digest(x):
    return type(x) is str and bool(HEX.fullmatch(x))

def no_duplicate_keys(pairs):
    d = {}
    for k,v in pairs:
        require(k not in d, "DUPLICATE_JSON_KEY")
        d[k] = v
    return d

def read_input(path):
    p = Path(path)
    require(p.is_file() and p.stat().st_size <= MAX_BYTES, "INPUT_FILE_OR_SIZE")
    raw = p.read_bytes()
    require(len(raw) <= MAX_BYTES, "INPUT_SIZE")
    return json.loads(raw, object_pairs_hook=no_duplicate_keys,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("NONFINITE_JSON"))), hashlib.sha256(raw).hexdigest()

def validate_clock(c):
    if c is None: return
    if type(c) is list:
        require(0<len(c)<=1440 and all(type(x) is dict for x in c), "CLOCK_SERIES")
        for x in c: validate_clock(x)
        for a,b in zip(c,c[1:]):
            require(timestamp(a["valid_through_utc"])<timestamp(b["valid_from_utc"]), "CLOCK_SERIES_OVERLAP")
        return
    exact(c, {"offset_ms", "uncertainty_ms", "valid_from_utc", "valid_through_utc"}, "CLOCK_SCHEMA")
    require(numeric(c["offset_ms"]) and abs(c["offset_ms"]) <= 86400000 and
            numeric(c["uncertainty_ms"]) and 0 <= c["uncertainty_ms"] <= 86400000, "CLOCK_VALUE")
    require(timestamp(c["valid_from_utc"]) <= timestamp(c["valid_through_utc"]), "CLOCK_SCOPE")

def validate(d, kind):
    exact(d, HEADER, "HEADER_SCHEMA")
    require(d["schema"] == SCHEMA and d["kind"] == kind and d["mode"] in
            ("SYNTHETIC", "AUTHORIZED_SANITIZED_PAPER"), "EVIDENCE_KIND")
    exact(d["safety"], set(SAFETY), "SAFETY_SCHEMA")
    require(all(type(d["safety"][k]) is type(v) and d["safety"][k] == v for k,v in SAFETY.items()), "SAFETY_ASSERTION")
    scope = d["scope"]
    exact(scope, {"run_id","session","start_utc","end_utc"}, "SCOPE_SCHEMA")
    try: require(str(uuid.UUID(scope["run_id"])) == scope["run_id"], "RUN_ID")
    except (TypeError, AttributeError, ValueError): raise ValueError("RUN_ID") from None
    try: date = datetime.strptime(scope["session"], "%Y-%m-%d").date()
    except (TypeError, ValueError): raise ValueError("SESSION") from None
    require(date.isoformat() == scope["session"], "SESSION")
    start, end = timestamp(scope["start_utc"]),timestamp(scope["end_utc"])
    require(start < end and (end-start).total_seconds() <= 86400, "WINDOW")
    validate_clock(d["clock"])
    require(type(d["streams"]) is list and len(d["streams"]) == 2, "ROOT_COVERAGE")
    seen = set()
    for stream in d["streams"]:
        fields = {"root","watermark","sealed","events"} if kind == "SOURCE" else {"root","cursor","receipt_log_complete","events"}
        exact(stream, fields, "STREAM_SCHEMA")
        root = stream["root"]
        require(root in ROOTS and root not in seen, "ROOT")
        seen.add(root)
        count = stream["watermark"] if kind=="SOURCE" else stream["cursor"]
        complete = stream["sealed"] if kind=="SOURCE" else stream["receipt_log_complete"]
        require(integer(count,0,MAX_SEQ) and type(complete) is bool and type(stream["events"]) is list and
                len(stream["events"]) <= MAX_SEQ, "STREAM_BOUND")
        for e in stream["events"]:
            extras = {"committed_utc","published_utc"} if kind=="SOURCE" else {"received_utc","accepted","display_count"}
            exact(e, COMMON | extras, "EVENT_SCHEMA")
            require(integer(e["sequence"],1,MAX_SEQ) and e["event_type"] in TYPES and
                    all(digest(e[k]) for k in ("event_id","original_signal_id","payload_sha256","content_sha256")), "EVENT_IDENTITY")
            if kind=="SOURCE":
                require(start <= timestamp(e["committed_utc"]) <= end, "COMMIT_OUTSIDE_SCOPE")
                if e["published_utc"] is not None:
                    require(timestamp(e["published_utc"]) >= timestamp(e["committed_utc"]), "PUBLISH_PRECEDES_COMMIT")
            else:
                if e["received_utc"] is not None: timestamp(e["received_utc"])
                require(type(e["accepted"]) is bool and integer(e["display_count"],0,MAX_SEQ), "RECEIPT_STATE")
    require(seen == set(ROOTS), "ROOT_COVERAGE")

def latency(source_utc, receiver_utc, sc, rc):
    if any(x is None for x in (source_utc,receiver_utc,sc,rc)): return None,"MISSING_CLOCK_OR_TIMESTAMP"
    s,r=timestamp(source_utc),timestamp(receiver_utc)
    def clock_for(t,c):
        items=c if type(c) is list else [c]
        return next((v for v in items if timestamp(v["valid_from_utc"])<=t<=timestamp(v["valid_through_utc"])),None)
    sc,rc=clock_for(s,sc),clock_for(r,rc)
    if sc is None or rc is None:return None,"CLOCK_OUTSIDE_CALIBRATION"
    uncertainty=sc["uncertainty_ms"]+rc["uncertainty_ms"]
    if uncertainty > 50: return None,"CLOCK_UNCERTAINTY_GT_50MS"
    raw=(r-s).total_seconds()*1000
    corrected=raw-rc["offset_ms"]+sc["offset_ms"]
    if corrected < 0: return None,"NEGATIVE_CORRECTED_LATENCY"
    return {"raw_ms":round(raw,3),"corrected_ms":round(corrected,3),
            "uncertainty_ms":round(uncertainty,3),
            "conservative_upper_ms":round(corrected+uncertainty,3)},None

def metrics(samples, unavailable):
    vals=sorted(x["corrected_ms"] for x in samples)
    ups=sorted(x["conservative_upper_ms"] for x in samples)
    p95=lambda x:x[math.ceil(.95*len(x))-1]
    return {"n":len(vals),"unavailable":dict(unavailable),"p50_ms":statistics.median(vals) if vals else None,
            "p95_ms":p95(vals) if vals else None,"max_ms":max(vals) if vals else None,
            "p95_upper_ms":p95(ups) if ups else None,"max_upper_ms":max(ups) if ups else None,
            "samples":samples}

def compare(src,win):
    validate(src,"SOURCE"); validate(win,"WINDOWS")
    require(src["scope"] == win["scope"] and src["mode"] == win["mode"], "MISMATCHED_SCOPE_OR_MODE")
    source={s["root"]:s for s in src["streams"]}; windows={s["root"]:s for s in win["streams"]}
    report={}; global_ids=set(); global_win_ids={}
    for root in ROOTS:
        ss,ws=source[root],windows[root]
        sr,wr=ss["events"],ws["events"]
        by_s=defaultdict(list); by_w=defaultdict(list)
        for e in sr: by_s[e["sequence"]].append(e)
        for e in wr: by_w[e["sequence"]].append(e)
        expected=set(range(1,ss["watermark"]+1)); missing_src=sorted(expected-set(by_s))
        missing_win=sorted(expected-set(by_w)); extras=sorted(set(by_w)-expected)
        source_extras=sorted(set(by_s)-expected)
        source_dup=sorted(k for k,v in by_s.items() if len(v)!=1)
        receiver_dup=sorted(k for k,v in by_w.items() if len(v)>1)
        order=[e["sequence"] for e in wr if e["accepted"]]
        source_order=[e["sequence"] for e in sr]
        bad_order=order!=sorted(order) or source_order!=sorted(source_order)
        conflicts=[]; identity=[]; repeated_ids=[]; duplicate_accepted=[]; bad_display=[]; replays=[]
        commits=[]; publishes=[]; cu=Counter(); pu=Counter(); eligible=0
        for e in sr:
            if e["event_id"] in global_ids: repeated_ids.append(e["sequence"])
            global_ids.add(e["event_id"])
        for e in wr:
            key=(root,e["sequence"])
            if e["event_id"] in global_win_ids and global_win_ids[e["event_id"]]!=key:
                repeated_ids.append(e["sequence"])
            global_win_ids[e["event_id"]]=key
        for seq in sorted(expected & set(by_s)):
            if len(by_s[seq])!=1: continue
            e=by_s[seq][0]; is_alert=e["event_type"]!="REJECTED"; eligible+=is_alert
            receipts=by_w.get(seq,[])
            if not receipts: continue
            mismatched=[r for r in receipts if any(r[k]!=e[k] for k in COMMON)]
            if mismatched: conflicts.append(seq); continue
            accepts=[r for r in receipts if r["accepted"]]
            if len(accepts)!=1: duplicate_accepted.append(seq);continue
            if any(r["display_count"] for r in receipts if not r["accepted"]) or sum(r["display_count"] for r in receipts)!=int(is_alert):
                bad_display.append(seq);continue
            if len(receipts)>1: replays.append(seq)
            identity.append(seq)
            if not is_alert: continue
            r=accepts[0]
            for start,ls,un in ((e["committed_utc"],commits,cu),(e["published_utc"],publishes,pu)):
                v,err=latency(start,r["received_utc"],src["clock"],win["clock"])
                if err:un[err]+=1
                else: ls.append({"sequence":seq,**v})
        errors=bool(missing_src or missing_win or extras or source_extras or source_dup or bad_order or conflicts or
                    repeated_ids or duplicate_accepted or bad_display or ws["cursor"]!=ss["watermark"])
        complete=ss["sealed"] and ws["receipt_log_complete"]
        identity_status="MISMATCH" if errors else "INCOMPLETE" if not complete else "NOT_EXERCISED" if not eligible else "MATCHED"
        cm,pm=metrics(commits,cu),metrics(publishes,pu)
        timing="NOT_MEASURED" if not commits else "INCOMPLETE" if len(commits)!=eligible else "MEASURED"
        objective=("NOT_EVALUABLE" if timing!="MEASURED" else "WITHIN_PROPOSED_BOUNDS" if cm["p95_upper_ms"]<=500 and cm["max_upper_ms"]<=2000 else "OUTSIDE_PROPOSED_BOUNDS")
        report[root]={"source_watermark":ss["watermark"],"windows_cursor":ws["cursor"],"source_sealed":ss["sealed"],
                      "receipt_log_complete":ws["receipt_log_complete"],"eligible_alerts":eligible,"matched_sequences":identity,
                      "source_missing":missing_src,"windows_missing":missing_win,"unexpected_windows":extras,
                      "unexpected_source":source_extras,"duplicate_source_sequences":source_dup,"duplicate_receipt_sequences":receiver_dup,
                      "deduplicated_replay_sequences":replays,"acceptance_count_not_one":duplicate_accepted,"display_count_mismatch":bad_display,
                      "identity_conflicts":conflicts,"repeated_event_ids":sorted(set(repeated_ids)),"out_of_order":bad_order,
                      "identity":identity_status,"timing":timing,"latency_objective":objective,"commit_to_receipt":cm,"publish_to_receipt":pm}
    # A cross-root repeated ID also invalidates the global result even if first root looked fine.
    good=all(v["identity"]=="MATCHED" and v["timing"]=="MEASURED" and
             v["latency_objective"]=="WITHIN_PROPOSED_BOUNDS" for v in report.values())
    return {"schema":"QD_R5_ALERT_COMPARISON_RESULT_V1","evidence_mode":src["mode"],"scope":src["scope"],
            "status":("SYNTHETIC_COMPARISON_PASS" if src["mode"]=="SYNTHETIC" else "SANITIZED_COMPARISON_PASS") if good else "NOT_ACCEPTED",
            "roots":report,"broker_execution_parity":"NOT_ESTABLISHED",
            "limitations":["No signature validation here: upstream provenance, source/event signature and observed text digest must be verified before export.",
                           "Gate assertions are recorded evidence, not a remote gate probe. No broker calls.",
                           "Replayed receipts remain visible; timing uses the accepted receipt, not a later replay.",
                           "Not a full lifecycle or native candidate parity acceptance. No phone push measurement."]},0 if good else 2

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",required=True);p.add_argument("--windows",required=True)
    args=p.parse_args(argv)
    try:
        s,sh=read_input(args.source);w,wh=read_input(args.windows)
        result,code=compare(s,w);result["input_sha256"]={"source":sh,"windows":wh}
    except (ValueError,TypeError,KeyError,OverflowError,OSError,UnicodeError):
        # Do not print raw input or paths (could contain private data).
        exc=sys.exc_info()[1]; reason=str(exc) if isinstance(exc,ValueError) and re.fullmatch("[A-Z0-9_]+",str(exc)) else "INVALID_INPUT"
        result={"schema":"QD_R5_ALERT_COMPARISON_RESULT_V1","status":"INVALID_OR_UNSAFE_INPUT","reason":reason};code=3
    print(json.dumps(result,indent=2,allow_nan=False));return code
if __name__=="__main__": sys.exit(main())
