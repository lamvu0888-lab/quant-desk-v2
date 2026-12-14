from datetime import datetime, timedelta, timezone

from kli_review import compare_features, review

AT = datetime(2026, 11, 3, 16, tzinfo=timezone.utc)
SESSION = "2026-11-03"


def scan(i, *, source="Schwab"):
    at = AT + timedelta(minutes=i)
    now = at + timedelta(seconds=15)
    return {"origin":now.isoformat(), "payload":{"bar_at":at.isoformat(), "source":source,"symbol":"SPX",
            "scope":"0DTE", "session":SESSION, "original_status":"WAIT", "status":"ENTER LONG",
            "ohlcv":{"open":100, "high":102, "low":99, "close":101},"direction":1,"price":101,
            "tp1":102,"stop":99,"zone":{"low":99,"high":100,"families":["structure"]},
            "evidence":{"flow":10},"score":65}}


def test_first_bar_after_receipt_exact_matched_origins_and_ambiguous_geometry():
    rows = [scan(i) for i in range(7)]
    abc = [{"origin":rows[0]["origin"], "payload":{"source":"Schwab","entry_bar":AT.isoformat(),
            "option_scope":"0DTE","evaluated_at":rows[0]["origin"],"status":"PAPER CANDIDATE","leg":"B"}}]
    block, labels = review(rows,abc,"SPX",SESSION)
    assert block["tp1_vs_stop"] == {"ambiguous":1} and len(labels)==1
    assert block["paired_underlying"]["Original"]["paired_scans"] == 1
    assert block["paired_underlying"]["ABC"]["ABC_mean_bp_per_origin"] == -100
    assert block["missing"]["incomplete_future_minutes"] == 6
    abc[0]["payload"]["evaluated_at"] = (AT+timedelta(minutes=3)).isoformat()
    assert "ABC" not in review(rows,abc,"SPX",SESSION)[0]["paired_underlying"]
    rows[3]["payload"]["source"] = "Webull"
    assert not review(rows,abc,"SPX",SESSION)[1]


def test_ablation_excludes_current_session_and_gates_small_samples():
    sample = {"session":SESSION,"features":{"a":1.,"b":2.},"y":1}
    assert compare_features([sample]*300,[sample])["training_rows"] == 0
    prior = [{"session":f"2026-10-{d:02}", "features":{"a":float(i%2),"b":float(i%3)},"y":i%2}
             for d in range(1,14) for i in range(10)]
    report=compare_features(prior,[sample])
    assert report["promotion"] is False and report["full_brier"] < report["brier_without_group"]["a"]


def test_after_close_archive_comparator_preserves_live_report_and_labels():
    rows = [scan(i) for i in range(7)]
    baseline, labels = review(rows, [], "SPX", SESSION)
    # Five complete minute closes after the next boundary are required.
    paths = {"Schwab": {AT+timedelta(minutes=i): rows[0]["payload"]["ohlcv"] for i in range(2, 8)}}
    report, same = review(rows, [], "SPX", SESSION, cash_paths=paths)
    assert report.pop("cash_history_coverage") == {
        "horizon_minutes":5, "origins":7, "providers":["Schwab"], "scan_complete":1,
        "archive_complete":2, "archive_only":1, "neither":5, "label_only":True, "promotion":False}
    assert report == baseline and same == labels
    # An archive for a different provider cannot create a matching path.
    rows[1]["payload"]["source"] = "Webull"
    report, _ = review(rows, [], "SPX", SESSION, cash_paths=paths)
    assert report["cash_history_coverage"]["archive_only"] == 0
    assert report["cash_history_coverage"]["archive_complete"] == 1
