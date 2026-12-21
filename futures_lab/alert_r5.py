"""Canonical online paper lifecycle facts. No market or order transport."""
import hashlib, json, re, uuid
from datetime import datetime, timedelta, timezone, date
from decimal import Decimal
from . import engine, asof_r4 as A

SCHEMA = "QD_FUTURES_R5_ALERT_V1"
BOOK = "INCUMBENT_PRIMARY_FUTURES"
TYPES = ("PENDING", "PAPER_FILLED", "CANCELLED", "PAPER_EXIT", "REJECTED")
MAX_EVENTS = 200
MAX_BYTES = 45 * 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}")
REASONS = {"session closed", "expired signal", "risk/price gate", "feed blocked",
           "existing position", "pending signal", "daily loss", "verified paper quote",
           "stop", "target", "time"}
def canonical(v):
    return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")
def sha(b): return hashlib.sha256(b).hexdigest()
def digest(v): return sha(canonical(v))
def require(ok, code):
    if not ok: raise ValueError(code)
def timestamp(v):
    t = datetime.fromisoformat(v) if isinstance(v,str) else v
    require(isinstance(t,datetime) and t.tzinfo is not None and t.utcoffset() is not None,"TIME")
    return t.astimezone(timezone.utc)
def iso(v): return timestamp(v).isoformat()
def uuid_ok(v):
    try: return str(uuid.UUID(v))==v
    except (ValueError,TypeError,AttributeError): return False
def decimal(v):
    if v is None: return None
    require(type(v) in (int,float,str),"NUMBER")
    x=Decimal(str(v)); require(x.is_finite() and abs(x)<Decimal("1000000000"),"NUMBER")
    return format(x.normalize(),"f") if x else "0"
def clean_reason(v):
    fixed=REASONS|{"5m direction and 1m EMA pullback/shift","Fast EMAs with local continuation","Session bar-weighted VWAP cross","Range edge reversal toward estimated VWAP","Outside close and held retest","15-minute opening range break","Sweep followed by reversal confirmation","Failed local extreme then shift","Bounded range edge reversal","Ten-minute structural break"}
    return v if v in fixed else "OTHER"

def projection(s):
    """Only actual primary ledger, never nested hosted/parity research state."""
    if s is None: return None
    require(s["mode"]=="PAPER_ONLY" and s["real_trading"] is False,"PAPER_ONLY")
    return {k:s.get(k,[]) if k=="decisions" else s[k] for k in
            ("session","version","mode","real_trading","contract","decisions","trades","pending","positions")}
def ledger_hash(s): return digest(projection(s))

def prefix(old,new):
    require(isinstance(old,list) and isinstance(new,list) and new[:len(old)]==old,"LEDGER_PREFIX_CHANGED")
    return new[len(old):]
def facts(root,before,after):
    """Evaluate only the NEW suffix from pre-commit and proposed states; never old scans.
    It is archived only after the original save succeeds. Exit occurs before new decisions.
    """
    a=projection(after); b=projection(before)
    if b:
        require((a["session"],a["version"])==(b["session"],b["version"]),"SESSION_CHANGED")
        require(not b["contract"] or b["contract"]==a["contract"],"CONTRACT_CHANGED")
    old_dec=b["decisions"] if b else []
    pending={k:v["signal_id"] for k,v in (b["pending"] if b else {}).items()}
    out=[]
    for name,rows in a["trades"].items():
        old=b["trades"].get(name,[]) if b else []
        for idx,p in enumerate(prefix(old,rows),len(old)):
            require(name in (b["positions"] if b else {}) and p["signal_id"]==b["positions"][name]["signal_id"],"EXIT_WITHOUT_POSITION")
            out.append(("PAPER_EXIT",name,"trade:"+name+":"+str(idx),p,p["exit_reason"],p["exit_decided_at"],p))
    for idx,d in enumerate(prefix(old_dec,a["decisions"]),len(old_dec)):
        name=d["name"]; ident=d["signal_id"]; state=d["state"]
        if state=="pending": typ="PENDING"; pending[name]=ident; actual={}
        elif state=="filled":
            require(pending.pop(name,None)==ident,"FILL_WITHOUT_PENDING")
            typ="PAPER_FILLED"; actual=a["positions"].get(name)
            require(actual and actual["signal_id"]==ident,"FILL_FACT_MISSING")
        elif state=="rejected":
            if pending.get(name)==ident: typ="CANCELLED"; pending.pop(name)
            else: typ="REJECTED"
            actual={}
        else: raise ValueError("UNKNOWN_TRANSITION")
        out.append((typ,name,"decision:"+str(idx),d,d["reason"],d["at"],actual))
    require(pending=={k:v["signal_id"] for k,v in a["pending"].items()},"PENDING_COVERAGE_GAP")
    old_pos={k:v["signal_id"] for k,v in (b["positions"] if b else {}).items()}
    for typ,name,_,d,_,_,_ in out:
        if typ=="PAPER_EXIT": old_pos.pop(name)
        if typ=="PAPER_FILLED": old_pos[name]=d["signal_id"]
    require(old_pos=={k:v["signal_id"] for k,v in a["positions"].items()},"POSITION_COVERAGE_GAP")
    if b:
        for kind in ("pending","positions"):
            for name,v in b[kind].items():
                cur=a[kind].get(name)
                if cur and cur["signal_id"]==v["signal_id"]:
                    require(cur==v,"RETAINED_STATE_CHANGED")
    return out

def event(root,state,fact,run_id,sequence,committed,source_commit,worker_sha,archive_ref=None):
    typ,name,occ,d,reason,at,actual=fact
    raw=actual.get("contract") or d.get("contract") or state["contract"]
    contract=A.canonical_contract(root,raw)
    require(contract is not None,"CONTRACT_AMBIGUOUS")
    sig=d["signal_id"]; require(isinstance(sig,str) and HEX.fullmatch(sig),"SIGNAL_ID")
    require(name in engine.STRATEGIES and d["side"] in (-1,1),"STRATEGY_OR_SIDE")
    e=dict(schema=SCHEMA,source_book=BOOK,mode="PAPER_ONLY",real_trading=False,run_id=run_id,
           stream=root+":"+state["session"]+":"+run_id,sequence=sequence,root=root,session=state["session"],
           event_id=digest([BOOK,root,state["session"],state["version"],sig,occ]),original_signal_id=sig,
           occurrence_id=occ,event_type=typ,strategy=name,strategy_version=state["version"],
           engine_sha256=A.ENGINE_HASH,worker_sha256=worker_sha,source_commit=source_commit,
           provider=state.get("bar_source") if state.get("bar_source") in ("Webull","Schwab") else None,
           provider_contract=raw,contract=contract,side="LONG" if d["side"]==1 else "SHORT",
           score=decimal(d["score"]),entry=decimal(d["entry"]),stop=decimal(d["stop"]),target=decimal(d["target"]),
           actual_qty=actual.get("qty"),paper_entry_fill=decimal(actual.get("fill")),paper_exit_fill=decimal(actual.get("exit")),
           realized_paper_pnl=decimal(actual.get("pnl")),reason=clean_reason(reason),
           bar_end_utc=iso(d.get("bar") or d["time"]),source_decision_utc=iso(at),
           paper_fill_utc=iso(actual["filled_at"]) if actual.get("filled_at") else None,
           paper_exit_utc=iso(actual["exit_at"]) if actual.get("exit_at") else None,
           committed_utc=iso(committed),valid_until_utc=iso(timestamp(at)+timedelta(seconds=65)) if typ=="PENDING" else None,
           asof_archive_id=archive_ref,alert_eligible=typ!="REJECTED")
    # One canonical rendering; both routes receive these very bytes. UTC avoids Windows tzdata dependency.
    parts=[f"Quant Desk Online | {root} | {typ} (paper)",
           f"{contract} | {name} | {e['side']}",
           f"Entry: {e['entry']} | Stop: {e['stop']} | Target: {e['target']} | Score: {e['score']}",
           f"Source: {e['source_decision_utc']} | Reason: {e['reason']}"]
    if e["actual_qty"] is not None: parts.append(f"Paper quantity: {e['actual_qty']} | Entry fill: {e['paper_entry_fill']}")
    if typ=="PAPER_EXIT": parts.append(f"Paper exit: {e['paper_exit_fill']} | Paper P/L: {e['realized_paper_pnl']}")
    parts.extend([f"Signal ID: {sig}",f"Event ID: {e['event_id']}"])
    e["canonical_alert_text"]="\n".join(parts)
    e["content_sha256"]=sha(e["canonical_alert_text"].encode("utf-8"))
    e["payload_sha256"]=digest(e)
    validate(e)
    return e

KEYS=set(("schema source_book mode real_trading run_id stream sequence root session event_id original_signal_id occurrence_id event_type strategy strategy_version engine_sha256 worker_sha256 source_commit provider provider_contract contract side score entry stop target actual_qty paper_entry_fill paper_exit_fill realized_paper_pnl reason bar_end_utc source_decision_utc paper_fill_utc paper_exit_utc committed_utc valid_until_utc asof_archive_id alert_eligible canonical_alert_text content_sha256 payload_sha256").split())
def validate(e):
    require(type(e) is dict and set(e)==KEYS,"EVENT_SCHEMA")
    require(e["schema"]==SCHEMA and e["source_book"]==BOOK and e["mode"]=="PAPER_ONLY" and e["real_trading"] is False,"SOURCE")
    require(uuid_ok(e["run_id"]) and e["root"] in A.ROOTS and date.fromisoformat(e["session"]).isoformat()==e["session"] and e["stream"]==e["root"]+":"+e["session"]+":"+e["run_id"],"SCOPE")
    require(type(e["sequence"]) is int and 0<e["sequence"]<=100000 and e["event_type"] in TYPES and e["strategy"] in engine.STRATEGIES,"EVENT_TYPE")
    require(A.canonical_contract(e["root"],e["provider_contract"])==e["contract"] and e["contract"] is not None,"CONTRACT")
    require(all(isinstance(e[k],str) and HEX.fullmatch(e[k]) for k in ("event_id","original_signal_id","engine_sha256","worker_sha256","content_sha256","payload_sha256")),"DIGEST")
    require(isinstance(e["source_commit"],str) and re.fullmatch("[0-9a-f]{40}",e["source_commit"]),"COMMIT")
    require(e["event_id"]==digest([BOOK,e["root"],e["session"],e["strategy_version"],e["original_signal_id"],e["occurrence_id"]]),"IDENTITY")
    require(e["side"] in ("LONG","SHORT") and e["provider"] in ("Webull","Schwab",None),"PROVENANCE")
    for k in ("score","entry","stop","target","paper_entry_fill","paper_exit_fill","realized_paper_pnl"):
        require(e[k]==decimal(e[k]),"DECIMAL")
    require(e["actual_qty"] is None or type(e["actual_qty"]) is int and e["actual_qty"]>0,"QUANTITY")
    for k in ("bar_end_utc","source_decision_utc","committed_utc","paper_fill_utc","paper_exit_utc","valid_until_utc"):
        if e[k] is not None: require(e[k]==iso(e[k]),"TIME")
    require(e["bar_end_utc"] and e["source_decision_utc"] and e["committed_utc"],"MISSING_TIME")
    require(e["alert_eligible"] is (e["event_type"]!="REJECTED"),"POLICY")
    if e["event_type"] in ("PAPER_FILLED","PAPER_EXIT"):
        require(e["actual_qty"] and e["paper_entry_fill"] is not None and e["paper_fill_utc"],"FILL")
    if e["event_type"]=="PAPER_EXIT": require(e["paper_exit_fill"] is not None and e["paper_exit_utc"],"EXIT")
    if e["event_type"]=="PENDING": require(e["valid_until_utc"]==iso(timestamp(e["source_decision_utc"])+timedelta(seconds=65)),"VALIDITY")
    text=e["canonical_alert_text"]
    require(type(text) is str and 0<len(text)<=1900 and sha(text.encode("utf-8"))==e["content_sha256"],"TEXT")
    require(digest({k:v for k,v in e.items() if k!="payload_sha256"})==e["payload_sha256"],"PAYLOAD")
    return e

def sign(e,key):
    validate(e)
    return {"event":e,"signature":key.sign(canonical(e)).hex()}
def verify(envelope,key):
    require(type(envelope) is dict and set(envelope)=={"event","signature"},"ENVELOPE")
    e=validate(envelope["event"])
    require(isinstance(envelope["signature"],str) and re.fullmatch("[0-9a-f]{128}",envelope["signature"]),"SIGNATURE")
    try:key.verify(bytes.fromhex(envelope["signature"]),canonical(e))
    except Exception:raise ValueError("SIGNATURE") from None
    return e
