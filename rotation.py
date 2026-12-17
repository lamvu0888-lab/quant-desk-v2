"""Eight independent hypotheses and one pre-fill choice. No orders or feed calls."""

from datetime import timedelta
from statistics import mean
import os

from structural_risk import buffered
from terminal_data import positive
from target_room_ai import FLOOR

MINUTE = timedelta(minutes=1)
SYMBOLS = ("SPX", "SPY", "QQQ")
KINDS = {
    "rotation_failure": "Failed breakout reversal",
    "rotation_gap": "Overnight gap reversal",
    "rotation_wall": "Gamma wall rejection",
    "rotation_vwap": "First VWAP pullback",
    "rotation_cvd": "CVD divergence reversal",
    "rotation_squeeze": "Volatility compression breakout",
    "rotation_close": "Power hour momentum",
    "rotation_pair": "SPY–QQQ relative strength",
}
BOOKS = tuple(KINDS.values())
FAIL, GAP, WALL, VWAP, CVD, SQUEEZE, POWER, PAIR = BOOKS
RULES = dict(
    zip(
        BOOKS,
        (
            "Break a 10-minute extreme, close back inside, then break the rejection candle.",
            "Reverse the cash opening gap before 10 ET with room to the midpoint.",
            "Reject a major strike in positive gamma and confirm away from it.",
            "First test of session VWAP after a sustained move, then resume the trend.",
            "Set a new price extreme against estimated volume delta and reverse.",
            "Break a tight five-minute range with an expanding candle and volume.",
            "Opening and afternoon momentum agree in the final hour. Break a local extreme.",
            "Lead or lag over ten minutes and break in that direction. SPX needs both ETFs aligned.",
        ),
    )
)


def enabled():
    return os.getenv("QD_ROTATION_PAPER_ENTRIES", "true").lower() in ("true", "yes", "1")


def volume_context(rows, basis=0.0, full=True):
    """Bar-based estimates. Use a frozen futures basis for SPX, never cash-index volume."""
    if len(rows) < 12 or not all(positive(b.get("volume")) for b in rows):
        return {}
    total = dollars = 0.0
    delta, levels = [], []
    for b in rows:
        v = b["volume"]
        total += v
        dollars += v * ((b["high"] + b["low"] + b["close"]) / 3 - basis)
        levels.append(dollars / total)
        delta.append(v if b["close"] > b["open"] else -v if b["close"] < b["open"] else 0.0)
    out = dict(
        signed=delta[-12:],
        pressure=sum(delta[-11:-1]) / sum(abs(v) for v in delta[-11:-1]) if any(delta[-11:-1]) else 0.0,
        surge=rows[-1]["volume"] / mean(b["volume"] for b in rows[-11:-1]),
    )
    if full:
        out.update(
            vwap=levels[-1],
            test_vwap=levels[-2],
            early_vwap=levels[4],
            held_up=all(b["low"] - basis > p for b, p in zip(rows[5:-2], levels[5:-2])),
            held_down=all(b["high"] - basis < p for b, p in zip(rows[5:-2], levels[5:-2])),
        )
    return out


def evaluate(symbol, bars, elapsed, remaining, spot, *, prior=None, volume=None, gamma=None, pair=None):
    """Chronological contiguous closed cash minutes ending at the decision boundary."""
    out = dict(regime="Waiting", pick=None, reason="Need 15 completed minutes and 15 minutes to exit", rows={})
    if symbol not in SYMBOLS or len(bars) < 15 or elapsed < 15 or remaining <= 15 or not positive(spot):
        return out
    vol, gamma = volume or {}, gamma or {}
    test, last = bars[-2:]
    history = bars[-12:-2]
    entry = last["close"]
    width = mean(b["high"] - b["low"] for b in history)
    if width <= 0:
        return dict(out, reason="No usable price range")
    five = [bars[i : i + 5] for i in range(len(bars) - 15, len(bars), 5)]
    atr = mean(max(b["high"] for b in chunk) - min(b["low"] for b in chunk) for chunk in five)
    drift = entry - history[0]["open"]
    trend = 1 if drift > 2 * width else -1 if drift < -2 * width else 0
    regime = {1: "Uptrend", -1: "Downtrend", 0: "Range"}[trend]
    out.update(regime=regime, gamma=gamma.get("regime"), reason="No confirmed setup")
    rows = out["rows"] = {name: dict(status="Waiting", reason=reason) for name, reason in RULES.items()}
    if not prior:
        rows[GAP]["reason"] = "Prior cash close unavailable"
    if elapsed >= 30:
        rows[GAP]["reason"] = "Opening window finished"
    if not gamma.get("major") or gamma.get("regime") != "Positive":
        rows[WALL]["reason"] = "Need verified positive gamma and a major strike after 10 ET"
    if not vol.get("vwap"):
        rows[VWAP]["reason"] = "Full session volume unavailable"
    if not vol:
        for name in (CVD, SQUEEZE):
            rows[name]["reason"] = "Waiting for aligned volume"
    if remaining > 60:
        rows[POWER]["reason"] = "Final hour only"
    if not pair:
        rows[PAIR]["reason"] = "Waiting for time-aligned SPY and QQQ"
    for side in (1, -1):
        low, high = ("low", "high") if side == 1 else ("high", "low")
        extreme = min if side == 1 else max
        edge = extreme(b[low] for b in history)
        trigger = test[high]
        reversed_bar = side * (entry - trigger) > 0 and side * (last[low] - test[low]) >= 0
        broken = side * (test[low] - edge) < 0 and side * (test["close"] - edge) > 0 and reversed_bar
        local = (max if side == 1 else min)(b[high] for b in bars[-6:-1])
        expansion = side * (entry - local) > 0 and side * (entry - last["open"]) > 0
        pressure = side * vol.get("pressure", 0.0)
        vwap = vol.get("vwap")

        def add(name, boundary, ref, level, *, target=None, bonus=False):
            if side * (spot - boundary) <= 0:
                rows[name].update(reason="Cash price lost the trigger")
                return
            policy = buffered(ref, side, atr, "Expanding" if name == SQUEEZE else regime)
            risk = side * (entry - policy["stop"])
            if risk <= 0 or side * (spot - policy["stop"]) <= 0:
                return
            objective = target if target is not None else entry + side * 1.8 * risk
            room = min(side * (objective - p) / (side * (p - policy["stop"])) for p in (spot, entry))
            if room < FLOOR or objective <= 0:
                rows[name].update(reason="Insufficient room after confirmation")
                return
            fade = name in (GAP, WALL, FAIL, CVD)
            fits = (not trend or trend == side) if fade else trend == side or name == SQUEEZE
            if name == WALL or name == GAP:
                fits = True
            scores = dict(
                confirmed=40,
                target_room=20,
                regime=15 if fits else 0,
                momentum=10 if side * (entry - last["open"]) >= width * 0.5 else 0,
                volume=5 if pressure > 0.1 else 0,
                context=10 if bonus else 0,
            )
            rows[name].update(
                status="Confirmed",
                side=side,
                trigger=boundary,
                entry=entry,
                level=level,
                invalidation=ref,
                stop=policy["stop"],
                structural_risk=policy,
                tp1=objective,
                rr=room,
                score=sum(scores.values()),
                components=scores,
                aligned=fits,
            )

        # An intrabar sweep or a confirmed close outside followed by a reclaim.
        former = extreme(b[low] for b in history[:-1])
        failed_close = (
            side * (history[-1]["close"] - former) < 0 and side * (test["close"] - former) > 0 and reversed_bar
        )
        if broken or failed_close:
            add(
                FAIL,
                trigger,
                extreme(test[low], history[-1][low]),
                former if failed_close else edge,
                bonus=pressure > 0.1,
            )
        if broken and vol.get("signed"):
            # Compare cumulative delta at the prior extreme and at the new one.
            pivot = max(i for i, b in enumerate(history) if b[low] == edge)
            change = sum(vol["signed"][pivot + 1 : -1])
            if side * change > 0 and pressure > 0.2:
                add(CVD, trigger, test[low], edge, bonus=True)
        if elapsed < 30 and len(bars) == elapsed and prior and reversed_bar:
            opening = bars[0]["open"]
            midpoint = (prior + opening) / 2
            if (
                side * (prior - opening) >= 3 * width
                and side * (test[low] - opening) <= 0
                and all(side * (b[high] - midpoint) < 0 for b in bars)
            ):
                add(GAP, trigger, test[low], opening, target=midpoint, bonus=True)
        if elapsed >= 30 and gamma.get("regime") == "Positive" and reversed_bar:
            for strike, sign in gamma.get("major", []):
                if (
                    sign > 0
                    and side * (test[low] - strike) <= 0 < side * (test["close"] - strike)
                    and side * (history[-1]["close"] - strike) > 0
                ):
                    add(WALL, trigger, test[low], strike, bonus=True)
                    break
        if (
            vwap
            and reversed_bar
            and len(bars) == elapsed
            and trend == side
            and vol.get("held_up" if side == 1 else "held_down")
            and side * (vwap - vol["early_vwap"]) > 0
            and side * (test[low] - vol["test_vwap"]) <= 0
            and side * (test["close"] - vol["test_vwap"]) > 0
            and side * (entry - vwap) > 0
        ):
            add(VWAP, trigger, test[low], vol["test_vwap"], bonus=True)
        if not expansion:
            continue
        ref = extreme(test[low], last[low])
        if (
            max(b["high"] for b in bars[-6:-1]) - min(b["low"] for b in bars[-6:-1]) < 1.6 * width
            and last["high"] - last["low"] > 1.5 * width
            and vol.get("surge", 0) >= 1.5
        ):
            add(SQUEEZE, local, ref, local, bonus=gamma.get("regime") == "Negative")
        if (
            remaining <= 60
            and elapsed == len(bars)
            and prior
            and trend == side
            and elapsed >= 30
            and side * (bars[29]["close"] - prior) > 0
            and side * (entry - prior) > 0
            and side * (entry - bars[-15]["open"]) > 0
        ):
            add(POWER, local, ref, prior, bonus=gamma.get("regime") == "Negative")
        if pair and trend == side:
            spy, qqq = pair
            diff = (qqq - spy) if symbol == "QQQ" else (spy - qqq)
            strong = (
                min(side * spy, side * qqq) > 0.0005
                if symbol == "SPX"
                else (side * diff >= 0.0005 and side * (spy if symbol == "SPY" else qqq) > 0)
            )
            if strong:
                add(PAIR, local, ref, local, bonus=True)
    candidates = [name for name, row in rows.items() if row.get("aligned")]
    if len({r["side"] for r in rows.values() if "side" in r}) > 1:
        out["reason"] = "Conflicting signals"
    elif candidates:
        out["pick"] = max(candidates, key=lambda name: rows[name]["score"])
        out["reason"] = "Highest confirmed score aligned with market conditions"
    elif any("side" in r for r in rows.values()):
        out["reason"] = "Signal conflicts with the current trend"
    return out
