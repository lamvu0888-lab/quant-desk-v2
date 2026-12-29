"""After-close, read-only confirmation attribution (not a new simulated fill engine).

Exports are supplied by an operator from saved evidence. No worker import,
dashboard import, broker/market/AI request, database connection or promotion.
Evaluate exactly linked existing candidates, never reconstruct missing history.
"""
import argparse
from collections import defaultdict
import json
from entry_context_archive import instant, number, mapping

VERSION="confirmation-cohorts.1"
DISCOVERY_END="2026-12-29"
FAMILIES={
    "EMA 9/21 pullback":"trend","EMA 9/21 Pullback":"trend","EMA pullback":"trend",
    "EMA 8/10 continuation":"trend","Multi-timeframe continuation":"trend",
    "First VWAP pullback":"trend","Power hour momentum":"trend",
    "VWAP reclaim/rejection":"trend","VWAP reclaim":"trend","VWAP rejection":"trend",
    "Breakout retest":"retest","Breakout and retest":"retest",
    "Opening range breakout":"breakout","Market structure breakout":"breakout",
    "Volume expansion breakout":"breakout","Compression expansion":"breakout",
    "Volatility compression breakout":"breakout","Breakout close":"breakout",
    "Early confirmed breakout":"breakout","Low-volume acceleration":"breakout",
    "Chart Match Breakout":"breakout","Provisional quote breakout":"provisional",
    "Failed breakout reversal":"sweep","Liquidity sweep reversal":"sweep",
    "Liquidity sweep reclaim":"sweep","Liquidity sweep rejection":"sweep",
    "Failed breakout and liquidity trap":"sweep",
    "Range reversal":"range","Value area reversal":"range","VWAP mean reversion":"range",
    "Support/resistance bounce":"range","Overnight gap reversal":"reversal",
    "Gamma wall rejection":"reversal","CVD divergence reversal":"reversal",
    "Key Level Intelligence":"key_level","Key level rejection":"key_level",
    "Key level bounce":"key_level","SPY–QQQ relative strength":"relative",
}
REGIME={"Normal":"unknown","Uptrend":"trend","Downtrend":"trend","Trend":"trend",
        "Range":"range","Compression":"compression","Compressing":"compression",
        "Expansion":"expansion","Expanding":"expansion"}
def evaluate(trade, event):
    """One candidate and its immutable linked same-session observation.

    Existing realized P/L is attribution only. No estimate of skips as fills;
    labels are separate, not a new score or a recommendation to trade.
    """
    plan=mapping(trade.get("plan"));ctx=mapping(event.get("entry_context_v1"))
    ident=trade.get("id"); symbol=trade.get("symbol")
    side=number(plan.get("direction"))
    family=FAMILIES.get(plan.get("setup")) or FAMILIES.get(trade.get("track"))
    row=dict(version=VERSION,mode="SHADOW_ONLY",id=ident,symbol=symbol,session=trade.get("session"),
             family=family,state="unverified",variants={},closed_net=None)
    if (not ident or not family or ctx.get("version")!="entry-context.1" or ctx.get("state")!="observed"
            or ctx.get("symbol")!=symbol or ctx.get("session")!=trade.get("session")
            or ident not in (ctx.get("candidate_refs") or ()) or side not in (-1,1)):
        return row
    at,origin=instant(ctx.get("at")),instant(trade.get("origin"))
    bar=instant(ctx.get("minute_close"))
    signal=instant(plan.get("entry_bar"))
    # Original five-minute plans may have an earlier trigger; label these
    # unavailable rather than matching a later as-of snapshot by proximity.
    if not (at and origin and bar and signal==bar and bar<=at<=origin
            and 0<=(origin-at).total_seconds()<=60):
        return row
    row["state"]="evaluated"
    regime=REGIME.get(ctx.get("regime"),"unknown")
    m=mapping(ctx.get("movement"))
    direct=number(ctx.get("direction"))
    fit=None
    if family in ("trend","retest"):fit=regime in ("trend","expansion") and side==direct if regime!="unknown" and direct in (-1,1) else None
    elif family=="breakout":fit=regime in ("compression","expansion","trend") and m.get("released") is True if regime!="unknown" and type(m.get("released")) is bool else None
    elif family=="range":fit=regime=="range" if regime!="unknown" else None
    elif family=="sweep":fit=regime in ("range","expansion") if regime!="unknown" else None
    # Reversal-specific structure, key-level, relative-strength and provisional
    # hypotheses need their own frozen inputs. Do NOT pretend generic fit.
    def label(v):return "retain" if v is True else "deprioritize" if v is False else "unverified"
    entry,stop,target,spot=map(number,(plan.get("entry"),plan.get("stop"),plan.get("tp1"),ctx.get("price")))
    location=None
    if all(x is not None for x in (entry,stop,target,spot)) and side*(entry-stop)>0 and side*(spot-stop)>0:
        location=side*(spot-entry)<=.5*side*(entry-stop) and side*(target-spot)>=1.35*side*(spot-stop)
    # Flow diagnostics were evaluated relative to shared original direction.
    # They must not automatically serve as confirmation for the opposite side.
    flow=mapping(mapping(ctx.get("flow")).get("5m")).get("confirmation")
    f=True if flow=="confirmed" and direct==side else False if flow=="contrary" and direct==side else None
    if ctx.get("flow_opening_excluded") is not False:f=None
    cvd=mapping(ctx.get("cvd"))
    delta=number(cvd.get("delta"))
    participation=(side*delta>0 if cvd.get("quality")=="footprint" and delta not in (None,0)
                   and cvd.get("instrument")==symbol and family in ("trend","retest","breakout") else None)
    peer=mapping(ctx.get("peer"));change=number(peer.get("change_pct"))
    peer_fit=(side*change>0 if symbol=="SPX" and change not in (0,None)
              and str(peer.get("symbol","")).lstrip("/").startswith(("ES","MES"))
              and family in ("trend","retest","breakout") else None)
    # Record individual tests; never replace unknown with a negative or a vote.
    row["variants"]={"regime":label(fit),"location":label(location),"flow":label(f),
                     "footprint_participation":label(participation),"peer":label(peer_fit)}
    row["phase"]=regime
    row["sample"]="prospective" if str(row["session"])>DISCOVERY_END else "discovery"
    if trade.get("state")=="CLOSED" and trade.get("closed") and trade.get("opened"):
        fills=trade.get("fills") or []
        values=[number(x.get("pnl")) for x in fills if isinstance(x,dict)]
        if values and len(values)==len(fills) and all(x is not None for x in values):
            row["closed_net"]=round(sum(values),2)
    return row

def report(pairs):
    """No duplicate candidate rows or pooling discovery into prospective results."""
    seen=set(); cohorts=defaultdict(list);states=defaultdict(int)
    for pair in pairs:
        row=evaluate(pair["trade"],pair["event"])
        key=(row["symbol"],row["session"],row["id"])
        if key in seen:continue
        seen.add(key);states[row["state"]]+=1
        if row["state"]!="evaluated":continue
        for name,status in row["variants"].items():
            key=(row["sample"],row["symbol"],row["family"],name,status)
            cohorts[key].append(row)
    result=[]
    for key,rows in sorted(cohorts.items()):
        values=[r["closed_net"] for r in rows if r["closed_net"] is not None]
        win=sum(x for x in values if x>0);loss=-sum(x for x in values if x<0)
        result.append(dict(zip(("sample","symbol","family","variant","label"),key),
            candidates=len(rows),closed=len(values),sessions=len({r["session"] for r in rows}),
            net=round(sum(values),2) if values else None,
            profit_factor=round(win/loss,4) if loss else None,
            expectancy=round(sum(values)/len(values),2) if values else None))
    return dict(version=VERSION,mode="SHADOW_ONLY",discovery_cutoff=DISCOVERY_END,
                overlapping_books=True,states=dict(states),cohorts=result,
                note="Existing recorded fills only; not simulated alternative trades or an account return.")

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl",help="Local read-only export of exact trade/event pairs")
    args=parser.parse_args()
    with open(args.jsonl,encoding="utf-8") as source:
        print(json.dumps(report(json.loads(line) for line in source if line.strip()),allow_nan=False,indent=2))
