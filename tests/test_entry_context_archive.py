from datetime import datetime, timedelta, timezone
from copy import deepcopy
from pathlib import Path
import json
import unittest

from entry_context_archive import attach, capture

NOW=datetime(2026,12,29,16,0,4,tzinfo=timezone.utc)
BAR=NOW.replace(second=0)
OPEN=NOW.replace(hour=14,minute=30,second=0)
def fixture():
    plan=dict(symbol="SPX",session="2026-12-29",source="Schwab",detected=NOW.isoformat(),
              scope="2026-12-29",expiry="2026-12-29",price=7395.,vwap=7400.,
              regime="Compression",direction=-1,quote_at=BAR.isoformat(),gex=100000.,
              price_context_ready=True,volume_ratio=1.5, movement={"released":True,"accelerating":True},
              feed_timing=dict(quote_ready=True,minute_at=BAR.isoformat(),dealer_state="Verified",
                               dealer_model_at=BAR.isoformat(),dealer_received_at=NOW.isoformat()),
              flow_diagnostics={"5m":dict(source="Tradytics",symbol="SPX",status="fresh",
                               expected_close=BAR.isoformat(),price_close=BAR.isoformat(),
                               latest_close=BAR.isoformat(),received_at=NOW.isoformat(),confirmation="confirmed")},
              cvd_proxy=dict(symbol="/ESH27",close=BAR.isoformat(),quality="footprint",delta=-10))
    payload=dict(phase="evaluated",scan_grants=["paper"],cash=[dict(source="Schwab",
                quote_state="READY",candle_state="READY",quote=BAR.isoformat(),candle=BAR.isoformat(),
                quote_received_at=NOW.isoformat(),bar_received_at=NOW.isoformat())],
                refs={"original":"entry:SPX:one"},rotation={"rows":{"foo":{"ref":"rotation:SPX:two"}}})
    model=dict(symbol="SPX",expiry="2026-12-29",total=100000.,time=BAR.isoformat(),
               model_version="2.8.6",unit="usd_per_1pct_move")
    return plan,payload,model

def get(plan,payload,model,**kw):
    return capture("SPX",NOW,plan,payload,model=model,session_open=kw.get("session_open",OPEN))

class Tests(unittest.TestCase):
    def test_snapshot_and_links(self):
        p,s,m=fixture(); before=deepcopy((p,s,m))
        out=get(p,s,m); self.assertEqual(out["gamma"]["model_version"],"2.8.6")
        self.assertEqual(out["gamma"]["unit"],"usd_per_1pct_move")
        self.assertEqual(out["flow"]["5m"]["confirmation"],"confirmed")
        self.assertEqual(out["cvd"]["instrument"],"/ESH27")
        out=attach(s,out)
        self.assertEqual(out["entry_context_v1"]["candidate_refs"],["entry:SPX:one","rotation:SPX:two"])
        self.assertEqual((p,s,m),before)
        self.assertLess(len(json.dumps(out["entry_context_v1"],allow_nan=False)),2500)

    def test_wrong_and_stale_gamma(self):
        for key,value in [("symbol","QQQ"),("expiry","2026-12-30"),("time",(NOW+timedelta(seconds=1)).isoformat()),
                          ("total",float("nan")),("comparable",False),("unit","wrong")]:
            p,s,m=fixture();m[key]=value
            self.assertNotIn("gamma",get(p,s,m),key)
        p,s,m=fixture();p["feed_timing"]["dealer_received_at"]=(NOW+timedelta(seconds=1)).isoformat()
        self.assertNotIn("gamma",get(p,s,m))

    def test_missing_and_opening_flow(self):
        p,s,m=fixture()
        self.assertEqual(get(p,s,m,session_open=BAR)["flow"],{})
        self.assertEqual(get(p,s,m,session_open=None)["flow"],{})
        p["flow_diagnostics"]["5m"]["latest_close"]=(BAR-timedelta(minutes=5)).isoformat()
        self.assertEqual(get(p,s,m)["flow"],{})

    def test_cash_and_future_receipt_fail_closed(self):
        for key,value in [("quote_state","STALE"),("quote_received_at",(NOW+timedelta(seconds=1)).isoformat()),
                          ("bar_received_at",None),("candle",(BAR-timedelta(minutes=1)).isoformat())]:
            p,s,m=fixture();s["cash"][0][key]=value
            self.assertEqual(get(p,s,m)["state"],"cash_unverified")
        p,s,m=fixture();p["quote_at"]=(BAR-timedelta(minutes=1)).isoformat()
        self.assertEqual(get(p,s,m)["state"],"cash_unverified")
        p,s,m=fixture();p["cvd_proxy"]["close"]=(BAR+timedelta(minutes=1)).isoformat()
        self.assertNotIn("cvd",get(p,s,m))

    def test_no_demo_or_permission(self):
        p,s,m=fixture();p["demo"]=True
        self.assertIsNone(get(p,s,m))
        p,s,m=fixture();s["scan_grants"]=[]
        self.assertIsNone(get(p,s,m))
        p,s,m=fixture();p["symbol"]="SPY"
        self.assertIsNone(get(p,s,m))
        p,s,m=fixture();p["detected"]=(NOW+timedelta(seconds=1)).isoformat()
        self.assertIsNone(get(p,s,m))

    def test_no_raw_diagnostics(self):
        p,s,m=fixture();p["movement"]["reason"]="private data";m["model_version"]="https://secret"
        p["volume_ratio"]=float("inf");p["regime"]="private data"
        result=get(p,s,m)
        self.assertIsNone(result["gamma"]["model_version"])
        self.assertIsNone(result["regime"])
        self.assertNotIn("private data",json.dumps(result,allow_nan=False))
        self.assertNotIn("secret",json.dumps(result,allow_nan=False))
