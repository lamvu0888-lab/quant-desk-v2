"""Virtual end-of-day sensitivity study. Never an entitlement or an order route."""
from random import Random
from .engine import SPEC, STRATEGIES
from .worker import KIND

# Target, trailing loss, soft daily stop, minimum days, best day fraction, source
PROFILES = {
    "Apex · EOD Evaluation": (3000,2000,1000,1,None,"https://apextraderfunding.com/help-center/eod-accounts/eod-evaluations/"),
    "Tradeify · Growth": (3000,2000,1250,1,None,"https://help.tradeify.co/en/articles/10495915-growth-evaluation-accounts"),
    "Take Profit Trader · Classic Test": (3000,2000,None,3,.5,"https://takeprofittraderhelp.zendesk.com/hc/en-us/articles/40866438124957-Classic-Plan-Overview-Specifications"),
    "Custom": (3000,2000,None,1,None,None)
}


def simulate(days, target, loss, daily, minimum, share):
    net = high = best = 0
    active = 0
    for i,trades in enumerate(days,1):
        total = 0
        if trades:
            active += 1
        for x in trades:
            total += x
            net += x
            if net <= high-loss:
                return "drawdown", i, net, high-loss
            if daily and total <= -daily:
                break
        high=max(high,net)
        best=max(best,total)
        if net>=target and active>=minimum and (not share or best<share*net):
            return "target",i,net,high-loss
    return "incomplete",len(days),net,high-loss


def bootstrap(days, rules, runs=1000):
    if len(days)<60 or sum(map(len,days))<100:
        return None
    rng=Random(12018)
    counts=dict(target=0,drawdown=0,incomplete=0)
    durations=[]
    for _ in range(runs):
        path=[]
        for _ in range(4):
            start=rng.randrange(len(days)-4)
            path.extend(days[start:start+5])
        outcome,n,*_=simulate(path,*rules)
        counts[outcome]+=1
        if outcome=="target":
            durations.append(n)
    return {"Paths":runs,**{k+" %":round(v*100/runs,1) for k,v in counts.items()},
            "Mean sessions to target":round(sum(durations)/len(durations),1) if durations else None}


def panel(j):
    import streamlit as st
    st.warning("Virtual evaluation only · External trading disabled for every account.")
    name=st.selectbox("Evaluation profile",list(PROFILES))
    target,loss,daily,minimum,share,url=PROFILES[name]
    start=50000
    if url:
        st.markdown(f"[Published parameters]({url}) · Reviewed Dec 18, 2026 · Partial $50,000 evaluation model · Account eligibility unverified")
    else:
        start=st.number_input("Virtual starting balance",1000,1000000,50000)
        target=st.number_input("Profit objective",1,1000000,3000)
        loss=st.number_input("Trailing loss",1,1000000,2000)
        daily=st.number_input("Daily pause (0 disables)",0,1000000,0)
        minimum=st.number_input("Minimum trading days",1,100,1)
        share=st.number_input("Best day cap % (0 disables)",0,100,0)/100
    a,b,c=st.columns(3)
    a.metric("Target",f"${target:,}")
    b.metric("Trailing loss",f"${loss:,}")
    c.metric("Daily pause",f"${daily:,}" if daily else "None")
    st.caption(f"Minimum active days {minimum} · Best day cap {share:.0%}" if share else f"Minimum active days {minimum} · No consistency filter")
    st.caption("Closed trades only. The high-water mark moves at session end. Intraday equity, threshold caps, access deadlines, news, payouts and scaling are not modeled. Results cannot establish a firm pass.")
    root=st.radio("Instrument",list(SPEC),horizontal=True)
    strategy=st.selectbox("Independent paper book",STRATEGIES)
    data=j.records(root,KIND,limit=365) if j else []
    days=[]
    for row in reversed(data):
        s=row["payload"]
        if s["status"]=="closed" and s.get("replay",{}) and s["replay"]["status"]=="complete" and not s["positions"]:
            days.append([t["pnl"] for t in s["trades"][strategy]])
    if not days:
        st.info("Awaiting completed paper sessions with complete bars and reconciled positions.")
        return
    rules=target,loss,daily,minimum,share
    state,n,net,floor=simulate(days,*rules)
    st.write(f"{state.title()} · {n} sessions · Balance ${start+net:,.2f} · Remaining buffer ${net-floor:,.2f}")
    result=bootstrap(days,rules)
    if result:
        st.caption("20-session scenario · resampled five-session blocks · historical sensitivity only")
        st.dataframe([result],hide_index=True)
    else:
        st.info("Block bootstrap withheld until 60 completed sessions and 100 closed trades in this book.")
