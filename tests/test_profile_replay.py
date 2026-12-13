import json
from datetime import timedelta

import pytest

from market_session import rth_bounds
from research import profile_replay as replay

DAY = "2026-11-27"  # Half day after Thanksgiving.
OPEN, CLOSE = rth_bounds(DAY)
M = timedelta(minutes=1)
SIGNAL = dict(setup="test", entry=100, tp1=102, stop=98, side=1)


def archive(tmp_path, symbol, starts, delays=None):
    path = tmp_path / f"{symbol}.csv"
    rows = ["symbol,time_utc,open,high,low,close,volume" + (",received_at" if delays else "")]
    for i, start in enumerate(starts):
        line = f"{symbol},{start.isoformat()},100,101,99,100,10"
        if delays:
            line += "," + (start + M + timedelta(seconds=delays[i])).isoformat()
        rows.append(line)
    path.write_text("\n".join(rows))
    return path


@pytest.mark.parametrize("side,high,low,expected", [
    (1, 102, 99, "tp1_first"), (1, 101, 98, "stop_first"),
    (-1, 101, 98, "tp1_first"), (-1, 102, 99, "stop_first"),
    (1, 103, 97, "ambiguous"), (1, 101, 99, "horizon"),
])
def test_forward_barriers(side, high, low, expected):
    signal = dict(SIGNAL, side=side, tp1=100+2*side, stop=100-2*side)
    assert replay._path({OPEN: dict(high=high, low=low)}, OPEN, CLOSE, signal, 1) == expected


def test_gaps_partial_minutes_and_truncation_are_not_scored_as_hits():
    quiet = dict(high=101, low=99)
    hit = dict(high=102, low=99)
    assert replay._path({OPEN: quiet}, OPEN, CLOSE, SIGNAL, 15) == "incomplete"
    assert replay._path({OPEN: quiet, OPEN+2*M: hit}, OPEN, CLOSE, SIGNAL, 15) == "gap"
    assert replay._path({OPEN: hit}, OPEN+timedelta(seconds=1), CLOSE, SIGNAL, 15) == "ambiguous"
    assert replay._path({CLOSE-M: quiet, CLOSE: hit}, CLOSE-M, CLOSE, SIGNAL, 15) == "session_end"


def test_only_known_rows_enter_both_engines_and_no_window_overlap(tmp_path, monkeypatch):
    path = archive(tmp_path, "SPY", [OPEN+i*M for i in range(6)], [0, 90, 0, 0, 0, 0])
    seen = []

    def context(known, day, asof, symbol, **kwargs):
        assert all(r["time_utc"] + M <= r["received_at"] <= asof for r in known)
        seen.append((asof, known))
        return dict(prior="frozen")

    def evaluate(known, day, asof, **kwargs):
        assert seen[-1] == (asof, known) and kwargs["prior"] == "frozen"
        return dict(signals=[SIGNAL, SIGNAL], regime="Mixed")

    monkeypatch.setattr(replay, "build_from_bars", context)
    monkeypatch.setattr(replay, "evaluate", evaluate)
    report = replay.replay(path, "SPY", horizon=3)
    assert [len(rows) for _, rows in seen] == [1, 2, 4, 5, 6]
    assert report["counts"] == {"evaluated": 5, "late": 1, "overlap": 8}
    assert report["opportunities"] == 2
    assert report["summary"]["setup"]["test"] == {"horizon": 1, "incomplete": 1}
    assert [r["at_et"][11:16] for r in report["events"]] == ["09:31", "09:34"]
    assert not report["assumed_close_receipt"]["cash"]


def test_spx_requires_listed_proxy_and_waits_for_receipt(tmp_path, monkeypatch):
    path = archive(tmp_path, "SPX", [OPEN, OPEN+M])
    es = archive(tmp_path, "ESZ26", [OPEN], [13])
    for opts in ({}, {"futures": es, "contract": "ES"}, {"futures": es, "contract": "MESZ26"}):
        with pytest.raises(ValueError):
            replay.replay(path, "SPX", **opts)
    now = OPEN + M + timedelta(seconds=13)

    def context(known, day, asof, symbol, *, futures_bars, contract):
        assert asof == now and contract == "ESZ26"
        assert len(known) == len(futures_bars) == 1
        assert futures_bars[0]["received_at"] == asof
        return {}

    monkeypatch.setattr(replay, "build_from_bars", context)
    report = replay.replay(path, "SPX", futures=es, contract="ESZ26")
    assert report["counts"] == {"unpaired": 1, "evaluated": 1}


def test_holiday_and_short_close_real_engines(tmp_path):
    path = archive(tmp_path, "QQQ", [OPEN-1440*M, OPEN, OPEN+M, CLOSE-M, CLOSE])
    report = replay.replay(path, "QQQ")
    assert report["coverage"] == {DAY: {"observed": 3, "expected": 210}}
    assert report["counts"]["evaluated"] == 2 and not report["opportunities"]
    assert report["assumed_close_receipt"]["cash"]
    assert "Cash paths only" in json.dumps(report)


def test_bad_archive_fails_closed(tmp_path):
    with pytest.raises(ValueError, match="Duplicate"):
        replay.replay(archive(tmp_path, "SPY", [OPEN, OPEN]), "SPY")
    with pytest.raises(ValueError, match="premature"):
        replay.replay(archive(tmp_path, "SPY", [OPEN], [-1]), "SPY")
    with pytest.raises(ValueError, match="SPY"):
        replay.replay(archive(tmp_path, "QQQ", [OPEN]), "SPY")


def test_walk_forward_real_profile_and_retest_unknown_future_then_cash_target(tmp_path):
    path = tmp_path / "SPY.csv"
    bars = ["99.4,99.8,99.1,99.5"] * 10 + ["99.5,101.2,99.4,101.1", "100,101.6,99.5,101.5"]
    lines = ["timestamp,open,high,low,close,volume"]
    lines.extend(f"{(OPEN+i*M).isoformat()},{bar},10" for i, bar in enumerate(bars))
    path.write_text("\n".join(lines))
    first, = replay.replay(path, "SPY")["events"]
    assert first["setup"] == "Breakout retest" and first["profile"] == "developing"
    assert first["outcome"] == "incomplete" and first["at_et"][11:16] == "09:42"
    lines.append(f"{(OPEN+12*M).isoformat()},101.5,106,101,104,80000")
    path.write_text("\n".join(lines))
    after, = replay.replay(path, "SPY")["events"]
    assert after == dict(first, outcome="tp1_first")
