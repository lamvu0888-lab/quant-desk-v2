"""One directional warning per session and side, scored against completed cash bars.

Price replay only. The minute close is the earliest assumed observation time.
An event can precede warmup. Alert statistics use only bars *after* the alert.
"""
from market_session import ET, rth_bounds
from terminal_data import time_or_none
from warning_engine import MINUTE, WARMUP, replay

# Intraday research labels in percent. The first value is the existing
# benchmark. Neither price scoring nor the separate daily study reads these.
EVENT_MOVES = (2.0, 1.75, 1.5)


def _clock(stamp):
    return stamp.astimezone(ET).strftime("%H:%M") if stamp else None


def timeline(bars, session):
    """Compact display series for complete or still-developing sessions."""
    keys = ("price", "crash", "rally", "reversal", "expansion", "pattern")
    return [dict(time=_clock(time_or_none(point["through"])), **{k: point[k] for k in keys})
            for point in replay(bars, session)]


def _event(rows, direction, move_pct):
    # Compare the current close to a reference known before this candle.
    # A wick that first establishes an extreme cannot trigger its own event.
    anchor = float(rows[0]["open"])
    for count, row in enumerate(rows, start=1):
        if direction*(float(row["close"])/anchor-1) >= move_pct/100-1e-12:
            return count
        anchor = (min(anchor, float(row["low"])) if direction > 0
                  else max(anchor, float(row["high"])))
    return None


def _side(rows, prices, opened, direction, threshold, persistent, move_pct):
    side = "Rally" if direction > 0 else "Crash"
    scores = [p[side.lower()] for p in prices]
    # Indices are counts of completed minutes since the session open.
    active = [value >= threshold for value in scores]
    alert = next((i+WARMUP for i, high in enumerate(active)
                  if high and (not persistent or any(active[max(0, i-2):i]))), None)
    event = _event(rows, direction, move_pct)
    lead = event-alert if alert and event else None
    if lead is not None:
        outcome = "Early" if lead > 0 else "Late"
    elif event:
        outcome = "Missed"
    else:
        outcome = "False alarm" if alert else "Quiet"
    moves = []
    if alert:
        start = float(rows[alert-1]["close"])
        key = "high" if direction > 0 else "low"
        moves = [100*direction*(float(row[key])/start-1) for row in rows[alert:]]

    def hit(window, barrier):
        return max(moves[:window]) >= barrier-1e-10 if len(moves) >= window else None

    return dict(session=opened.astimezone(ET).date().isoformat(), side=side,
                alert_et=_clock(opened+alert*MINUTE) if alert else None,
                event_et=_clock(opened+event*MINUTE) if event else None,
                lead_minutes=lead, outcome=outcome, peak_score=max(scores),
                max_move_pct=round(max(0., max(moves)), 3) if moves else None,
                hit_30m=hit(30, 1.), hit_60m=hit(60, 1.5))


def study(bars, session, threshold=70, persistent=False, *, compare_moves=False):
    """Return [] for incomplete or invalid sessions, otherwise Crash and Rally rows.

    Persistent warnings require the current score and one of the two prior
    scores to reach threshold. The alert is never backdated to the first hit.
    With compare_moves, label the same replay for each event size. Alerts and
    post-alert observations are identical across these nested definitions.
    """
    bounds = rth_bounds(session)
    if not bounds:
        return []
    opened, closed = bounds
    count = (closed-opened)//MINUTE
    bars = list(bars)
    prices = replay(bars, session)
    # The engine rejects duplicate, missing, invalid and late minutes.
    # Requiring every scheduled snapshot also covers NYSE early closes.
    if len(prices) != count-WARMUP+1:
        return []
    indexed = {time_or_none(row.get("time_utc")): row for row in bars if isinstance(row, dict)}
    rows = [indexed[opened+i*MINUTE] for i in range(count)]
    results = []
    for move_pct in EVENT_MOVES if compare_moves else EVENT_MOVES[:1]:
        for direction in (-1, 1):
            result = _side(rows, prices, opened, direction, threshold, persistent, move_pct)
            if compare_moves:
                result["move_pct"] = move_pct
            results.append(result)
    return results
