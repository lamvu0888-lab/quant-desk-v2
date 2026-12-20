"""Matched offline exit benchmarks, no external market data/orders.
Uses actual monotonic clocks, disposable SQLite and verified mock book objects.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event, Thread
import json,time
from types import SimpleNamespace
from futures_lab.fast_execution import FastPaperExecution
from futures_lab.worker import execute_exits,quote,save,execute_pending
from tests.test_futures_fast_execution import setup, read, raw, AT, DAY, OPEN, CLOSE, A
OFFSETS=(50,120,250,400,650,900,1200,1700)
def trial(i,mode,path):
    root="MES" if i%2==0 else "MNQ"; crossing=OFFSETS[i]/1000
    j,c,s=setup(path,root); entry_at=AT+timedelta(seconds=1)
    execute_pending(root,s,quote(root,raw(root,entry_at),entry_at,s["contract"]),entry_at,OPEN,CLOSE)
    save(j,root,DAY,entry_at,s)
    c.fast_exits=True;c.observe(root,DAY,s)
    stop=Event();thread=None;calls=[]
    start=time.monotonic()
    def clock():return entry_at+timedelta(seconds=time.monotonic()-start)
    def fetch(*args):
        calls.append(time.monotonic()-start)
        time.sleep(.080)
        reached=time.monotonic()-start>=crossing
        return raw(root,clock(),ask=6004.25 if reached else 6000)
    try:
        if mode=="before":
            time.sleep(15); obj=fetch();now=clock()
            execute_exits(root,s,quote(root,obj,now,s["contract"]),now,OPEN,CLOSE)
            save(j,root,DAY,now,s)
        else:
            svc=FastPaperExecution(j,None,SimpleNamespace(client=SimpleNamespace(_get=fetch)),clock,lambda:None,stop)
            svc.coord=c;thread=Thread(target=svc.execution_loop);thread.start()
        while time.monotonic()<start+24:
            x=read(j,root)["trades"][A]
            if x:
                from futures_lab.engine import time_of
                ms=round((time_of(x[0]["exit_decided_at"])-entry_at).total_seconds()*1000)
                return dict(symbol=root,mode=mode,trial=i+1,crossing_ms=OFFSETS[i],decision_after_cross_ms=ms-OFFSETS[i],
                            persisted_after_cross_ms=round((time.monotonic()-start)*1000)-OFFSETS[i],
                            pnl=x[0]["pnl"],calls=len(calls))
            time.sleep(.02)
        raise RuntimeError("no fixture exit")
    finally:
        stop.set()
        if thread:thread.join()
def main():
    with TemporaryDirectory() as d,ThreadPoolExecutor(max_workers=16) as pool:
        rows=[f.result() for f in [pool.submit(trial,i,m,Path(d)/f"{m}-{i}") for m in ("before","after") for i in range(8)]]
    report={}
    for mode in ("before","after"):
        group=[x for x in rows if x["mode"]==mode]
        report[mode]={"samples":len(group),"median_ms":median(x["decision_after_cross_ms"] for x in group),
                      "max_ms":max(x["decision_after_cross_ms"] for x in group),
                      "median_persisted_ms":median(x["persisted_after_cross_ms"] for x in group)}
    assert all(rows[i]["pnl"]==rows[i+8]["pnl"] for i in range(8))
    print(json.dumps({"benchmark":"offline synthetic quote crossing to paper decisions; not live feed latency",
                      "rtt_ms":80,"summary":report,"trials":rows},indent=2))
if __name__=="__main__":main()
