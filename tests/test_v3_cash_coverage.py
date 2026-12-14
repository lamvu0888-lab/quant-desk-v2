from datetime import datetime, timedelta
from unittest.mock import Mock

from research_journal import Journal
from test_cash_replay import history
from test_v3 import CLOSE, DAY, MINUTE, fake_records
from v3_daily import label_path_coverage, paper_daily
from v3_research import matured


def five_minute(report):
    return next(b for b in report["horizons"] if b["horizon"] == 5)


def test_switch_gap_and_archive_counts_use_separate_scopes_and_no_interpolation():
    rows = fake_records(7)
    rows[2]["payload"]["signal"]["source"] = "Schwab"
    assert not any(label["horizon"] == 5 for label in matured(rows))
    # A late decision at minute 25 needs bars closing at minutes 27..31.
    path = {datetime.fromisoformat(r["payload"]["signal"]["at"]): r["payload"]["ohlcv"]
            for r in rows[2:]}
    def counts(paths):
        return five_minute(label_path_coverage(rows, "SPY", str(DAY), paths))

    assert counts({"Schwab": path})["archive_only"] == 0
    assert counts({"Webull": path}) == dict(horizon=5, eligible=7, recorded=0,
                                              provider_switch_only=1, missing_scans=6, archive_only=1)
    rows[2]["payload"]["scope"] = "Different expiry"
    assert counts({"Webull": path})["provider_switch_only"] == 0
    path.pop(min(path))
    assert counts({"Webull": path})["archive_only"] == 0
    assert not any(label["horizon"] == 5 for label in matured(rows))


def test_early_close_limits_eligible_origins_and_excludes_preview():
    rows = fake_records(3)
    for i, row in enumerate(rows):
        end = CLOSE - (6-i)*MINUTE
        row["payload"]["signal"]["at"] = end.isoformat()
        row["origin"] = (end+timedelta(seconds=1)).isoformat()
    assert five_minute(label_path_coverage(rows,"SPY",str(DAY),{}))["eligible"] == 1
    rows[0]["payload"]["signal"]["preview"] = True
    assert five_minute(label_path_coverage(rows,"SPY",str(DAY),{}))["eligible"] == 0


def test_backfill_received_during_report_isolated_from_actual_labels(monkeypatch,tmp_path):
    import v3_daily
    monkeypatch.setenv("QD_V3_OPENAI","false")
    monkeypatch.setenv("QD_V3_ML","true")
    tick = CLOSE + 15*MINUTE
    arrived = tick + timedelta(seconds=6)
    clock = Mock()
    clock.now.return_value = arrived + timedelta(seconds=1)
    monkeypatch.setattr(v3_daily,"datetime",clock)
    journal = Journal(tmp_path/"review.sqlite", dsn="")
    for row in fake_records(7):
        journal.insert(row["id"],"SPY","v3_scan",str(DAY),datetime.fromisoformat(row["origin"]),row["payload"])
    archive = history("Webull")["payload"]
    archive["received_at"] = arrived.isoformat()
    journal.insert("history","SPY","paper_cash_history",str(DAY),arrived,archive)
    paper_daily(journal,tick,permissions={"history":["SPY"],"ml":["SPY"]},webull=Mock())
    saved = journal.records("DESK","v3_report",scope=str(DAY))[0]
    report = saved["payload"]["SPY"]
    assert datetime.fromisoformat(saved["origin"]) >= arrived
    assert five_minute(report)["origins"] == 1
    counts = five_minute(report["label_path_coverage"])
    assert (counts["recorded"],counts["archive_only"]) == (1,6)
    assert not journal.records("DESK","v3_training")
