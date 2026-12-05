from datetime import datetime, timezone, timedelta
from research_journal import Journal
from recorder_shadow import observation


def test_shadow_asof(tmp_path, monkeypatch):
    t = datetime(2026, 12, 4, 15, tzinfo=timezone.utc)
    repo = Journal(path=tmp_path / "journal.db", dsn="")

    def add(id, offset):
        seen = t + timedelta(seconds=offset)
        repo.insert(
            id,
            "SPX",
            "schwab_recorder_shadow",
            "2026-12-04",
            seen,
            dict(
                symbol="SPX",
                mode="estimated",
                source="/ES",
                contract="/ESZ26",
                last_trade=seen.timestamp(),
                available=True,
                value=offset,
            ),
        )

    add("current", -2)
    add("future", 4)
    assert observation(repo, "SPX", t) is None
    monkeypatch.setenv("QD_RECORDER_RESEARCH", "1")
    assert observation(repo, "SPX", t)["value"] == -2
    assert observation(repo, "SPX", t + timedelta(seconds=20)) is None
    assert observation(repo, "QQQ", t) is None
