"""Display-only session structure. Replay the same checkpoints after every reload."""
from datetime import timedelta
from functools import lru_cache
from math import sqrt

from market_session import ET, rth_bounds
from terminal_data import time_or_none
from warning_engine import _minutes, MINUTE

LABEL = {-1:"Bearish", 0:"Neutral", 1:"Bullish"}


def _vote(move, floor):
    return int(move >= floor) - int(move <= -floor)


def _advance(state, candidate):
    """Two aligned checks to enter, two opposing checks to exit, three mixed to fade."""
    side, pending, count, mixed = state
    count = (count+1 if candidate == pending else 1) if candidate else 0
    mixed = 0 if candidate else mixed+1
    if side:
        if mixed >= 3 or (candidate == -side and count >= 2):
            # A persistent reversal must spend a full checkpoint at neutral.
            return 0, candidate, min(count,1), 0
    elif candidate and count >= 2:
        side = candidate
    return side, candidate, count, mixed


def _setup(data, i, side, candidate, scale):
    """Watch a still-intact level only. The next 5-minute checkpoint expires it."""
    if not side or candidate == -side:
        return
    # Establish the boundaries before the latest five-minute approach.
    earlier = data[i-15:i-5]
    recent = data[i-5:i]
    hi, lo = max(b[1] for b in earlier), min(b[2] for b in earlier)
    high5, low5 = max(b[1] for b in recent), min(b[2] for b in recent)
    price = recent[-1][3]
    span = hi-lo
    if span < price*max(8,scale*2)/10000 or high5-low5 > .72*span:
        return
    if side > 0 and high5 < hi and 0 < hi-price <= .30*span and low5 > lo:
        return hi,low5
    if side < 0 and low5 > lo and 0 < price-lo <= .30*span and high5 < hi:
        return lo,high5


def path(data):
    """Input is a verified gap-free tuple of RTH OHLC rows. No future slices."""
    state = (0,0,0,0)
    since = 15
    if len(data)<15:
        return
    closes = [data[0][0]]+[b[3] for b in data]
    moves = [1e4*(b/a-1) for a,b in zip(closes,closes[1:])]
    top,bottom=max(b[1] for b in data[:15]),min(b[2] for b in data[:15])
    for i in range(15,len(data)+1,5):
        price=closes[i]
        avg=sum(closes[1:i+1])/i
        recent=moves[max(0,i-30):i]
        scale=max(2,sqrt(sum(x*x for x in recent)/len(recent)))
        spans={n:1e4*(price/closes[i-n]-1) for n in (15,30,60) if n<=i}
        votes={n:_vote(x,max(8,.7*scale*sqrt(n))) for n,x in spans.items()}
        anchor=_vote(1e4*(price/avg-1),max(5,scale))
        opening=int(price>top)-int(price<bottom)
        strength=sum(votes.values())+anchor+opening
        candidate=_vote(strength,3)
        if candidate and (anchor!=candidate or
                (i>=30 and candidate not in (votes.get(30),votes.get(60)))):
            candidate=0
        old=state[0]
        state=_advance(state,candidate)
        side=state[0]
        if side!=old:
            since=i
        review=bool(side and (candidate==-side or state[3] or anchor==-side))
        setup=_setup(data,i,side,candidate,scale) if anchor==side else None
        yield dict(minute=i,side=side,since=since,review=review,spans=spans,
                   average=avg,opening=opening,high=top,low=bottom,setup=setup)


@lru_cache(maxsize=16)
def _last(data):
    return list(path(data))[-1]


def describe(signal,rows,daily,asof):
    """Validate independently of pressure. Never issue a live watch for old data."""
    if not signal.get("available"):
        return None
    opened,closed=rth_bounds(signal["session"])
    through=time_or_none(signal["through"])
    now=time_or_none(asof)
    if not through or not now or not opened+15*MINUTE<=through<=min(closed,now):
        return None
    live=signal["mode"]=="Live"
    if live and (now>=closed or now-through>=MINUTE):
        return None
    slots=_minutes(rows,opened,through,now)
    n=(through-opened)//MINUTE
    if len(slots)!=n or not all(slots.values()):
        return None
    series=tuple(slots[k][:4] for k in sorted(slots))
    if series[-1][3]!=signal["price"] or len({v[5] for v in slots.values() if v[5]})>1:
        return None
    i=n-n%5
    frame=_last(series[:i])
    side=frame["side"]
    def clock(m):
        return (opened+timedelta(minutes=m)).astimezone(ET).strftime("%H:%M")
    trend=LABEL[side]
    phase="Under review" if frame["review"] else "Holding" if side else "No confirmed trend"
    watch=""
    if live and frame["setup"] and opened+(i+5)*MINUTE<closed:
        trigger,cancel=frame["setup"]
        later=series[i:n]
        broken=any(b[1]>=trigger if side>0 else b[2]<=trigger for b in later)
        failed=any(b[2]<=cancel if side>0 else b[1]>=cancel for b in later)
        if not (broken or failed):
            word="above" if side>0 else "below"
            watch=(f"Watch {word} {trigger:,.2f} · cancel at {cancel:,.2f} "
                   f"· expires {clock(i+5)} ET")
    day=daily.get("backdrop") if daily.get("available") else None
    return dict(trend=trend,phase=phase,since=clock(frame["since"]),at=clock(i),
                spans=" · ".join(f"{m}m {frame['spans'][m]/100:+.2f}%" if m in frame["spans"]
                                  else f"{m}m —" for m in (15,30,60)),
                session=f"Session mean {frame['average']:,.2f} · Opening range {frame['low']:,.2f}–{frame['high']:,.2f}",
                backdrop=day or "Daily context unavailable",watch=watch,side=side)
