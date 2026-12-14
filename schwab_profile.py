"""SPX paper profile proxy. Only observed within-minute volume increments count."""
from collections import deque
from datetime import timedelta
import re

from market_session import rth_bounds
from schwab_futures import MAX_GAP, MINUTE
from terminal_data import time_or_none
from v3_provenance import simulated_feed

LABEL = "Schwab sampled ES/MES"
MIN_BARS = 10


class ProfileSampler:
    """Called by the existing serialized futures quote reader. Never signs volume."""
    def __init__(self):
        self.rows = deque(maxlen=391)
        self.prev = None

    def update(self, sample):
        prev = self.prev
        self.prev = sample
        if not sample or (prev and (
                sample["contract"] != prev["contract"] or sample["total"] < prev["total"]
                or not timedelta(0) <= sample["at"] - prev["at"] <= MAX_GAP
                or not timedelta(0) <= sample["received"] - prev["received"] <= MAX_GAP)):
            self.rows.clear()
        if not sample:
            return []
        minute = sample["at"].replace(second=0, microsecond=0)
        price = sample["last"]
        if not self.rows or self.rows[-1]["time_utc"] != minute:
            self.rows.append(dict(time_utc=minute, symbol=sample["contract"][1:], open=price,
                                  high=price, low=price, close=price, volume=0, count=1,
                                  first=sample["at"], last=sample["at"]))
        elif sample["at"] > prev["at"]:
            b = self.rows[-1]
            b.update(high=max(b["high"], price), low=min(b["low"], price), close=price,
                     last=sample["at"], count=b["count"]+1, volume=b["volume"]+sample["total"]-prev["total"])
        # Never mutate a published bar. Do not apportion volume across minute boundaries.
        valid = []
        for b in reversed(self.rows):
            start = b["time_utc"]
            if start == minute:
                continue
            if (start != minute - (len(valid)+1)*MINUTE or b["first"]-start > MAX_GAP
                    or start+MINUTE-b["last"] > MAX_GAP or b["count"] < 6 or b["volume"] <= 0):
                break
            valid.append(b.copy())
        return valid[::-1]


def sample_window(ctx):
    """Read the same cached snapshot as CVD, independently of classified trade size."""
    store = getattr(ctx, "schwab_store", None)
    if getattr(getattr(store, "client", None), "supports_futures_proxy", False) is not True:
        return None, [], "Schwab futures unavailable"
    if hasattr(ctx, "profile_quotes"):
        feed = ctx.profile_quotes
    else:
        feed = store.get("futures_proxy", paused=True)
    now = ctx.now
    end = now.replace(second=0, microsecond=0)
    opened, closed = rth_bounds(ctx.session)
    if (not feed or feed.error or not feed.snapshot or simulated_feed(feed)
            or feed.snapshot.meta.get("source") != "Schwab" or feed.snapshot.meta.get("delay_minutes") != 0
            or not opened <= end < closed or not end <= feed.snapshot.received_at <= now
            or now-feed.snapshot.received_at > MAX_GAP):
        return None, [], "Waiting for fresh real-time Schwab ES/MES quotes"
    best, contract = [], None
    for root in ("ES", "MES"):
        leg = feed.obj.get(root) or {}
        code = leg.get("contract", "")
        at = time_or_none(leg.get("last_trade"))
        rows = leg.get("profile_bars", [])
        if (not re.fullmatch("/"+root+r"[HMUZ]\d{2}", code) or not at
                or not end <= at <= feed.snapshot.received_at or now-at > MAX_GAP
                or len(rows) <= len(best) or end-len(rows)*MINUTE < opened):
            continue
        if all(b["symbol"] == code[1:] and b["time_utc"] == end-i*MINUTE
               and b["volume"] > 0 for i,b in enumerate(reversed(rows),1)):
            best, contract = rows, code[1:]
    return contract, best, f"{LABEL} · {len(best)}/{MIN_BARS} consecutive minutes required"
