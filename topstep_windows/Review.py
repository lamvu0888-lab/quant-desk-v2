"""Validate saved offline lifecycle evidence or summarize read-only results, no network."""
from pathlib import Path
import sys,json
ROOT=Path(__file__).resolve().parent
def main():
    candidates=sorted((ROOT/"evidence").glob("*/Summary.json")) if (ROOT/"evidence").exists() else []
    if not candidates:raise SystemExit("No evidence; run tests first")
    for p in candidates:
        data=json.loads(p.read_text(encoding="utf-8"))
        if data.get("mode")=="OFFLINE_MOCK":
            assert data["status"]=="PASS" and data["accuracy"]=={"matching":8,"total_expected":8}
            assert data["actual_orders"]==data["actual_api_requests"]==0
            for x in data["cases"]:
                assert x["passed"] and json.loads((p.parent/f"case-{x['case']}.json").read_text(encoding="utf-8"))==x
        else:assert data.get("order_requests")==0
        print(p.parent.name, data.get("mode"),data.get("status"))
    print("Review finished; return sanitized Summary.json files only. Preserve private SQLite files locally.")
if __name__=="__main__":main()
