"""Executor learning reports stay local, opt-in, and distinct from paper trade results."""
import json
import sqlite3
from datetime import datetime

import pytest

from backtest_lab.store import fetch
from execution_lab.executor_learning import KIND, learn, main
from research_journal import Journal


T = int(datetime.fromisoformat("2026-12-18T15:00:00+00:00").timestamp() * 1000)


def package(*rows):
    return {"schema": "qd-workflow-1", "version": "2.3.0", "rows": list(rows)}


def paper(**updates):
    return dict({"kind": "paper", "platform": "vanquish", "intent": "entry", "origin": T-7300,
                 "created": T, "sent": T+500, "arrival": T+540, "start": T+550,
                 "search": T+555, "quote": T+680, "match": T+686,
                 "outcome": "match", "failed": False}, **updates)


def save(tmp_path, payload):
    path = tmp_path / "reads.json"
    path.write_text(json.dumps(payload), encoding="utf8")
    return path


def test_opt_in_local_reports_and_duplicate_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("MONITOR_JOURNAL_DSN", "invalid")
    monkeypatch.setenv("MONITOR_JOURNAL_PATH", str(tmp_path / "unrelated.db"))
    db = tmp_path / "research.sqlite3"
    rows = [
        paper(),
        paper(intent="exit", origin=T-1800000, failed=True, outcome="mismatch", reason="contract"),
        {"kind": "demo", "platform": "local", "created": T, "outcome": "expired"},
        {"kind": "demo", "platform": "vanquish", "created": T, "outcome": "match"},
    ]
    path = save(tmp_path, package(*rows))
    result = learn(path)
    assert len(result["reports"]) == 3 and result["inserted"] == 0 and not db.exists()
    report = next(r for r in result["reports"] if r["kind"] == "paper")
    assert report["day"] == "2026-12-18" and report["rows"] == 2
    latency = report["latency_ms"]
    assert latency["paper_origin_to_open"]["n"] == 1
    assert latency["paper_origin_to_open"]["average"] == 7300
    assert latency["created_to_gateway"]["median"] == 500
    assert latency["gateway_to_arrival"]["maximum"] == 40
    assert latency["arrival_to_match"]["p95"] == 146
    assert latency["verified_to_confirmed"]["n"] == 0
    assert report["rates"]["match"] == {"n": 2, "rate": 0.5}
    assert report["rates"]["failed"] == {"n": 2, "rate": 0.5}
    assert "contract" in report["recommendation"].lower()
    assert learn(path, db)["inserted"] == 3
    assert learn(save(tmp_path, package(*reversed(rows))), db)["inserted"] == 0
    assert not (tmp_path / "unrelated.db").exists()
    stored = fetch(Journal(path=db, dsn="", initialize=False), KIND)
    assert len(stored) == 3
    assert all("origin" not in r["body"] and str(T) not in json.dumps(r) for r in stored)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("qd_lab_v1",)]


def test_unobserved_durations_and_skew_are_not_zero(tmp_path):
    row = paper(sent=T+900, match=None, outcome="expired", reason="expired",
                failed=None, origin=None, duplicates=2)
    r = learn(save(tmp_path, package(row)))["reports"][0]
    assert r["latency_ms"]["gateway_to_arrival"] == {"n": 0}
    assert r["negative_intervals"]["gateway_to_arrival"] == 1
    assert r["latency_ms"]["arrival_to_match"] == {"n": 0}
    assert r["latency_ms"]["paper_origin_to_open"] == {"n": 0}
    assert r["rates"]["match"] == {"n": 0, "rate": None}
    assert r["rates"]["recovery"] == {"n": 0, "rate": None}
    assert r["duplicates"] == 2


def test_unclaimed_arrival_kept_separate_and_day_is_eastern(tmp_path):
    after_midnight = int(datetime.fromisoformat("2026-12-19T01:14:00+00:00").timestamp() * 1000)
    observed = {"kind": "paper", "platform": None, "arrival": after_midnight}
    reports = learn(save(tmp_path, package(observed, paper())))["reports"]
    assert len(reports) == 2
    unassigned = next(x for x in reports if x["platform"] == "unassigned")
    assert unassigned["day"] == "2026-12-18"
    assert unassigned["outcomes"] == {"unobserved": 1}
    assert unassigned["rates"]["failed"] == {"n": 0, "rate": None}


def test_oversize_export_and_partial_unknown_values_are_rejected(tmp_path):
    path = save(tmp_path, package(paper()))
    path.write_bytes(b" " * 2_000_001)
    with pytest.raises(ValueError):
        learn(path)
    with pytest.raises(ValueError):
        learn(save(tmp_path, package({"kind": "demo", "platform": None})))


def test_selector_counts_and_distinct_days(tmp_path):
    rows = [paper(reason="selector", outcome="error", failed=True),
            paper(recovered=True), paper(created=T+86400000, reason="price")]
    reports = learn(save(tmp_path, package(*rows)))["reports"]
    assert len(reports) == 2
    r = next(x for x in reports if x["day"] == "2026-12-18")
    assert r["rates"]["recovery"] == {"n": 2, "rate": 0.5}
    assert "selector" in r["recommendation"].lower()


@pytest.mark.parametrize("bad", [
    {"kind": "anything"}, {"platform": "https://example.invalid"}, {"account": "PRIVATE_TEST"},
    {"sent": 1}, {"arrival": True}, {"verified": float("nan")}, {"start": "PRIVATE_TEST"},
    {"duplicate": 5}, {"duplicates": -1}, {"match": 12345.45}, {"recovered": 1},
    {"limit_price": 123.45}, {"reason": "PRIVATE_TEST"}, {"outcome": "filled"},
    {"failed": "false"}, {"key": "PRIVATE_TEST"}, {"intent": "unknown"},
])
def test_invalid_row_rejects_entire_batch_before_write(tmp_path, bad):
    source = save(tmp_path, package(paper(), paper(**bad)))
    db = tmp_path / "research.sqlite3"
    with pytest.raises(ValueError) as exc:
        learn(source, db)
    assert "PRIVATE_TEST" not in str(exc.value)
    assert not db.exists()


@pytest.mark.parametrize("raw", [
    '{}', '[]', 'null', '{bad', '{"schema":"wrong","schema":"qd-workflow-1","version":"2.3.0","rows":[]}',
    json.dumps(dict(package(), secret="PRIVATE_TEST")), json.dumps(dict(package(), version="2.0.0")),
    json.dumps(package({})), json.dumps(package(None)), json.dumps(package(*([{}]*5001))),
])
def test_envelope_validation(tmp_path, raw):
    path = tmp_path / "reads.json"
    path.write_text(raw, encoding="utf8")
    with pytest.raises(ValueError):
        learn(path)


def test_no_existing_unrelated_database_or_link(tmp_path):
    path = save(tmp_path, package(paper()))
    db = tmp_path / "foreign.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE anything(id INTEGER)")
    with pytest.raises(ValueError):
        learn(path, db)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == [("anything",)]
    alias = tmp_path / "alias.json"
    alias.symlink_to(path)
    with pytest.raises(ValueError):
        learn(alias)
    with pytest.raises(ValueError):
        learn(path, path)


def test_cli_redacts_input(tmp_path, capsys):
    path = save(tmp_path, package(paper(account="PRIVATE_TEST")))
    assert main([str(path)]) != 0
    output = capsys.readouterr()
    assert not output.out and "PRIVATE_TEST" not in output.err and str(path) not in output.err
    path = save(tmp_path, package(paper()))
    assert main([str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["reports"][0]["rows"] == 1


@pytest.mark.parametrize("version", ["2.3.1", "2.3.2"])
def test_widget_patch_exports_are_supported(tmp_path, version):
    report = learn(save(tmp_path, dict(package(paper()), version=version)))
    assert report["reports"][0]["rows"] == 1 and report["inserted"] == 0
