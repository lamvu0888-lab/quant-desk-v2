"""Bounded snapshot reader. No imports of numerical code, providers, journals or workers."""
from datetime import datetime, timezone
import json
from math import isfinite
from . import LIMIT, SCHEMA, SYMBOLS


def parse(raw):
    if len(raw)>LIMIT:
        raise ValueError("size limit")
    doc = json.loads(raw)
    if doc["schema"]!=SCHEMA or doc["mode"]!="SHADOW" or not set(doc["symbols"])<=set(SYMBOLS):
        raise ValueError("invalid snapshot")
    if len(doc["books"])>500 or not datetime.fromisoformat(doc["generated"]).tzinfo:
        raise ValueError("invalid metadata")
    def check(obj,level=0):
        if level>10:
            raise ValueError("nesting")
        if isinstance(obj,dict):
            if len(obj)>128 or any(len(k)>100 for k in obj):
                raise ValueError("map size")
            for v in obj.values():
                check(v,level+1)
        elif isinstance(obj,list):
            if len(obj)>500:
                raise ValueError("row count")
            for v in obj:
                check(v,level+1)
        elif isinstance(obj,str) and len(obj)>200 or isinstance(obj,float) and not isfinite(obj):
            raise ValueError("invalid value")
    check(doc)
    return doc


def render(st):
    st.subheader("Market prediction")
    st.caption("SHADOW · Historical research only · No order eligibility or paper strategy changes")
    file = st.file_uploader("Open a private Quant Desk research snapshot",type=["json"],
                            key="qd_intel_upload",max_upload_size=1)
    if not file:
        st.info("No snapshot loaded. Run the separate research worker on completed sessions. The viewer reads the selected file in memory.")
        st.code("python -m qd_intel --sqlite ARCHIVE --days YYYY-MM-DD --out review.json")
        return
    try:
        show(st,parse(file.getvalue()))
    except (ValueError,TypeError,KeyError,AttributeError,IndexError,RecursionError,OverflowError):
        st.warning("Unsupported or malformed research snapshot. Use an unmodified report up to 512 KiB.")


def show(st,doc):
    st.text(str(doc["source"])+" | Generated "+doc["generated"])
    symbols = [s for s in SYMBOLS if s in doc["symbols"] or any(b["symbol"]==s for b in doc["books"])]
    if not symbols:
        st.info("No eligible records.")
        return
    symbol = st.selectbox("Instrument",symbols,key="qd_intel_symbol")
    detail = doc["symbols"].get(symbol)
    if detail:
        data = detail["latest"]
        st.text(data["day"]+" | "+data["source"]+" | "+data["status"])
        st.caption("Completed cash-session minutes · gaps reset the state filter · no live quote")
        cols = st.columns(3)
        cols[0].metric("Bars",f'{data["count"]} / {data["expected"]}')
        cols[1].metric("Contiguous",data.get("contiguous",0))
        cols[2].metric("Rejected",data["rejected"])
        if data.get("asof"):
            st.text("Last bar UTC "+data["asof"])
        for clue in data.get("notes",[]):
            st.text(clue)
        model = data.get("regime") or {}
        if model:
            st.markdown("**Filtered regime**")
            left,right = st.columns(2)
            left.metric("Most likely state",model["state"])
            right.metric("Recent change mass",f'{model["change_mass"]:.1%}')
            st.caption("Fixed model assumptions. State weights and change mass are experimental, not crash odds.")
            st.dataframe([{"State":k,"Filtered %":round(v*100,2),"Next step %":round(100*model["next_state"][k],2)}
                          for k,v in model["filtered"].items()],hide_index=True,width="stretch")
        else:
            st.info("Regime unavailable. At least 31 contiguous one-minute bars required.")
        st.markdown("**Volatility comparison**")
        st.caption("15-minute volatility in basis points at the last bar. Excludes overnight gaps. No extrapolation to the next open.")
        st.table([{"Model":k,"Basis points":round(v,2)} for k,v in data.get("volatility",{}).items()] or
                 [{"Model":"Insufficient continuous history","Basis points":None}])
        st.markdown("**Historical directional forecasts**")
        st.caption("Held-out sessions only. Lower Brier scores indicate smaller probability errors. Overlapping windows share evidence.")
        rows = []
        for f in detail["forecasts"]:
            score = f.get("brier",{})
            rows.append({"Horizon":f["horizon"],"Sessions":f["sessions"],"Test windows":f.get("test_rows"),
                         "Result":f["status"],"Baseline":score.get("base"),"Ensemble":score.get("ensemble")})
        st.dataframe(rows,hide_index=True,width="stretch")
        fitted = [f for f in detail["forecasts"] if "last_down_range_up" in f]
        if fitted:
            st.caption("Final historical test window for each horizon. Dates can differ. Quantiles are log returns in basis points.")
            values = []
            for f in fitted:
                down,flat,up = f["last_down_range_up"]
                lo,med,hi = f["regression_quantiles_bp"] or f["last_quantiles_bp"]
                values.append({"Horizon":f["horizon"],"As of UTC":datetime.fromtimestamp(f["last_test_utc"],timezone.utc).isoformat(),
                               "Down %":round(100*down,1),"Range %":round(100*flat,1),"Up %":round(100*up,1),
                               "P10":round(lo,1),"P50":round(med,1),"P90":round(hi,1)})
            st.dataframe(values,hide_index=True,width="stretch")
        with st.expander("Validation, return quantiles and closing momentum"):
            st.json({"opening":detail["opening"],"historical_tests":detail["forecasts"]})
        for name,key in (("Liquidity and order flow","book"),("Exhaustion and recovery","recovery"),
                         ("Macro, breadth, positioning and option tails","context")):
            with st.expander(name):
                if data.get(key):
                    st.json(data[key])
                else:
                    st.caption("No eligible input at this cutoff. Missing observations carry no directional vote.")
    books = [b for b in doc["books"] if b["symbol"]==symbol]
    if books:
        st.markdown("**Strategy outcomes**")
        st.caption("Variants overlap. Read each row independently. Reported R is a risk multiple, not option P/L. Blank PF indicates no recorded loss.")
        st.dataframe(books,hide_index=True,width="stretch")
    elif not detail:
        st.info("No eligible strategy outcomes.")
