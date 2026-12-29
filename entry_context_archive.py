"""Bounded, attribution-only context for an already evaluated standalone scan.

No providers, clock reads, journal calls, sorting of market history, or trading
decisions. The scanner calls this only AFTER all normal reservations/wakeups.
It describes context available to the shared scan, not proof a family used it.
"""
from datetime import date, datetime, timedelta, timezone
from math import isfinite
import re

VERSION = "entry-context.1"
ROOTS = {"SPX", "SPY", "QQQ", "MES", "MNQ"}
REGIMES = {"Normal", "Uptrend", "Downtrend", "Trend", "Range", "Compression",
           "Compressing", "Expansion", "Expanding", "Chop", "Warming up"}
FEEDS = {"Webull", "Schwab", "Tradytics"}
KEYS = ("quote_at", "entry_bar", "bar")
_ID = re.compile(r"[a-zA-Z0-9_:+ .()/%|\-]{1,256}\Z")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
_VERSION = re.compile(r"\d+(?:\.\d+){0,3}\Z")
_FUTURE = re.compile(r"/?(?:ES|MES|NQ|MNQ)[HMUZ]\d{2,4}\Z")


def mapping(value):
    return value if isinstance(value, dict) else {}


def number(value):
    # Do not serialize bools, infinity, provider strings or objects.
    return value if type(value) in (int, float) and abs(value) <= 1e100 and isfinite(value) else None


def instant(value):
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else None
    except (TypeError, ValueError, OverflowError, AttributeError):
        return None


def ready_at(value, cutoff, max_age):
    at = instant(value)
    return at if at is not None and 0 <= (cutoff-at).total_seconds() <= max_age else None


def iso(dt):
    return dt.isoformat() if dt else None


def chosen(value, options):
    return value if isinstance(value, str) and value in options else None


def dated(value):
    value = str(value) if type(value) is date else value
    return value if isinstance(value, str) and _DATE.fullmatch(value) else None


def safe_id(value):
    return value if isinstance(value, str) and _ID.fullmatch(value) else None


def capture(symbol, cutoff, plan, payload, *, model=None, gamma_meta=None, session_open=None):
    """Project already-validated context; missing/late is never neutral.

    All values belong to the *scan* cutoff. Never treat a rank made later, a
    later gamma model, or peer data from a subsequent scan as a confirmation.
    Scope/version omissions remain explicit and prevent comparative GEX study.
    """
    cutoff = instant(cutoff)
    if (not cutoff or symbol not in ROOTS or plan.get("symbol") != symbol
            or payload.get("phase") != "evaluated" or plan.get("demo") is True
            or "paper" not in (payload.get("scan_grants") or ())):
        return None
    if instant(plan.get("detected")) is None or instant(plan["detected"]) > cutoff:
        return None
    timing = mapping(plan.get("feed_timing"))
    trade = {k: number(plan.get(k)) for k in ("direction","price","vwap","volume_ratio","rr","score")}
    cash = next((r for r in payload.get("cash", ()) if isinstance(r,dict)
                 and r.get("source") == plan.get("source")), {})
    cash_at = ready_at(plan.get("quote_at"),cutoff,30)
    receipt = instant(cash.get("quote_received_at"))
    bar = ready_at(timing.get("minute_at"),cutoff,120)
    bar_receipt = instant(cash.get("bar_received_at"))
    verified = (plan.get("price_context_ready") is True and timing.get("quote_ready") is True
                and cash.get("quote_state") == cash.get("candle_state") == "READY"
                and cash_at and receipt and cash_at <= receipt <= cutoff
                and instant(cash.get("quote")) == cash_at
                and bar and bar_receipt and bar <= bar_receipt <= cutoff
                and instant(cash.get("candle")) == bar
                and plan.get("source") in FEEDS and trade["price"] is not None and trade["price"] > 0)
    if not verified:
        return {"version":VERSION,"symbol":symbol,"at":iso(cutoff),"state":"cash_unverified"}
    m = mapping(plan.get("movement"))
    context = {"version":VERSION,"symbol":symbol,"at":iso(cutoff),"state":"observed",
               "source":chosen(plan.get("source"),FEEDS),"session":dated(plan.get("session")),
               "cash_at":iso(cash_at),"cash_received_at":iso(receipt),"minute_close":iso(bar),
               "bar_received_at":iso(bar_receipt),"regime":chosen(plan.get("regime"),REGIMES),
               "price":trade["price"],"vwap":trade["vwap"],"direction":trade["direction"],
               "volume_ratio":trade["volume_ratio"],
               "movement":{k:m[k] for k in ("accelerating","released","price_confirmed","boundary_hold","range_hold")
                           if type(m.get(k)) is bool}}
    context["movement"].update({k:number(m.get(k)) for k in ("momentum","efficiency","net_atr","hold_level","closed_bars")})
    # Only copy a numeric model which passed the existing decision validator.
    # The raw object is not serialized and its receipt must match the plan.
    raw, meta = mapping(model), mapping(gamma_meta)
    gtime = ready_at(timing.get("dealer_model_at"),cutoff,420)
    grec = instant(timing.get("dealer_received_at"))
    gex = number(plan.get("gex"))
    expiry = dated(plan.get("expiry"))
    scope = expiry if expiry else ("All DTE" if plan.get("scope") == "All DTE" else None)
    version = raw.get("version") or raw.get("model_version") or raw.get("model") or meta.get("model_version")
    version = version if isinstance(version,str) and _VERSION.fullmatch(version) else None
    # Existing validation establishes the unit; retain only the documented unit.
    unit = raw.get("unit")
    if (timing.get("dealer_state") == "Verified" and gtime and grec and gtime<=grec<=cutoff
            and instant(raw.get("time")) == gtime and raw.get("symbol") in (None,symbol)
            and gex is not None and number(raw.get("total")) == gex
            and raw.get("comparable") is not False and not raw.get("incomplete_sample")
            and raw.get("expiry") in (None,expiry) and raw.get("unit") == "usd_per_1pct_move" and scope):
        context["gamma"] = {"value":gex,"at":iso(gtime),"received_at":iso(grec),
                            "scope":scope,"model_version":version,
                            "unit":unit,
                            "comparability":"requires_matching_scope_version_unit"}
    flow = {}
    opened = instant(session_open)
    flow_eligible = bool(opened and cutoff >= opened + timedelta(minutes=30))
    context["flow_opening_excluded"] = not flow_eligible
    # Tradytics confirmation belongs to the original directional calculation,
    # not the independent family. Only fresh completed bins with timed receipt.
    for interval in ("1m","5m"):
        f = mapping(mapping(plan.get("flow_diagnostics")).get(interval))
        t = ready_at(f.get("latest_close"),cutoff,90 if interval=="1m" else 420)
        received = instant(f.get("received_at"))
        if (flow_eligible and f.get("source")=="Tradytics" and f.get("symbol")==symbol
                and f.get("status")=="fresh" and t and received and t<=received<=cutoff
                and instant(f.get("expected_close"))==instant(f.get("price_close"))==t):
            flow[interval]={"close":iso(t),"received_at":iso(received),
                "confirmation":chosen(f.get("confirmation"),{"confirmed","contrary","mixed","below_floor","missing_bins","not_evaluated","no_direction","floor_unavailable"}),
                "available":number(f.get("available")),"required":number(f.get("required"))}
    context["flow"]=flow
    cvd=mapping(plan.get("cvd_proxy"))
    ctime=ready_at(cvd.get("close"),cutoff,120)
    instrument=cvd.get("symbol")
    if (ctime and number(cvd.get("delta")) is not None and
            (instrument==symbol or isinstance(instrument,str) and _FUTURE.fullmatch(instrument))
            and cvd.get("quality") in ("footprint","sampled","estimated") and ctime==bar):
        context["cvd"]={"close":iso(ctime),"delta":number(cvd["delta"]),
                        "instrument":instrument,"quality":cvd["quality"]}
    context["ema"]={window:{k:number(mapping(mapping(plan.get("ema")).get(window)).get(k))
                          for k in ("direction","ema9","ema21")} for window in ("1m","3m","5m")}
    context["five_minute_close"]=iso(ready_at(plan.get("bar"),cutoff,420))
    peer=mapping(mapping(plan.get("movement_v3")).get("cross_market"))
    peer_at=ready_at(peer.get("at"),cutoff,120)
    peer_symbol=peer.get("symbol")
    if (peer_at==bar and isinstance(peer_symbol,str) and _FUTURE.fullmatch(peer_symbol)
            and peer.get("source") in FEEDS and number(peer.get("change_pct")) is not None):
        context["peer"]={"symbol":peer_symbol,"source":peer["source"],"at":iso(peer_at),
                         "change_pct":number(peer["change_pct"]),"shadow":True}
    levels=mapping(plan.get("gamma_levels"))
    context["gamma_levels"]={k:number(levels.get(k)) for k in ("flip","call_wall","put_wall")
                             if number(levels.get(k)) is not None} if "gamma" in context else {}
    profile=mapping(payload.get("_profile_shadow"))
    context["profile"]={}
    instrument=profile.get("instrument")
    if (profile.get("available") is True and profile.get("symbol")==symbol
            and instant(profile.get("through"))==bar
            and (instrument==symbol or isinstance(instrument,str) and _FUTURE.fullmatch(instrument))):
        for k in ("prior","developing"):
            frozen=mapping(profile.get(k))
            through=instant(frozen.get("through"))
            if through and through<bar:
                vals={name:number(frozen.get(name)) for name in ("vah","poc","val")}
                if all(v is not None for v in vals.values()) and vals["val"]<=vals["poc"]<=vals["vah"]:
                    context["profile"][k]={**vals,"through":iso(through),"instrument":instrument,
                                            "basis":number(profile.get("basis"))}
    return context


def attach(event, context):
    """Attach only to immutable scan record after reservation processing.

    Link by exact candidate IDs, including rotation's independent records.
    IDs are references, not assertions the candidate used shared context.
    """
    if not isinstance(context,dict):
        return event
    refs={x for v in mapping(event.get("refs")).values() if (x:=safe_id(v))}
    rows=mapping(mapping(event.get("rotation")).get("rows"))
    for row in rows.values():
        if isinstance(row,dict) and (x:=safe_id(row.get("ref"))):
            refs.add(x)
    return {**event,"entry_context_v1":{**context,"candidate_refs":sorted(refs),
                 "attribution":"shared_scan_context_not_strategy_confirmation"}}
