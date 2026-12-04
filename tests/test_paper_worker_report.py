from datetime import datetime, timezone
import sqlite3

from paper_scan_health import save, summary
from paper_worker_report import main, report
from research_journal import Journal


def test_report_reads_existing_schema_and_distinguishes_unscanned_symbol(tmp_path):
    path = tmp_path / "paper.sqlite"
    journal = Journal(path=path, dsn="")
    now = datetime(2026, 12, 4, 16, tzinfo=timezone.utc)
    save(journal, [("SPX", now, summary("no_prices"))])
    statements = []

    def readonly():
        db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
        db.set_trace_callback(statements.append)
        return db

    result = report(readonly, ("SPX", "QQQ"), now)
    assert result["checked_at_et"] == "2026-12-04T11:00:00-05:00"
    assert result["tickers"]["SPX"]["families"]["original"]["phase"] == "data not ready"
    assert result["tickers"]["QQQ"]["families"]["original"]["phase"] == "not scanned"
    assert result["tickers"]["QQQ"]["abc"]["state"] == "job table unavailable"
    assert all(q.split()[0] in {"SELECT", "PRAGMA", "BEGIN"} for q in statements)


def test_cli_requires_shared_database(monkeypatch, capsys):
    monkeypatch.delenv("MONITOR_JOURNAL_DSN", raising=False)
    assert main() == 2
    assert not capsys.readouterr().out
