"""Descriptive paper outcomes. Historical and prospective cohorts are never pooled."""
from collections import defaultdict
from statistics import mean
from datetime import timedelta
from terminal_data import time_or_none


def replay_premium_baseline(trade, tape, fee=.65):
    """Research only. Matched-series quote replay; gaps or incomplete fills censor the pair."""
    if not trade.get("opened") or not trade.get("qty") or not trade["plan"].get("structural_risk"):
        return None
    plan, entry, remaining = trade["plan"], trade["entry_ask"], trade["qty"]
    previous = time_or_none(trade["opened"])
    deadline = time_or_none(trade["deadline"])
    fills, took_partial, pending = [], False, None
    for q in tape:
        at, spot_at = time_or_none(q["at"]), time_or_none(q["spot_at"])
        if at <= previous or spot_at < time_or_none(trade["opened"]):
            continue
        if at-previous > timedelta(seconds=90):
            return None
        previous = at
        side, spot, bid = plan["direction"], q["spot"], q["bid"]
        if pending is None:
            if bid <= .80*entry:
                pending = "20% PREMIUM STOP"
            elif side*(spot-plan["stop"]) <= 0:
                pending = "STOP"
            elif plan.get("tp2") is not None and side*(spot-plan["tp2"]) >= 0:
                pending = "TP2"
            elif at >= deadline:
                pending = "TIME LIMIT"
        partial = not pending and not took_partial and side*(spot-plan["tp1"]) >= 0
        if not pending and not partial:
            continue
        qty = min(remaining, 1 if partial else remaining, 1 if q.get("size") is None else int(q["size"]))
        if qty <= 0:
            continue
        fills.append(dict(at=q["at"],qty=qty,bid=bid,pnl=qty*((bid-entry)*trade.get("multiplier",100)-2*fee),reason=pending or "TP1"))
        remaining -= qty
        took_partial |= partial
        if not remaining:
            return dict(trade, fills=fills,track="Matched premium baseline",state="CLOSED",
                        mae_per_contract=None,mfe_per_contract=None)
    return None


def summarize(trades, group_by="strategy", slippage=.01):
    grouped = defaultdict(list)
    for t in trades:
        if t.get("state") != "CLOSED" or not t.get("fills") or t.get("plan", {}).get("demo"):
            continue
        plan = t["plan"]
        cohort = ("Premium baseline replay" if t.get("track")=="Matched premium baseline" else
                  "Adaptive" if plan.get("structural_risk") else "Historical paper (prior rules)")
        key = {"strategy":plan.get("setup"), "ticker":t["symbol"], "DTE":t.get("dte"),
               "regime":plan.get("regime"), "entry score":plan.get("score"),
               "confirmation":plan.get("confirmation_mode") or t.get("track"),
               "stop method":"Structural" if plan.get("structural_risk") else "Prior rules",
               "contract selection":(plan.get("contract_recommendation") or {}).get("mode")}.get(group_by)
        grouped[cohort, t.get("track","Standard"), t["symbol"], str(key)].append(t)
    rows = []
    for (cohort,track,symbol,key), trades in sorted(grouped.items()):
        pnl, excursions, adverse, surrendered, early = [], [], [], [], 0
        fills = []
        for t in trades:
            net = sum(f["pnl"] - 2*slippage*t.get("multiplier",100)*f["qty"] for f in t["fills"])
            pnl.append(net)
            fills.extend((f["at"], f["pnl"]-2*slippage*t.get("multiplier",100)*f["qty"]) for f in t["fills"])
            if t.get("mfe_per_contract") is not None:
                excursions.append(t["mfe_per_contract"])
                surrendered.append(max(0.,t["mfe_per_contract"]*t["qty"]-net))
            if t.get("mae_per_contract") is not None:
                adverse.append(t["mae_per_contract"])
            early += t["fills"][0]["reason"] in ("STOP","STRUCTURAL STOP HIT","20% PREMIUM STOP","30% PREMIUM STOP")
        equity = peak = drawdown = 0.
        for _, value in sorted(fills):
            equity += value
            peak = max(peak,equity)
            drawdown = max(drawdown,peak-equity)
        wins, losses = [x for x in pnl if x>0], [x for x in pnl if x<0]
        rows.append({"Policy":cohort,"Paper book":track,"ticker":symbol,group_by:key,"Closed":len(pnl),"Net $":sum(pnl),
                     "Win %":100*len(wins)/len(pnl),"EV $/trade":mean(pnl),"Max realized drawdown $":drawdown,
                     "Profit factor":sum(wins)/-sum(losses) if losses else None,
                     "Average win $":mean(wins) if wins else None,"Average loss $":mean(losses) if losses else None,
                     "Stop before TP1":early,"Mean MFE $/contract":mean(excursions) if excursions else None,
                     "Mean MAE $/contract":mean(adverse) if adverse else None,
                     "Mean peak potential less realized $":mean(surrendered) if surrendered else None})
    return rows
