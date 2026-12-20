"""Strict contract, local quote, and closed-bar validation; no remote signal input."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from futures_lab import engine

UTC = timezone.utc

class GateError(RuntimeError):
    pass

def require(condition, message):
    if not condition:
        raise GateError(message)

def utcnow():
    return datetime.now(UTC)

@dataclass(frozen=True)
class Contract:
    root: str
    id: str
    name: str
    symbol: str
    tick: float
    tick_value: float

def resolve(root, rows):
    require(root in engine.SPEC and isinstance(rows, list), "unsupported contract request")
    candidates = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        name = r.get("name")
        if not isinstance(name, str) or not re.fullmatch(root+r"[HMUZ]\d{1,2}", name):
            continue
        if r.get("activeContract") is not True:
            continue
        cid, sym = r.get("id"), r.get("symbolId")
        require(isinstance(cid, str) and re.fullmatch(r"CON\.[A-Za-z0-9.]+", cid), "contract ID unavailable")
        require(isinstance(sym, str) and sym and cid.startswith("CON."+sym+"."), "contract/symbol mismatch")
        require(engine.num(r["tickSize"]) == engine.TICK and
                engine.num(r["tickValue"]) == engine.SPEC[root]*engine.TICK, "tick specification mismatch")
        candidates.append(Contract(root, cid, name, sym, engine.TICK, r["tickValue"]))
    require(len(candidates) == 1, "no unique active micro contract")
    c = candidates[0]
    # Cross-check contract month/year from the API ID against the display code.
    require(engine.same_contract(root, c.name, root+c.id.rsplit(".",1)[-1]), "contract delivery mismatch")
    return c

@dataclass(frozen=True)
class Quote:
    contract: Contract
    bid: float
    ask: float
    at: datetime
    received: datetime

def verified_quote(c, cid, x, received):
    require(cid == c.id and isinstance(x,dict), "quote identity mismatch")
    if x.get("symbol") is not None:
        require(x["symbol"] == c.symbol, "quote symbol mismatch")
    at = engine.time_of(x["timestamp"])
    last_updated=engine.time_of(x["lastUpdated"]) if x.get("lastUpdated") else at
    require(timedelta(0)<=received-at<=timedelta(seconds=5) and
            timedelta(0)<=received-last_updated<=timedelta(seconds=5), "stale/future quote")
    bid,ask = engine.num(x["bestBid"]),engine.num(x["bestAsk"])
    require(0<bid<=ask and ask-bid<=4*c.tick and engine.aligned(bid) and engine.aligned(ask), "quote spread/tick gate")
    return Quote(c,bid,ask,min(at,last_updated),received)

def normalize_history(rows, opened, closed, now, timestamp_semantics):
    """Timestamp semantics must first be verified locally; never guess start vs end."""
    require(timestamp_semantics in {"start","end"}, "bar timestamp semantics unverified")
    require(isinstance(rows,list), "invalid bar response")
    points=[]
    for r in rows:
        t=engine.time_of(r["t"])
        if timestamp_semantics=="start": t += timedelta(minutes=1)
        points.append(dict(time=t.isoformat(),open=r["o"],high=r["h"],low=r["l"],close=r["c"],volume=r["v"]))
    bars = engine.normalize_bars(points,opened,closed,now)
    require(bool(bars) and engine.contiguous(bars), "missing or gapped completed bars")
    require(timedelta(0)<=now-engine.time_of(bars[-1]["time"])<=timedelta(seconds=85), "stale bars")
    return bars
