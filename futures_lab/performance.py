"""Read-only P/L for one root. Each independent simulation contributes its own fills."""
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta
import json
import sqlite3

from .engine import FEE, SPEC, TICK, aligned, num, same_contract, time_of
from .worker import KIND


def realized(trades):
    # Closed fills already include both commissions. Do not recalculate at current rates.
    return sum(round(num(t["pnl"])*100) for book in trades.values() for t in book)


def prior_realized(connect, root, day):
    """Read only closed records before the displayed session, excluding replays and quotes."""
    if root not in SPEC:
        raise ValueError("unsupported root")
    with closing(connect()) as db:
        sqlite = isinstance(db,sqlite3.Connection)
        marker = "?" if sqlite else "%s"
        projection = ("json_object('session',json_extract(payload,'$.session'),"
                      "'paper',json_type(payload,'$.real_trading'),"
                      "'mode',json_extract(payload,'$.mode'),'positions',json_extract(payload,'$.positions'),"
                      "'trades',json_extract(payload,'$.trades'))" if sqlite else
                      "jsonb_build_object('session',p->'session','paper',jsonb_typeof(p->'real_trading'),"
                      "'real',p->'real_trading','mode',p->'mode','positions',p->'positions','trades',p->'trades')")
        source = "payload" if sqlite else "payload::jsonb AS p"
        query = (f"SELECT scope,{projection} FROM (SELECT scope,{source} FROM qd25_observation "
                 f"WHERE symbol={marker} AND kind={marker} AND scope<{marker}) AS sessions")
        seen=set()
        total=0
        for scope,raw in db.execute(query,(root,KIND,day)):
            row=json.loads(raw) if isinstance(raw,str) else raw
            locked = row["paper"]=="false" if sqlite else row["real"] is False
            if (scope in seen or row["session"]!=scope or not locked or row["mode"]!="PAPER_ONLY"
                    or row["positions"]!={}):
                raise ValueError("unverified prior session")
            seen.add(scope)
            total+=realized(row["trades"])
    return total


def mark(root, position, q, contract, now):
    """Estimated close at last verified bid (long) or ask (short), in cents."""
    try:
        bid,ask=num(q["bid"]),num(q["ask"])
        at,observed=time_of(q["at"]),time_of(q["observed"])
        qty,side,fill=num(position["qty"]),num(position["side"]),num(position["fill"])
        if not (q["source"]=="Schwab" and q["contract"]==position["contract"]
                and same_contract(root,contract,q["contract"]) and side in (-1,1)
                and 0<bid<=ask and ask-bid<=4*TICK and fill>0
                and all(aligned(x) for x in (fill,bid,ask))
                and qty>=1 and qty.is_integer() and min(num(q["bid_size"]),num(q["ask_size"]))>=qty
                and time_of(position["filled_at"])<=at
                and timedelta(0)<=observed-at<=timedelta(seconds=5)
                and timedelta(0)<=now-observed<=timedelta(seconds=45)):
            return None
        price=bid if side==1 else ask
        return round((side*(price-fill)*SPEC[root]-2*FEE)*qty*100)
    except (TypeError,KeyError,ValueError,OverflowError,OSError):
        return None


@dataclass(frozen=True)
class Performance:
    session: int
    realized: int | None
    unrealized: int | None
    marks: dict

    @property
    def total(self):
        if self.realized is not None and self.unrealized is not None:
            return self.realized+self.unrealized


def performance(root,s,now,prior=0):
    if root not in SPEC or s["mode"]!="PAPER_ONLY" or s["real_trading"] is not False:
        raise ValueError("unverified paper book")
    session=realized(s["trades"])
    quote=s.get("quote")
    unresolved="unresolved" in s.get("status","")
    if unresolved or (s.get("closed") and now>=time_of(s["closed"])):
        quote=None
    marks={name:mark(root,p,quote,s["contract"],now) for name,p in s["positions"].items()}
    open_net=None if unresolved or None in marks.values() else sum(marks.values())
    return Performance(session,None if prior is None else prior+session,open_net,marks)


def cards(result, *, cumulative):
    from paper_pnl import _STYLE, _usd
    values=[("Total P/L" if cumulative else "Session P/L", result.total),
            ("Realized P/L" if cumulative else "Session realized", result.realized),
            ("Unrealized P/L",result.unrealized)]
    if cumulative:
        values.append(("Session realized",result.session))
    else:
        values.append(("Open positions",len(result.marks)))
    cells="".join(f'<div>{name}{_usd(value) if name!="Open positions" else f"<b>{value}</b>"}</div>'
                  for name,value in values)
    return f'{_STYLE}<div class="qd-pl"><div class="numbers">{cells}</div></div>'
