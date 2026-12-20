"""Offline wall-clock benchmark, simulated identical quote feed, no external APIs.

Each trial starts with an identical durable pending signal. Before: original
15s retry with advance(). After: actual new execution_loop() (250ms timer,
1s quote-fetch cap). Both use real monotonic time and SQLite. Parallel independent
trial journals allow an entire baseline cycle without multiplying wall time.
Run from repository root: python -m scripts.benchmark_futures_pending
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
from types import SimpleNamespace

from futures_lab.fast_execution import FastPaperExecution
from futures_lab.worker import advance, quote, save
from tests.test_futures_fast_execution import setup, read, raw, AT, DAY, OPEN, CLOSE, A

OFFSETS_MS=(50,120,250,400,650,900,1200,1700)
RTT=.080

def trial(i,mode,path):
    root="MES" if i%2==0 else "MNQ"
    offset=OFFSETS_MS[i]/1000
    j,c,s=setup(path,root)
    stop=Event()
    calls=[]
    thread=None
    start=time.monotonic()
    def clock():return AT+timedelta(seconds=time.monotonic()-start)
    def fetch(*args):
        calls.append(time.monotonic()-start)
        time.sleep(RTT)
        # Until quote availability, market timestamp remains at signal time,
        # so it cannot execute. Once available, present a fresh exact book.
        return raw(root,clock() if time.monotonic()-start>=offset else AT)
    api=SimpleNamespace(client=SimpleNamespace(_get=fetch))
    try:
        if mode=="before":
            time.sleep(15)
            obj=fetch()
            now=clock()
            book=quote(root,obj,now,s["contract"])
            advance(root,s,[],book,now,OPEN,CLOSE)
            save(j,root,DAY,now,s)
        else:
            svc=FastPaperExecution(j,None,api,clock,lambda:None,stop)
            svc.coord=c
            thread=Thread(target=svc.execution_loop);thread.start()
        deadline=start+24
        while time.monotonic()<deadline:
            p=read(j,root)["positions"].get(A)
            if p:
                return dict(trial=i+1,mode=mode,symbol=root,quote_available_ms=OFFSETS_MS[i],
                            decision_ms=p["signal_to_decision_ms"],
                            durable_observed_ms=round((time.monotonic()-start)*1000),
                            simulated_requests=len(calls))
            time.sleep(.02)
        raise RuntimeError("fixture did not fill")
    finally:
        stop.set()
        if thread:thread.join()

def main():
    with TemporaryDirectory() as path, ThreadPoolExecutor(max_workers=16) as pool:
        jobs=[pool.submit(trial,i,mode,Path(path)/f"{mode}-{i}") for mode in ("before","after") for i in range(8)]
        rows=[job.result() for job in jobs]
    out={}
    for mode in ("before","after"):
        xs=[r["decision_ms"] for r in rows if r["mode"]==mode]
        ds=[r["durable_observed_ms"] for r in rows if r["mode"]==mode]
        out[mode]=dict(samples=len(xs),median_ms=median(xs),max_ms=max(xs),median_durable_observed_ms=median(ds))
    print(json.dumps(dict(benchmark="offline synthetic quotes; actual wall clock; not live Schwab latency",rtt_ms=80,
                          summary=out,trials=rows),indent=2))

if __name__=="__main__":main()
