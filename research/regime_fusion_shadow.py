"""Read-only, as-of regime fusion research. No ledger, broker, provider or worker imports.

Outputs hypotheses, never orders, reservations, fills, or strategy gates.
"""
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from time import perf_counter_ns
import argparse
import json

VERSION = "regime-fusion-shadow.1"
SYMBOLS = {"MES", "MNQ", "SPX", "SPY", "QQQ"}
# A vote is an evidence *proxy*, not statistical independence. Multiple
# detectors sharing the same primitive cannot earn multiple votes.
RULES = {
    "EMA 9/21 pullback": ("trend", "ma_trend"),
    "EMA 8/10 continuation": ("trend", "ma_trend"),
    "Multi-timeframe continuation": ("trend", "ma_trend"),
    "EMA pullback": ("trend", "ma_trend"),
    "EMA 9/21 Pullback": ("trend", "ma_trend"),
    "First VWAP pullback": ("trend", "vwap"),
    "Power hour momentum": ("trend", "price_break"),
    "VWAP reclaim/rejection": ("trend", "vwap"),
    "VWAP reclaim": ("trend", "vwap"),
    "VWAP rejection": ("trend", "vwap"),
    "Opening range breakout": ("breakout", "price_break"),
    "Market structure breakout": ("breakout", "price_break"),
    "Breakout close": ("breakout", "price_break"),
    "Early confirmed breakout": ("breakout", "price_break"),
    "Chart Match Breakout": ("breakout", "price_break"),
    "Provisional quote breakout": ("breakout", "price_break"),
    "Volume expansion breakout": ("breakout", "volume_expansion"),
    "Compression expansion": ("breakout", "volume_expansion"),
    "Volatility compression breakout": ("breakout", "price_break"),
    "Low-volume acceleration": ("breakout", "volume_profile"),
    "Breakout retest": ("retest", "price_retest"),
    "Breakout and retest": ("retest", "price_retest"),
    "Failed breakout reversal": ("reversal", "price_reversal"),
    "Liquidity sweep reversal": ("reversal", "price_reversal"),
    "Liquidity sweep reclaim": ("reversal", "price_reversal"),
    "Liquidity sweep rejection": ("reversal", "price_reversal"),
    "Failed breakout and liquidity trap": ("reversal", "price_reversal"),
    "Overnight gap reversal": ("reversal", "price_reversal"),
    "Gamma wall rejection": ("reversal", "dealer"),
    "CVD divergence reversal": ("reversal", "signed_volume"),
    "Range reversal": ("reversal", "price_reversal"),
    "Key level rejection": ("reversal", "price_reversal"),
    "Key level bounce": ("reversal", "price_reversal"),
    "VWAP mean reversion": ("mean_reversion", "vwap"),
    "Value area reversal": ("mean_reversion", "volume_profile"),
    "Support/resistance bounce": ("mean_reversion", "price_reversal"),
}
PREFERRED = {
    "Trend": {"trend", "retest", "breakout"},
    "Expansion": {"trend", "breakout", "retest"},
    "Compression": {"breakout"},
    "Range": {"reversal", "mean_reversion"},
}
# Compatible siblings can contribute different axes without counting the
# same moving average, sweep or price crossing more than once.
CLUSTER = {
    "Trend": {"trend":"continuation", "retest":"continuation", "breakout":"breakout"},
    "Expansion": {"trend":"continuation", "retest":"continuation", "breakout":"breakout"},
    "Compression": {"breakout":"breakout"},
    "Range": {"reversal":"reversal", "mean_reversion":"reversal"},
}

def stamp(value):
    try:
        t = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return t if t.utcoffset() is not None else None
    except (AttributeError, ValueError, TypeError, OverflowError):
        return None

def fresh(value, at, seconds=85):
    t = stamp(value)
    return t is not None and 0 <= (at-t).total_seconds() <= seconds

def evaluate(snapshot):
    """One complete, immutable observation batch at its original receipt time.
    No waiting for a later bar. A strict disagreement abstains. No P/L implied.
    """
    started = perf_counter_ns()
    symbol, session = snapshot.get("symbol"), snapshot.get("session")
    observed, bar = stamp(snapshot.get("at")), stamp(snapshot.get("bar"))
    context = snapshot.get("context") or {}
    regime = context.get("regime")
    side_hint = context.get("direction")
    result = dict(version=VERSION, mode="SHADOW_ONLY", symbol=symbol, session=session,
                  at=snapshot.get("at"), bar=snapshot.get("bar"), regime=regime,
                  source_id=snapshot.get("source_id"), state="unverified",
                  executable_fill="unverified", realized_pnl=None,
                  native="unverified", with_cash="unverified")
    def done(state, reason, **extra):
        return dict(result, state=state, reason=reason, **extra,
                    compute_us=(perf_counter_ns()-started)/1000)
    if (symbol not in SYMBOLS or not isinstance(session,str) or not session
            or not observed or not bar or not fresh(snapshot.get("bar"), observed)
            or not snapshot.get("source_id") or snapshot.get("complete") is not True):
        return done("unverified", "missing, incomplete or stale observation")
    if (context.get("verified") is not True or regime not in PREFERRED
            or type(side_hint) is not int or side_hint not in (-1,0,1)
            or not fresh(context.get("bar"), observed)
            or stamp(context.get("bar")) != bar
            or not fresh(context.get("at"), observed)
            or stamp(context["at"]) < bar
            or context.get("symbol") != symbol):
        return done("unverified", "same-symbol as-of regime evidence missing")
    contract = snapshot.get("contract")
    if symbol in ("MES","MNQ") and (not isinstance(contract,str) or not contract.lstrip("/").startswith(symbol)):
        return done("unverified", "verified futures contract missing")
    groups = defaultdict(dict)
    eligible = []
    for vote in snapshot.get("votes", ()):
        name, side, ident = vote.get("setup"), vote.get("side"), vote.get("id")
        if (vote.get("eligible") is not True or name not in RULES
                or type(side) is not int or side not in (-1,1)
                or not isinstance(ident,str) or not ident
                or vote.get("symbol") != symbol or vote.get("session") != session
                or (symbol in ("MES","MNQ") and vote.get("contract") != contract)
                or stamp(vote.get("bar")) != bar
                or not fresh(vote.get("at"), observed)
                or stamp(vote["at"]) < bar):
            continue
        group, axis = RULES[name]
        if group not in PREFERRED[regime]:
            continue
        eligible.append(vote)
        groups[(side, CLUSTER[regime][group])].setdefault(axis, []).append(vote)
    if not eligible:
        return done("no_trigger", "no eligible regime-compatible input")
    if len({v["side"] for v in eligible}) > 1:
        return done("conflict", "eligible inputs oppose")
    side = eligible[0]["side"]
    if regime in ("Trend","Expansion") and side_hint != side:
        return done("wait", "native regime direction not aligned")
    ranked = sorted(groups.items(), key=lambda x: (-len(x[1]), x[0]))
    (_, cluster), axes = ranked[0]
    details = dict(side=side, cluster=cluster, evidence_axes=sorted(axes),
                   supporting_setups=sorted({v["setup"] for vv in axes.values() for v in vv}),
                   source_signals=sorted({v["id"] for vv in axes.values() for v in vv}))
    if len(axes)<2:
        return done("wait", "only one evidence axis; no extra candle required", **details)
    if len(ranked)>1 and len(ranked[1][1])==len(axes):
        return done("wait", "equal competing setup clusters", **details)
    first = min(stamp(v["at"]) for v in eligible)
    # A decision can be emitted immediately on this complete batch. The gap
    # from earliest input is observed, not a fabricated fill delay.
    delay = (observed-first).total_seconds()
    # Do not claim independence or a probability just because axes agree.
    cash = {v.get("cash_cohort","missing") for vv in axes.values() for v in vv}
    cash_label = next(iter(cash)) if len(cash)==1 else "mixed"
    key = "|".join(map(str,(VERSION,symbol,session,bar.isoformat(),contract or "underlying")))
    result.update(native="hypothesis",with_cash="opposing" if cash_label=="opposing" else "hypothesis")
    return done("hypothesis", "two nonduplicate evidence axes agree", **details,
                hypothesis_id=sha256(key.encode()).hexdigest(), cash_cohort=cash_label,
                input_wait_seconds=delay, additional_candles_required=0)

def futures_snapshots(symbol, payload):
    """Adapt immutable enhanced-book decision events, not eventual fills.
    Missing selector, bar, or time evidence stays unverified. Batches use
    identical recorded decision times; never merge later confirmations back.
    """
    book=payload.get("parity") or {}
    session=payload.get("session")
    grouped=defaultdict(list)
    for row in book.get("decisions",()):
        if row.get("at") and row.get("bar"):
            grouped[(row["at"],row["bar"],row.get("contract"))].append(row)
    for (at,bar,contract),rows in sorted(grouped.items(), key=lambda x: str(x[0])):
        labels=[r.get("regime_selector") or {} for r in rows]
        k={(l.get("regime"),l.get("direction"),l.get("context_bar"),l.get("at")) for l in labels}
        l=labels[0]
        ctx=dict(symbol=symbol, regime=l.get("regime"),direction=l.get("direction"),
                 bar=l.get("context_bar"),at=l.get("at"),
                 verified=len(k)==1 and all(x.get("native") in ("prefer","deprioritize") for x in labels))
        source_id=sha256("|".join(map(str,(symbol,session,at,bar,contract))).encode()).hexdigest()
        yield dict(symbol=symbol,session=session,at=at,bar=bar,contract=contract,
                   source_id=source_id,complete=book.get("research_only") is True,context=ctx,
                   votes=[dict(symbol=symbol, session=session, setup=r.get("name"),
                               side=r.get("side"), id=r.get("signal_id"),at=r.get("at"),
                               bar=r.get("bar"),contract=r.get("contract"),
                               eligible=r.get("state")=="pending" and (r.get("regime_selector") or {}).get("native")=="prefer",
                               cash_cohort=(r.get("regime_selector") or {}).get("cash_cohort","missing"))
                          for r in rows])

def option_snapshot(symbol, session, scan_id, observed, payload, context=None):
    """Saved paper_scan_event adapter. Existing stages do NOT encode a full
    directional regime; require separately verified same-bar context, otherwise
    explicitly unverified. No assumptions from later positions or quotes.
    Only actually queued, original/early/KLI/profile/rotation scan refs count.
    """
    stages=payload.get("stages") or {}
    refs=payload.get("refs") or {}
    bar=payload.get("entry_bar_at") or payload.get("bar_at")
    votes=[]
    for family, stage in stages.items():
        side=stage.get("direction")
        if type(side) is float and side in (-1.,1.): side=int(side)
        if family=="abc": continue # planning alone is not an entry signal
        votes.append(dict(symbol=symbol,session=session,setup=stage.get("setup"),side=side,
                          id=refs.get(family),at=(payload.get("queued_at") or {}).get(family),
                          bar=stage.get("entry_bar"),
                          eligible=payload.get("families",{}).get(family)=="candidate queued"
                                   and stage.get("status") in ("ENTER LONG","ENTER SHORT"),
                          cash_cohort="not_applicable"))
    return dict(symbol=symbol,session=session,at=observed,bar=bar,source_id=scan_id,
                complete=payload.get("phase")=="evaluated" and "paper" in (payload.get("scan_grants") or ()),
                context=context or {},votes=votes)

def report(snapshots):
    """One hypothesis per symbol/session/closed bar (first eligible observed).
    Subsequent snapshots cannot rewrite a prior decision. Non-decisions remain.
    """
    seen=set()
    for batch in sorted(snapshots,key=lambda x:stamp(x.get("at")) or datetime.max.replace(tzinfo=timezone.utc)):
        row=evaluate(batch)
        ident=row.get("hypothesis_id")
        if ident:
            if ident in seen:
                row.update(state="duplicate",reason="same closed bar already observed",
                           native="duplicate",with_cash="duplicate")
            seen.add(ident)
        yield row

def archive_snapshots(rows):
    """Read-only local export adapter: original saved payloads only.
    Each row is {kind,symbol,scope,origin,id,payload}. No database access.
    Optional separately retained, verified context must be supplied explicitly
    by the exporter as context; an option scan without it remains unverified.
    """
    for row in rows:
        kind=row.get("kind")
        symbol=row.get("symbol")
        p=row.get("payload")
        if isinstance(p,str):
            p=json.loads(p)
        if not isinstance(p,dict):
            continue
        if kind=="futures_lab_session_v1" and symbol in ("MES","MNQ"):
            yield from futures_snapshots(symbol,p)
        elif kind=="paper_scan_event" and symbol in ("SPX","SPY","QQQ"):
            yield option_snapshot(symbol,row.get("scope"),row.get("id"),row.get("origin"),p,row.get("context"))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",help="local JSONL of normalized immutable batches or journal exports")
    parser.add_argument("--journal-export",action="store_true",help="adapt original read-only observation export")
    args=parser.parse_args()
    with open(args.input,encoding="utf-8") as f:
        rows=(json.loads(line) for line in f if line.strip())
        for row in report(archive_snapshots(rows) if args.journal_export else rows):
            print(json.dumps(row,allow_nan=False,sort_keys=True))

if __name__=="__main__":
    main()
