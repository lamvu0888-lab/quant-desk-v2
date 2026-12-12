"""Display-only research. The dashboard reads the cache without creating a vendor request."""
from __future__ import annotations

import hashlib
import os

import streamlit as st

from dealer_integrity import same_day_sample, validate_exposure
from terminal_data import numeric, positive, time_or_none
from terminal_style import compact, amount
from tradytics_advisory import AdvisoryReader
from tradytics_feed import Feed, Snapshot
from tradytics_shared import SharedCache
from v3_provenance import display_only


def fast_run(ctx, item):
    if not isinstance(item, dict):
        return None
    data, meta = item.get("data"), item.get("meta", {})
    if not isinstance(data, dict) or not isinstance(meta, dict):
        return None
    if (not same_day_sample(data, meta, item) or data.get("view") != "strikes"
            or data.get("symbol") != "SPX" or ctx.ticker != "SPX" or data.get("date") != str(ctx.session)
            or not positive(data.get("spot")) or numeric(data.get("total")) is None or not data.get("spot_at")
            or not isinstance(data.get("levels"), dict) or meta.get("incomplete_sample")):
        return None
    snap = Snapshot(data, meta, time_or_none(item.get("received_at")))
    obj, issue = validate_exposure(ctx, "gamma", str(ctx.session), Feed(snap), max_age=60)
    if not issue:
        return obj


def _read():
    return SharedCache.from_env().read({"dealer": ("gamma_0dte", {"symbol": "SPX", "view": "strikes"})})


@st.cache_resource(max_entries=1, show_spinner=False, on_release=lambda reader: reader.close())
def _reader(identity):
    return AdvisoryReader(_read, seconds=5)


def panel(ctx, plan):
    if (os.getenv("TRADYTICS_RESEARCH_ENABLED") != "1" or ctx.preview or ctx.paused
            or ctx.ticker not in ("SPX", "SPY", "QQQ")):
        return
    from tradytics_shadow import _prediction
    signal = plan.get("movement_v3") or {}
    close = time_or_none(signal.get("at"))
    if (display_only(signal) or not close or not 0 <= (ctx.now-close).total_seconds() < 60
            or signal.get("symbol") != ctx.ticker or time_or_none(signal.get("processed")) != ctx.now
            or not signal.get("forecasts", {}).get("5")):
        return
    with st.expander("Movement research · excluded from entry decisions"):
        watch = _prediction(ctx.now, close, signal, ())
        st.text("Pressure and acceleration · " + {1:"upward watch", -1:"downward watch"}.get(
            watch["extra"], "no additional warning"))
        st.caption("A watch uses the latest completed flow minute. No implied probability or order.")
        if ctx.ticker != "SPX":
            return
        identity = hashlib.sha256(repr([os.getenv(k) for k in ("TRADYTICS_CACHE_NAMESPACE",
                                   "TRADYTICS_CACHE_DSN", "TRADYTICS_CACHE_PATH")]).encode()).digest()
        item = _reader(identity).poll().get("dealer")
        obs = fast_run(ctx, item)
        if not obs:
            st.caption("Waiting for a current SPX 0DTE model and spot timestamp.")
            return
        levels = obs["levels"]
        st.text(f"SPX 0DTE · {compact(obs['total'], currency=True, signed=True)} per 1% move")
        st.caption(" · ".join(f"{title} {amount(positive(levels.get(key)))}" for key,title in
                              (("put_wall","Put wall"), ("flip","Flip"), ("call_wall","Call wall"))))
        age = (ctx.now - time_or_none(obs["time"])).total_seconds()
        st.caption(f"Model age {age:.0f}s · Net gamma describes exposure. Direction requires separate evidence.")
