"""Display-only co-movement of saved cash, modeled GEX and futures evidence.

No inference of dealer identity, trades, hedge quantity or execution. Futures
book midpoints are quotes, not trades. Sampled CVD is inferred signed volume.
"""
from bisect import bisect_right
from datetime import datetime, timezone
from math import isfinite
import json
import re

ROOTS = {"SPX": ("ES", "MES"), "SPY": ("ES", "MES"), "QQQ": ("NQ", "MNQ")}
MINUTE = 60_000


def stamp(value):
    try:
        t = datetime.fromisoformat(value)
        return int(t.timestamp() * 1000) if t.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def number(value):
    return value if type(value) in (int, float) and isfinite(value) else None


def exact_contract(root, value):
    return isinstance(value, str) and bool(re.fullmatch(r"/?" + root + r"[HMUZ]\d{2}", value))


def native_legs(symbol, signal, seen):
    """Only saved sampled evidence from the supported source, no cross-root blend."""
    sample = signal.get("futures_cvd") or {}
    at = stamp(signal.get("at"))
    if not (symbol in ROOTS and at is not None and 0 <= seen-at < MINUTE
            and sample.get("shadow") is True
            and sample.get("source") == "Schwab sampled futures quotes"
            and sample.get("quality") == "Estimated · sampled last trades"
            and stamp(sample.get("at")) == at):
        return {}
    result = {}
    for root in ROOTS[symbol]:
        leg = (sample.get("legs") or {}).get(root) or {}
        last = stamp(leg.get("last_trade"))
        cov, change, delta = map(number, (leg.get("coverage"), leg.get("change_pct"), leg.get("velocity")))
        if (exact_contract(root, leg.get("contract")) and stamp(leg.get("time")) == at
                and last is not None and at <= last <= seen and seen-last <= 12_000
                and cov is not None and .02 <= cov <= 1 and change is not None
                and delta is not None and (number(leg.get("samples")) or 0) >= 3):
            result[root] = dict(root=root, contract=leg["contract"], at=at, observed=last,
                                change=change, delta=delta, coverage=cov, source="Schwab sampled trades")
    return result


def book_point(root, origin, q):
    at, obs, seen = map(stamp, (q.get("at"), q.get("observed"), origin))
    bid, ask, bs, az = map(number, (q.get("bid"), q.get("ask"), q.get("bid_size"), q.get("ask_size")))
    if not (q.get("source") == "Schwab" and exact_contract(root, q.get("contract"))
            and None not in (at, obs, seen, bid, ask, bs, az)
            and at <= obs <= seen and seen-obs <= 1000 and obs-at <= 5000
            and 0 < bid <= ask and ask-bid <= 1 and bid*4 % 1 == ask*4 % 1 == 0
            and min(bs, az) >= 1):
        return None
    return dict(root=root, contract=q["contract"], at=at, observed=obs, mid=(bid+ask)/2)


def quote_returns(points):
    """Two consecutive minute-end observations, both within 30s of each boundary.
    Each quote was received before the minute end. Reject rolls and duplicates.
    """
    by, bad = {}, set()
    for p in points:
        end = (p["observed"]//MINUTE+1)*MINUTE
        if not (0 < end-p["at"] <= 30_000):
            continue
        old = by.get(end)
        if old and old["observed"] == p["observed"] and old != p:
            bad.add(end)
        elif old is None or old["observed"] < p["observed"]:
            by[end] = p
    result = {}
    for end,p in sorted(by.items()):
        prev = by.get(end-MINUTE)
        if (prev is None or end in bad or end-MINUTE in bad or p["contract"] != prev["contract"]
                or p["root"] != prev["root"]):
            continue
        result[end] = dict(root=p["root"], contract=p["contract"], at=end, observed=p["observed"],
                           change=100*(p["mid"]/prev["mid"]-1), source="Schwab saved book midpoint")
    return result


def read_book_returns(journal, day, opened, cutoff, root):
    # One indexed, bounded query for the relevant micro contract. Select the last
    # saved observation in each receipt minute, never a post-cutoff quote.
    sql = """SELECT origin,payload FROM (
        SELECT origin,payload,ROW_NUMBER() OVER(PARTITION BY substr(origin,1,16)
            ORDER BY origin DESC,id DESC) AS rn
        FROM qd25_observation WHERE symbol=? AND kind='futures_book_v1' AND scope=?
            AND origin>=? AND origin<?) ranked WHERE rn=1 ORDER BY origin LIMIT 401"""
    with journal.connection() as db:
        if journal.dsn:
            db.execute("SET TRANSACTION READ ONLY")
            db.execute("SET LOCAL statement_timeout = '1500ms'")
            db.execute("SET LOCAL lock_timeout = '150ms'")
        else:
            db.execute("PRAGMA query_only=ON")
        rows=db.execute(journal.sql(sql),(root,day,opened.isoformat(),cutoff.isoformat())).fetchall()
    if len(rows)>400:
        raise ValueError("coverage limit")
    points=[]
    for origin,raw in rows:
        try:
            p=book_point(root,origin,json.loads(raw))
        except (ValueError,TypeError,AttributeError):
            continue
        if p:
            points.append(p)
    return quote_returns(points)


def align(symbol, events, book):
    """Fixed completed-minute comparison. No look-ahead or cross-model mixing."""
    out=[]
    prior={}
    # Duplicate/conflicting model timestamp observations must not produce markers.
    values={}
    for e in events:
        if e[2] is not None and e[3] is not None:
            values.setdefault((e[1],e[23],e[2]),set()).add(e[3])
    for e in sorted(events,key=lambda r:r[0]):
        seen, scope, model_at, gex, receipt = e[:5]
        model, cash_at, legs=e[23:26]
        key=(scope,model)
        old=prior.get(key)
        prior[key]=e
        if not (old and cash_at is not None and old[24] is not None
                and cash_at-old[24]==MINUTE and cash_at<=seen and seen-cash_at<MINUTE
                and 0<=old[0]-old[24]<MINUTE and old[0]<=seen
                and e[20] and old[20]==e[20] and number(e[19]) and number(old[19])
                and e[19]>0 and old[19]>0 and model_at is not None and receipt is not None
                and model_at<=receipt<=seen and seen-model_at<=420_000
                and number(gex) is not None and gex!=0 and len(values[(scope,model,model_at)])==1):
            continue
        peer=legs.get(ROOTS[symbol][0]) or legs.get(ROOTS[symbol][1]) or book.get(cash_at)
        if not peer or peer["at"]!=cash_at or peer["observed"]>seen:
            continue
        cash_change=100*(e[19]/old[19]-1)
        peer_change=peer["change"]
        # Zero moves are neutral. Use no optimized threshold or claim of causality.
        relationship=("Co-move" if cash_change*peer_change>0 else
                      "Counter-move" if cash_change*peer_change<0 else "Flat / mixed")
        out.append(dict(seen=seen,cashAt=cash_at,scope=scope,model=model,modelAt=model_at,
                        receipt=receipt,gex=gex,price=e[19],cashSource=e[20],cashChange=cash_change,
                        regime=e[6],relationship=relationship,peer=peer))
    return out
