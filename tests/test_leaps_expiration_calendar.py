"""Verify that long-dated option validation still respects the exchange calendar."""
from datetime import date, datetime, timedelta, timezone

import pytest

from market_session import ET, calendar, rth_bounds
from v3_options import contract_spec


def test_long_dated_option_calendar():
    # Validate through the full 850-day horizon, including the next roll on a holiday.
    horizon = datetime.now(timezone.utc).date() + timedelta(days=850)
    assert calendar().last_session.date() >= horizon
    session = calendar().date_to_session(str(horizon), direction="previous").date()
    row = dict(contract=f"SPY{session:%y%m%d}C00700000", type="call", strike=700, expiry=str(session))
    assert contract_spec(row, "SPY").expires.astimezone(ET).date() == session
    saturday = session - timedelta(days=(session.weekday()-5) % 7)
    with pytest.raises(ValueError, match="exchange session"):
        contract_spec(dict(row, expiry=str(saturday),contract=f"SPY{saturday:%y%m%d}C00700000"), "SPY")


def test_recent_sessions_keep_holidays_and_shortened_hours():
    assert rth_bounds(date(2026, 12, 25)) is None
    assert rth_bounds(date(2026, 12, 24))[1].astimezone(ET).hour == 13
