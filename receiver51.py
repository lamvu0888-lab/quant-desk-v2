"""Recovery verifier for synthetic signed fixtures only."""
import secrets,json,time,os,sys,platform
from datetime import timedelta
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from lab import capture_r5 as C, alert_r5 as E
def save(p,x):
    with p.open("xb") as f:
        f.write(E.canonical(x));f.flush();os.fsync(f.fileno())

def test(folder,phase,tickets,get,display,report,legacy=None):
    before=phase=="before"
    saved=folder/"Before.json"
    journal=folder/"receipts.sqlite"
    sessionfile=folder/"session"
    started=time.perf_counter_ns()
    if before:
        E.require(not any(p.exists() for p in [saved,journal,sessionfile]),"FRESH_ONLY")
        session=secrets.token_hex(16)
        save(sessionfile,session)
    else:
        E.require(saved.is_file() and journal.is_file() and sessionfile.is_file(),"MISSING_CHECKPOINT")
        prev=C.json_read(saved.read_bytes())
        session=C.json_read(sessionfile.read_bytes())
        E.require(prev["result"]=="CHECKPOINT" and prev["cursor"]=={"MES":1,"MNQ":1},"CHECKPOINT")
    def fetch(op,idx,expect=200):
        nonce=secrets.token_hex(16)
        report["stage"]=op
        start=time.perf_counter_ns()
        code,raw=get(op,tickets[idx] if idx>=0 else legacy,session,nonce)
        mono=time.perf_counter_ns()
        wall=C.utc()
        report["http_status"]=code
        E.require(code==expect,"HTTP")
        if code!=200:return code
        body=C.json_read(raw)
        E.require((body["op"],body["nonce"],body["session"],body["mode"])==(op,nonce,session,"SYNTHETIC"),"RESPONSE")
        if op not in ("begin","resume"):
            E.require(body["identity"]==report["manifest"] and body["boot"]==report["boot"],"RUN_CHANGED")
        return body,(wall,mono),round((mono-start)/1e6,3)
    if legacy:report["legacy_ticket_http"]=fetch("legacy",-1,410)
    if not before:report["old_ticket_http"]=fetch("begin",0,410)
    hello,_,elapsed=fetch("begin" if before else "resume",int(not before))
    manifest=hello["payload"]
    E.require(E.digest(manifest)==hello["identity"],"MANIFEST")
    pub=Ed25519PublicKey.from_public_bytes(bytes.fromhex(manifest["public"]))
    src=C.checked(manifest["source"],pub);sc=src["scope"]
    E.require(src["mode"]=="SYNTHETIC" and sc["session"]=="2037-03-02" and [s["root"] for s in src["streams"]]==list(C.ROOTS),"SOURCE")
    expected={}
    for s in src["streams"]:
        root=s["root"];rows=s["events"]
        seal=C.checked(manifest["seals"][root],pub)
        E.require(s["sealed"] and s["watermark"]==seal["watermark"]==3 and seal["scope"]==sc and seal["root"]==root and seal["source_records_sha256"]==E.digest(rows),"SEAL")
        E.require([r["sequence"] for r in rows]==[1,2,3] and [r["event_type"] for r in rows]==["PENDING","PAPER_FILLED","PAPER_EXIT"],"LIFECYCLE")
        expected[root]=rows
    E.require(len({e["event_id"] for rows in expected.values() for e in rows})==6,"UNIQUE")
    report.update(boot=hello["boot"],manifest=hello["identity"],run_id=sc["run_id"],public_key=manifest["public"],handshake_ms=elapsed,
                  event_ids={r:[x["event_id"] for x in expected[r]] for r in C.ROOTS},samples=[])
    if not before:
        E.require(prev["boot"]!=report["boot"] and all(prev[k]==report[k] for k in ("manifest","run_id","public_key","event_ids")),"RESTART")
        report["previous_boot"]=prev["boot"]
        E.require(E.sha(journal.read_bytes())==prev["journal_sha256"],"JOURNAL_CHANGED")
    # Only seal checks use fixture time. Arrival uses actual Windows monotonic and UTC clocks.
    w=C.Receiver(journal,sc,"SYNTHETIC",pub,wall=lambda:E.timestamp(sc["end_utc"])+timedelta(seconds=1))
    def cursors():return {r:w.cursor(r) for r in C.ROOTS}
    report["initial_cursor"]=cursors()
    E.require(cursors()==({"MES":0,"MNQ":0} if before else prev["cursor"]),"CURSOR")
    shown=[]
    for seq in ([1] if before else [1,2,3]):
        for root in C.ROOTS:
            op=root+str(seq)
            msg,arrival,ms=fetch(op,int(not before))
            page=msg["payload"]
            E.require(E.digest(page)==manifest["hashes"][op],"PAGE")
            p,es=w.read_page(C.checked(page,pub)["signed_page"],pub,root)
            E.require(p["after"]==seq-1 and p["watermark"]==3 and len(es)==1,"SEQUENCE")
            e=es[0]; row=expected[root][seq-1]
            E.require(all(row[k]==v for k,v in C.summary(e).items()) and e["contract"]=="/"+root+"H37" and e["strategy_version"]=="SYNTHETIC" and e["canonical_alert_text"].startswith("SYNTHETIC TEST ONLY"),"IDENTITY")
            duplicate=not before and seq==1
            def show(text,stale):
                E.require(not duplicate,"DUPLICATE_DISPLAY")
                raw=display(text)
                E.require(E.sha(raw)==row["content_sha256"],"TEXT")
                shown.append(e["event_id"])
                return raw
            w.receive(E.canonical(page),root,show,arrival)
            E.require(w.cursor(root)==seq,"POSITION")
            report["samples"].append(dict(symbol=root,sequence=seq,replay=duplicate,event_id=e["event_id"],content_sha256=row["content_sha256"],alert_get_ms=ms))
            if seq==2 and root=="MES":report["resume_start_to_first_new_display_confirmed_ms"]=round((time.perf_counter_ns()-started)/1e6,3)
    E.require(len(shown)==len(set(shown))==(2 if before else 4),"DISPLAY")
    if not before:
        for r in C.ROOTS:w.finalize(r,manifest["seals"][r])
    out,diag=w.export()
    report.update(cursor=cursors(),diagnostics=diag,displayed_this_phase=shown)
    for stream in out["streams"]:
        root=stream["root"];d=diag[root]
        actual=[(e["sequence"],e["accepted"],e["display_count"]) for e in stream["events"]]
        E.require(actual==([(1,True,1)] if before else [(1,True,1),(1,False,0),(2,True,1),(3,True,1)]),"DUPLICATE")
        E.require(not d["arrival_faults_or_incomplete"] and not d["unconfirmed_receipts"] and d["deduplicated_replays"]==int(not before) and (before or stream["receipt_log_complete"]),"INCOMPLETE")
        for e in stream["events"]:
            E.require(all(e[k]==expected[root][e["sequence"]-1][k] for k in ("event_id","payload_sha256","content_sha256")),"IDENTITY")
    report["journal_sha256"]=E.sha(journal.read_bytes())
    if before:
        save(folder/"Position.json",report)
        fetch("checkpoint",0)
        report["spent_ticket_http"]=fetch("begin",0,410)
        report.update(result="CHECKPOINT",stage="await_restart")
        save(saved,report)
    else:
        fetch("close",1)
        report["spent_recovery_http"]=fetch("resume",1,410)
        report.update(result="PASS",stage="closed",unique_displays=6,replays_suppressed=2,duplicate_displays=0,missing=0)
        save(folder/"After.json",report)
