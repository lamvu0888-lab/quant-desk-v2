import pytest
from backtest_lab.archive import write, read
from backtest_lab.operator import compare_runs


def test_point_in_time_archive(tmp_path):
    pytest.importorskip("duckdb")
    day = "2026-12-16"
    key = (tmp_path, "gamma", "SPY", day)
    p = dict(
        time=day + "T14:31:00Z", received=day + "T14:32:00Z", source="model", symbol="SPY", session=day, total=1
    )
    first = write(*key, [p, p])
    assert write(*key, [p]) == first
    assert read(*key, p["time"]) == []
    write(*key, [p, dict(p, total=2, received=day + "T14:33:00Z")])
    assert read(*key, p["received"]) == [p]
    with pytest.raises(ValueError):
        write(*key, [dict(p, api_key="invalid")])


def test_compare_insufficient_identity():
    p = dict(symbol="SPY", entry="2026-12-16", strategy="A", version="1", contract="X", side=1)
    assert len(list(compare_runs([p], [p], [p]))) == 3
    p["entry"] = "2026-12-16T14:31:00Z"
    assert list(compare_runs([p], [p], [p]))[0]["reason"] == "Matched entry only"
