"""Independent local evaluation using the repository's exact futures rule module."""
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from time import perf_counter_ns
from futures_lab import engine
from .market import Contract, Quote, require

@dataclass(frozen=True)
class Decision:
    id: str
    contract: Contract
    strategy: str
    version: str
    bar_at: str
    created: object
    side: int
    entry: float
    stop: float
    target: float
    score: int
    evaluation_ms: float

class LocalEngine:
    def __init__(self):
        self.last_bar={}
        self.seen=set()
    def evaluate(self, contract, bars, now, opened, closed, cash_open=None):
        start=perf_counter_ns()
        require(opened<=now<closed-timedelta(minutes=6), "outside local entry session")
        require(bars and engine.contiguous(bars), "missing/gapped local bars")
        end=engine.time_of(bars[-1]["time"])
        require(timedelta(0)<=now-end<=timedelta(seconds=85), "stale local bars")
        previous=self.last_bar.get(contract.root)
        if previous:
            require(previous[0]==contract.id, "rollover: clear state and reconcile")
            require(end>=previous[1], "bar chronology reversed")
            if end==previous[1]: return []
        self.last_bar[contract.root]=(contract.id,end)
        signals,_,_=engine.research_signals(bars,opened,cash_open)
        elapsed=(perf_counter_ns()-start)/1e6
        out=[]
        for name,sig in signals.items():
            identity=sha256("|".join((contract.id,engine.VERSION,name,sig["time"])).encode()).hexdigest()
            if identity in self.seen: continue
            self.seen.add(identity)
            out.append(Decision(identity,contract,name,engine.VERSION,sig["time"],now,sig["side"],sig["entry"],
                                sig["stop"],sig["target"],sig["score"],elapsed))
        return sorted(out,key=lambda d:(-d.score,d.strategy))

def prepare(d, quote, now, qty=1, max_risk=150.):
    """Only a local decision with a quote observed after that decision may be prepared."""
    start=perf_counter_ns()
    require(type(d) is Decision and type(quote) is Quote and d.contract==quote.contract, "not a local decision or contract mismatch")
    require(type(qty) is int and qty in (1,2), "quantity outside Practice fixture scope")
    require(timedelta(0)<=now-d.created<=timedelta(seconds=65), "expired decision")
    require(d.created<quote.at<=now and now-quote.at<=timedelta(seconds=5), "fresh post-decision quote required")
    require(d.side in (-1,1),"invalid direction")
    price=quote.ask if d.side==1 else quote.bid
    sig=dict(side=d.side,entry=d.entry,stop=d.stop,target=d.target,score=d.score,time=d.bar_at)
    accepted=engine.entry(d.contract.root,sig,price)
    require(accepted is not None and accepted["risk"]*qty<=max_risk, "risk/price gate")
    return dict(execution_id=d.id,contract=d.contract.id,root=d.contract.root,strategy=d.strategy,
                version=d.version,side=d.side,qty=qty,reference=price,stop=d.stop,target=d.target,
                planned_risk=accepted["risk"]*qty,prepare_ms=(perf_counter_ns()-start)/1e6)
