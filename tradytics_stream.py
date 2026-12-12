"""Experimental SSE observation, isolated from all decision inputs."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import time
import requests

from dealer_integrity import same_day_sample
from market_session import ET, rth_bounds
from tradytics_shared import _clean

SSE = "https://stream.tradytics.com/v1/sse"


def messages(lines, stop_at=None):
    event = []
    for raw in lines:
        if stop_at and datetime.now(timezone.utc) >= stop_at:
            return
        if raw.startswith(b"data:"):
            event.append(raw[5:].strip())
        elif not raw and event:
            yield json.loads(b"\n".join(event))
            event.clear()


def capture(cache, packet, received, previous):
    if not isinstance(packet, dict) or packet.get("type") != "event":
        return previous
    if packet.get("sym") != "SPX" or packet.get("ch") not in ("dealer", "dealer:SPX"):
        return previous
    seq = packet.get("seq")
    if type(seq) is not int or seq < 0 or previous is not None and seq <= previous:
        return previous
    # Channel sequence numbers may span other symbols. Never infer a missing
    # 0DTE model from a jump or coerce generic dealer frames into fast strikes.
    data = packet.get("data")
    matched = (isinstance(data, dict) and data.get("symbol") == "SPX" and data.get("view") == "strikes"
               and data.get("unit") == "usd_per_1pct_move" and data.get("time") and data.get("spot_at")
               and same_day_sample(data, packet.get("meta", {}), packet, stream=True))
    sample = {"received_at": received.isoformat(), "transport": "stream", "seq": seq,
              "prior_seq": previous, "comparable": bool(matched)}
    if matched:
        sample.update(data=_clean(data), meta=_clean(packet.get("meta") or {}))
    with cache.transaction(write=True) as sql:
        cache._append(sql, "dealer_stream", "SPX", "OK" if matched else "UNMATCHED", sample)
    return seq


def listen(cache, key):
    now = datetime.now(timezone.utc)
    session = rth_bounds(now.astimezone(ET).date())
    if not session or not session[0] <= now < session[1]:
        return
    key = key.strip()
    cache.bind_stream(key)
    previous, wait = None, 1
    while datetime.now(timezone.utc) < session[1]:
        headers = {"Accept": "text/event-stream", "Authorization": "Bearer " + key}
        if previous is not None:
            headers["Last-Event-ID"] = str(previous)
        try:
            with requests.get(SSE, params={"channels": "dealer:SPX"}, headers=headers, stream=True,
                              allow_redirects=False, timeout=(4, 35)) as response:
                if response.status_code != 200:
                    raise RuntimeError("Stream unavailable")
                for packet in messages(response.iter_lines(chunk_size=1), session[1]):
                    receipt = datetime.now(timezone.utc)
                    if receipt >= session[1]:
                        return
                    if packet.get("type") == "reconnect":
                        break
                    seq = capture(cache, packet, receipt, previous)
                    if seq != previous:
                        wait = 1
                        previous = seq
        except requests.RequestException:
            with cache.transaction(write=True) as sql:
                cache._append(sql, "dealer_stream", "SPX", "NETWORK",
                              {"received_at": datetime.now(timezone.utc).isoformat(), "prior_seq": previous})
        time.sleep(wait)
        wait = min(60, wait * 2)
