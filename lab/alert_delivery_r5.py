from . import alert_r5 as E

def verify_page(signed,key,root,run,day):
    E.require(type(signed) is dict and set(signed)=={"page","signature"},"PAGE_SCHEMA")
    p=signed["page"]
    E.require(len(E.canonical(p))<=E.MAX_BYTES,"PAGE_BYTES")
    try:key.verify(bytes.fromhex(signed["signature"]),E.canonical(p))
    except Exception:raise ValueError("PAGE_SIGNATURE") from None
    E.require(set(p)=={"schema","root","run_id","session","after","watermark","checkpoint_utc","events"} and
              (p["schema"],p["root"],p["run_id"],p["session"])==("QD_R5_PAGE_V1",root,run,day),"PAGE_SCOPE")
    E.require(type(p["after"]) is int and type(p["watermark"]) is int and 0<=p["after"]<=p["watermark"] and len(p["events"])<=E.MAX_EVENTS,"WATERMARK")
    es=[E.verify(x,key) for x in p["events"]]
    E.require(all((x["root"],x["run_id"],x["session"],x["sequence"])==(root,run,day,p["after"]+i) for i,x in enumerate(es,1)) and p["after"]+len(es)<=p["watermark"],"PAGE_SEQUENCE")
    return p,es

