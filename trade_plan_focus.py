"""Choose one current Trade Plan focus; never create a paper intent here."""

from datetime import datetime, timedelta
from math import isfinite

from chart_match_strategy import NAME as CHART_MATCH
from profile_books import PROFILE_BOOKS
from rotation import BOOKS as ROTATION_BOOKS


ORIGINAL = "Original Strategy"
KLI = "Key Level Intelligence"
MOVEMENT = "Movement Intelligence"
ABC = "ChatGPT A/B/C"
ENTRY = {"ENTER LONG": 1, "ENTER SHORT": -1}


def split_positions(positions):
    """Keep independent books out of the primary strategy's management and entry checks."""
    primary, profiles, breakout = [], [], []
    for position in positions:
        track = position.get("track")
        group = breakout if track == CHART_MATCH else profiles if track in (*PROFILE_BOOKS, *ROTATION_BOOKS) else primary
        group.append(position)
    return primary, profiles, breakout


def _geometry(plan):
    try:
        trigger, stop, target = (float(plan[key]) for key in ("trigger", "stop", "tp1"))
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return all(isfinite(v) and v > 0 for v in (trigger, stop, target)) and (target-stop)*ENTRY[plan["status"]] > 0


def choose_focus(original, kli, *, movement_side=0, abc=None, positions=(), available=True):
    """Compare confirmed candidates without treating incompatible scores as rankings."""
    if positions:
        positions, _, _ = split_positions(positions)
    if positions:
        position = next((p for p in positions if p.get("exit_qty", 0) >= p.get("remaining", 1)), positions[0])
        exiting = position.get("exit_qty", 0) >= position.get("remaining", 1)
        track = position.get("track")
        strategy = {"Gemini paper": ABC, "Original": ORIGINAL}.get(track, track or ORIGINAL)
        return dict(strategy=strategy, status="EXIT" if exiting else "MANAGE",
                    reason=(position.get("exit_reason") or "Waiting for an executable exit quote.")
                    if exiting else "Manage the open paper position before considering another setup.", plan={})
    if not available:
        return dict(strategy=None, status="WAIT", reason="Waiting for the regular session and fresh confirmations.", plan={})
    original_side = ENTRY.get(original.get("status"))
    candidates = []
    if original_side and _geometry(original):
        strategy = MOVEMENT if movement_side == original_side else ORIGINAL
        why = "Movement confirms the underlying setup." if strategy == MOVEMENT else "The original price and entry checks agree."
        candidates.append((strategy, original, why))
    if ENTRY.get(kli.get("status")) and _geometry(kli):
        candidates.append((KLI, kli, "A confirmed reaction at a ranked key level qualifies."))
    if abc and ENTRY.get(abc.get("status")) and _geometry(abc):
        candidates.append((ABC, abc, "The worker recorded a current, validated A/B/C paper candidate."))
    if len({ENTRY[plan["status"]] for _, plan, _ in candidates}) > 1:
        return dict(strategy=None, status="WAIT", reason="Qualified strategies disagree on direction.", plan={})
    if candidates:
        priority = {KLI: 0, ABC: 1, MOVEMENT: 2, ORIGINAL: 3}
        strategy, plan, reason = min(candidates, key=lambda item: priority[item[0]])
        return dict(strategy=strategy, status=plan["status"], reason=reason, plan=plan)
    if original.get("status") == "GET READY":
        reasons = original.get("missing") or original.get("blocks") or []
        return dict(strategy=ORIGINAL, status="GET READY",
                    reason=reasons[0] if reasons else "Waiting for the original entry checks.", plan=original)
    if kli.get("zone") and kli.get("status") in {"REACTION DEVELOPING", "NEAR KEY LEVEL", "BREAKOUT DEVELOPING"}:
        return dict(strategy=KLI, status="GET READY", reason="Price is interacting with a ranked level; entry is not confirmed.", plan=kli)
    reasons = original.get("data_reasons") or original.get("missing") or original.get("blocks") or kli.get("missing") or []
    return dict(strategy=None, status="WAIT", reason=reasons[0] if reasons else "No strategy has a confirmed paper entry.", plan={})


def _instant(value):
    try:
        at = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo is not None else None


def recent_abc_candidate(rows, *, symbol, session, source, dte, now):
    """Use the recorded entry, not a draft or the optimistic 'candidate' scan caption."""
    for row in rows:
        plan = (row.get("payload") or {}).get("plan") or {}
        at, bar, quote = map(_instant, (row.get("origin"), plan.get("entry_bar"), plan.get("quote_at")))
        if (plan.get("symbol") == symbol and str(row.get("scope")) == str(session)
                and plan.get("source") == source and plan.get("dte") == dte
                and not plan.get("demo") and not plan.get("preview")
                and at and bar and quote and quote <= at and bar <= at
                and timedelta(0) <= now - at <= timedelta(seconds=60)
                and timedelta(0) <= now - bar <= timedelta(seconds=90)
                and timedelta(0) <= now - quote <= timedelta(seconds=45)
                and ENTRY.get(plan.get("status")) and _geometry(plan)):
            return plan
    return None
