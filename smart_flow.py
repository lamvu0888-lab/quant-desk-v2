"""Display-only inference on current-session option prints. No worker dependencies."""
from collections import defaultdict, deque
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import re

from focus_universe import AS_OF, FOCUS_SYMBOLS
from market_session import ET, rth_bounds
from terminal_data import numeric, positive

MULTI = re.compile(r"spread|complex|multi[ _-]?leg|combination|straddle|strangle|butterfly|condor|combo|package", re.I)


def direction(row, raw):
    """Separate checked aggregate estimates from executions at an observed bid or ask."""
    price,bid,ask = row["price"],row["bid"],row["ask"]
    # Tradytics /options/flow supplies mid_price instead of individual fills.
    # A partial or contradictory execution record cannot fall back to this path.
    aggregate = (row.get("midPrice") and not any((price,bid,ask))
                 and all(raw.get(k) is None for k in ("price","bid","ask")))
    hit = "MID REF" if aggregate else "—"
    if price and bid and ask and bid < ask:
        hit = ("ASK" if price == ask else "BID" if price == bid else
               "OUTSIDE" if not bid < price < ask else
               "MID" if abs(price-(bid+ask)/2)<1e-8 else "INSIDE")
    if (any(raw.get(key) for key in ("multi_leg","is_multi_leg","is_spread","complex","package_id","spread_id","legs"))
            or any(MULTI.search(str(raw.get(k,""))) for k in ("condition","kind","strategy"))):
        return hit, 0, "Multi-leg"
    if not row["checked"] or row["side"] not in ("Buy","Sell"):
        return hit, 0, "Side unverified" if hit != "MID" else "Midpoint"
    if aggregate:
        score = numeric(raw.get("aggression"))
        if score not in (-3,-2,-1,1,2,3):
            return hit, 0, "Aggression unverified"
        if (score > 0) != (row["side"] == "Buy"):
            return hit, 0, "Side conflict"
        bullish = (score > 0) == (row["type"] == "Call")
        label = "Bullish" if bullish else "Bearish"
        if abs(score) >= 2:
            label = "Aggressive " + label.lower()
        return hit, 1 if bullish else -1, label + " est."
    if hit not in ("BID","ASK"):
        return hit, 0, {"MID":"Midpoint","INSIDE":"Inside spread","OUTSIDE":"Outside quote"}.get(hit,"Quote unverified")
    if (hit == "ASK") != (row["side"] == "Buy"):
        return hit, 0, "Side conflict"
    call = row["type"]=="Call"
    if hit == "ASK":
        return hit, 1 if call else -1, "Aggressive bullish" if call else "Aggressive bearish"
    return hit, -1 if call else 1, "Bearish · Call selling" if call else "Bullish · Put selling"


def annotate(symbol, items, floor=None):
    """Label only after scope checks and sorting. Never look ahead for repeat tags."""
    prior = defaultdict(deque)
    for at,row,raw in items:
        row["midPrice"] = positive(raw.get("mid_price"))
        hit, bias, label = direction(row,raw)
        kind = str(raw.get("kind") or "").lower()
        flag = kind.title() if kind in ("block","sweep") else ""
        contract = str(raw.get("contract") or "").replace(" ","").upper()
        series = (symbol,contract,row["expiry"],row["strike"],row["type"],bias)
        series_id = (*series[:-1],at.isoformat(),row["premium"],row["price"],row["size"],raw.get("id"))
        ident = sha256(repr(series_id).encode()).hexdigest()[:24]
        row.update(symbol=symbol,flowId=ident,hit=hit,bias=bias,reading=label,flag=flag,
                   unusual=bool(flag and floor and row["premium"]>=2*floor),
                   repeat5=0,repeat15=0,epoch=at.timestamp())
        if bias:
            previous = prior[series]
            previous.append(at)
            while at-previous[0]>timedelta(minutes=15):
                previous.popleft()
            row.update(repeat5=sum(at-t <= timedelta(minutes=5) for t in previous),
                       repeat15=len(previous))


def _peer(ctx, symbol, floor, order_type, paused):
    from workspace_data import _tape
    from terminal_demo import comparison_store
    peer = replace(ctx,ticker=symbol,store=comparison_store(symbol) if ctx.preview else ctx.store,paused=paused)
    rows,feed = peer.tape(min_premium=floor,type={"Calls":"call","Puts":"put"}.get(order_type))
    # A cache-only read is distinct from the user's Pause requests setting.
    peer.paused = False
    items,_,received,_ = _tape(peer,rows,feed,*rth_bounds(ctx.session),floor,order_type,[])
    return items,received,feed.loading


def totals(rows, anchor):
    out = {}
    for right in ("All","Call","Put"):
        windows = []
        for minutes in (5,15,30):
            sums = {1:0,-1:0,0:0}
            for r in rows:
                if right!="All" and r["type"]!=right:
                    continue
                if 0<=anchor-r["epoch"]<minutes*60:
                    sums[r["bias"]]+=r["premium"]
            windows.append(dict(minutes=minutes,bull=sums[1],bear=sums[-1],unknown=sums[0]))
        out[right] = windows
    return out


def flow_view(state, ctx, data, feed, default_floor):
    """The default reuses the current tape. Pace extra reads only while opted in."""
    from workspace_data import _receipt
    # Preview interactions must never opt a live viewer into extra requests.
    if state.get("flow_preview", ctx.preview) != ctx.preview:
        state["flow_watch"] = False
    state["flow_preview"] = ctx.preview
    watch = state.get("flow_watch") is True
    names = FOCUS_SYMBOLS if watch else (ctx.ticker,)
    anchor = min(ctx.now,rth_bounds(ctx.session)[1])
    extra,ready,waiting,late,missing = [],[],[],[],[]
    allowed = data["ordersEnabled"] and not ctx.paused and not ctx.expiry_waiting
    state["flow_allowed"] = allowed
    cache_key = (str(ctx.session),data["mode"],ctx.expiry,data["orderType"])
    if state.get("flow_context") != cache_key:
        state["flow_context"] = cache_key
        state["flow_reads"] = {}
    reads = state.setdefault("flow_reads",{})
    # Never queue a 13-request burst alongside chart inputs. Reuse pending or
    # completed cache entries, with at most two additional starts per second.
    now = ctx.now.timestamp()
    count = sum(t > now-1 for t in reads.values())
    peers = [s for s in names if s != ctx.ticker]
    cadence = 60 if data["status"]=="OPEN" else 300
    # A closed-session workspace may refresh just once per minute. Service
    # never-read names first, then rotate by age to avoid starving the tail.
    due = sorted((s for s in peers if now-reads.get(s,0) >= cadence),
                 key=lambda s: reads.get(s,0))[:max(0,2-count)]
    warming = False
    floors = {}
    for symbol in names:
        floor = state.get("price_min_"+symbol,default_floor(symbol))
        floors[symbol] = floor
        if not allowed:
            missing.append(symbol)
            continue
        if symbol==ctx.ticker:
            items,received,loading = data["prints"],_receipt(ctx,feed),feed.loading
        else:
            start = ctx.preview or symbol in due
            if start:
                reads[symbol]=now
            items,received,loading=_peer(ctx,symbol,floor,data["orderType"],not start)
            loading=loading or symbol not in reads
            warming |= symbol not in reads or (loading and not received and now-reads[symbol]<20)
        if not received:
            (waiting if loading else missing).append(symbol)
        elif anchor-received>timedelta(minutes=2):
            late.append(symbol)
        else:
            ready.append(symbol)
            if symbol!=ctx.ticker:
                extra.extend(items)
    state["flow_warming"] = warming and not ctx.preview
    # Cap the cross-symbol transfer, while calculating sums over every loaded
    # eligible print. Chart rows always retain their own exact trade identity.
    sample = (data["prints"] if ctx.ticker in ready else []) + extra
    extra.sort(key=lambda r: r["epoch"],reverse=True)
    clipped = len(extra)>250
    extra=extra[:250]
    state["flow_targets"]={r["flowId"]:r["symbol"] for r in extra}
    pin=state.get("flow_pin")
    if pin and (not watch or pin["symbol"]!=ctx.ticker or ctx.paused
                or not 0 <= now-pin["started"] <= 30 or pin["context"][:2]!=cache_key[:2]):
        state.pop("flow_pin",None)
        pin=None
    summary_count = sum(1 for row in sample if row.get("hit")=="MID REF" and row["bias"]
                        and 0 <= anchor.timestamp()-row["epoch"] < 1800)
    return dict(watch=watch,asOf=AS_OF,names=list(names),others=extra,ready=ready,waiting=waiting,
                summaryCount=summary_count,
                late=late,missing=missing,floors=floors,clipped=clipped,clock=anchor.astimezone(ET).strftime("%H:%M:%S"),
                windows=totals(sample,anchor.timestamp()),pin=pin["flowId"] if pin else None)


def handle_action(state, change, select):
    """Accept only scope controls or IDs already published to this session."""
    if not isinstance(change,dict) or change.get("ticker")!=state.get("desk_ticker"):
        return
    if change.get("action")=="scope" and type(change.get("watch")) is bool:
        if change["watch"] and not state.get("flow_allowed"):
            return
        state["flow_watch"]=change["watch"]
        state.pop("flow_pin",None)
        state.pop("flow_targets",None)
    elif change.get("action")=="locate" and state.get("flow_watch") is True and state.get("flow_allowed"):
        key=change.get("flowId")
        symbol=state.get("flow_targets",{}).get(key) if isinstance(key,str) else None
        if symbol in FOCUS_SYMBOLS and symbol!=state["desk_ticker"]:
            from time import time
            from terminal_demo import DEMO_AT
            context=state.get("flow_context")
            started=DEMO_AT.timestamp() if context and context[1]=="Preview" else time()
            state["flow_pin"]=dict(flowId=key,symbol=symbol,started=started,context=context)
            select(symbol)
