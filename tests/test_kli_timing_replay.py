from datetime import date, datetime, time, timedelta

import pytest

from research.kli_timing import Bar, ET, first_entry, opportunities, sessions


def test_clock_aligned_blocks_and_start_of_next_minute():
    candles = [Bar(100, 102, 99, 101, 4)] * 16
    # Reaction starts at 09:46 (minute 16). Earliest 5m block after onset is 09:50–09:55.
    assert first_entry("one_1m", candles, 16, 100, 1, "acceptance", True) == 1
    assert first_entry("one_3m", candles, 16, 100, 1, "acceptance", True) == 5
    assert first_entry("one_5m", candles, 16, 100, 1, "acceptance", True) == 9


def test_missing_open_or_future_bar_excludes_event_instead_of_imputing():
    day = date(2026, 11, 3)
    start = datetime.combine(day, time(9,30), ET)
    dt = timedelta(minutes=1)
    bars = {start+i*dt:Bar(101, 102, 100, 101, 5) for i in range(31)}
    bars[start+15*dt] = Bar(101, 103, 101, 102.5, 4)
    assert len(opportunities(day, bars, 2)) == 1
    assert not opportunities(day, {k:v for k,v in bars.items() if k != start}, 2)
    assert not opportunities(day, {k:v for k,v in bars.items() if k != start+20*dt}, 2)


def test_duplicate_timestamps_are_rejected(tmp_path):
    path = tmp_path / "bars.csv"
    row = "2026-11-03 14:30:00+00:00,100,101,99,100,4\n"
    path.write_text("timestamp,open,high,low,close,volume\n"+row+row)
    with pytest.raises(ValueError, match="Duplicate"):
        sessions(path)
