"""Research-only sampled signed last trades from existing Schwab quote requests.

This reuses the incumbent sampled-flow classifier, not an exchange aggressor feed.
No added requests. It cannot reconstruct unobserved trades or volume-at-price.
"""
from datetime import timedelta
from threading import Lock
from .engine import SPEC,time_of,aligned,same_contract
from .sessions import window
from .worker import independent_book

class Sampler:
    def __init__(self):
        from schwab_futures import SampledFutures
        self.data=SampledFutures()
        self.lock=Lock(); self.day=None; self.received=None

    def ingest(self,raw,received):
        from schwab_futures import MAX_GAP
        current=window(received)
        if not current or not current[1]<=received<current[2]: return
        with self.lock:
            if self.received and received<=self.received:return
            self.received=received
            if self.day!=current[0]:
                self.day=current[0]
                for root in SPEC:self.data._reset(root)
            for root in SPEC:
                try:
                    book=independent_book(root,raw,received)
                    if not book:raise ValueError("unverified book")
                    obj=raw.get("/"+root) or raw[book["contract"]]; q=obj["quote"]
                    t=time_of(q["tradeTime"]); last=float(q["lastPrice"]); size=float(q["lastSize"]); total=float(q["totalVolume"])
                    if (not current[1]<=t<current[2] or not timedelta(0)<=received-t<=MAX_GAP
                        or not aligned(last) or last<=0 or not size.is_integer() or not total.is_integer()
                        or not 0<size<=total):raise ValueError("unverified trade")
                    self.data.append_trade(root,dict(contract=book["contract"],last=last,size=size,total=total,at=t,
                           received=received,bid=book["bid"],ask=book["ask"],
                           bid_at=time_of(q.get("bidTime") or q["quoteTime"]),
                           ask_at=time_of(q.get("askTime") or q["quoteTime"])))
                except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
                    self.data._reset(root)

    def features(self,root,contract,target,now):
        from schwab_futures import leg_features,MAX_GAP
        with self.lock:
            previous=self.data.previous.get(root)
            if (not previous or not same_contract(root,contract,previous["contract"])
                    or not timedelta(0)<=now-previous["received"]<=MAX_GAP
                    or not timedelta(0)<=now-time_of(target)<=timedelta(seconds=85)):return None
            obj={"contract":previous["contract"],"last_trade":previous["at"].isoformat(),
                 "points":self.data.completed(root,now)}
            r=leg_features(obj,time_of(target))
            return r if r else None
