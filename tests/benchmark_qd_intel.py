"""Run with PYTHONPATH=. OPENBLAS_NUM_THREADS=1 python tests/benchmark_qd_intel.py."""
from time import perf_counter
import json
import numpy as np
from test_qd_intel import fixture, iso
from qd_intel import SYMBOLS
from qd_intel.forward import Stream
from qd_intel.report import report
from qd_intel.view import parse


def bench():
    data = [fixture(symbol=s) for s in SYMBOLS]
    start = perf_counter()
    doc = report(data)
    raw = json.dumps(doc,allow_nan=False).encode()
    print("5 symbols offline, seconds",round(perf_counter()-start,3),"bytes",len(raw))
    stream = Stream({})
    times = []
    for b in data[0]["bars"][:120]:
        msg = dict(symbol="SPX",completed=True,source="synthetic",received=iso(b["t"]+1),
                   bar=dict(b,end=iso(b["t"])))
        start = perf_counter()
        stream.step(msg,b["t"]+1)
        times.append((perf_counter()-start)*1e3)
    print("warm descriptive step ms p50/p95",np.percentile(times[31:],[50,95]))
    times = []
    for _ in range(500):
        start = perf_counter()
        parse(raw)
        times.append((perf_counter()-start)*1e3)
    print("snapshot validation ms p50/p95",np.percentile(times,[50,95]))


if __name__=="__main__":
    bench()
