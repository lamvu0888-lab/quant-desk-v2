"""Research presets. No brokerage, paid service or prop account access."""

import math
from functools import lru_cache
import re
from datetime import datetime, timezone
from market_session import ET, rth_bounds
from v3_options import contract_spec

# DD, target, ratchet, consistency basis, strict share, days, trades, $10k monthly
RULES = {
    "Basic Options": (0.05, 0.10, "intraday", "trade", 0.30, 0, 10, 99),
    "Advanced Options": (0.05, 0.10, "close", "day", 0.30, 4, 0, 199),
    "Rapid Express": (0.03, 0.09, "intraday", "none", 1, 0, 0, 79),
    "Rapid Elite": (0.03, 0.09, "close", "day", 0.50, 0, 0, 99),
    "Paper": (1.0, 0.0, "static", "none", 1, 0, 0, None),
    "Custom static": (0.05, 0.1, "static", "none", 1, 0, 0, None),
}
SIZES = (10000, 25000, 50000, 75000, 100000, 150000)
DEFAULTS = dict(
    score=60,
    contracts=2,
    debit=None,
    daily=None,
    spread=0.35,
    slip=0.10,
    pct=3,
    age=2500,
    ttl=5000,
    wait=3000,
    liquidity=1,
    adverse=0.15,
    rr=1,
    delay=80,
    extra=0,
    fee=0.65,
)
SYMBOLS = ("SPX", "SPY", "QQQ")
MODES = ("OFF", "Observer", "Mock Manual", "Mock Automatic")
INFO = ("GET_READY", "WAIT", "AVOID")
ENTRY = ("ENTER_CALL", "ENTER_PUT", "BUY_TO_OPEN")
EXIT = ("PARTIAL_EXIT", "FULL_EXIT", "EMERGENCY_EXIT", "SELL_TO_CLOSE")
TYPES = ("LIMIT", "MARKET", "STOP", "STOP_LIMIT")
ACTIVE = ("SUBMITTED", "ACKNOWLEDGED", "WORKING", "PARTIAL", "UNKNOWN")


class Reject(ValueError):
    pass


def check(ok, msg):
    if not ok:
        raise Reject(msg)


def number(x, low=0, high=1e12):
    return type(x) in (int, float) and math.isfinite(x) and low <= x <= high


def utc(t):
    return datetime.fromtimestamp(t / 1000, timezone.utc)


def ms(t):
    return int(t.timestamp() * 1000)


def day(t):
    return str(utc(t).astimezone(ET).date())


@lru_cache(maxsize=64)
def hours(d):
    b = rth_bounds(d)
    return (ms(b[0]), ms(b[1]) - 60000) if b else (0, 0)


def account(name, plan, size, stage="Evaluation", **opts):
    check(
        plan in RULES and size in SIZES and stage in ("Evaluation", "Performance"),
        "profile",
    )
    dd, target, ratchet, basis, share, days, trades, fee = RULES[plan]
    if stage == "Performance":
        trades = 0
    a = dict(
        id=name,
        plan=plan,
        stage=stage,
        start=size,
        cash=size,
        equity=size,
        peak=size,
        high=size,
        opening=size,
        ratchet=ratchet,
        buffer=0.0575,
        basis=basis,
        share=share,
        days=days,
        trades=trades,
        draw=dd,
        target=target,
        monthly=fee if size == 10000 else None,
        reset_cost=None,
        minimum=250,
        realized=0,
        by_day={},
        results=[],
        floor=size * (1 - dd),
        positions={},
        status="ACTIVE",
        limits={},
        symbols=list(SYMBOLS),
        types=list(TYPES),
        resets=0,
    )
    for k, v in opts.items():
        check(
            k
            in (
                "draw",
                "target",
                "days",
                "trades",
                "minimum",
                "reset_cost",
                "monthly",
                "buffer",
                "share",
            )
            and number(v, 0, 1 if k in ("draw", "target", "share", "buffer") else 1e6),
            "account terms",
        )
        a[k] = v
    a["floor"] = size * (1 - a["draw"])
    return a


def ratchet(a, close=False):
    n = a["start"]
    a["high"] = max(a["high"], a["equity"])
    if a["ratchet"] == "intraday" or (a["ratchet"] == "close" and close):
        a["peak"] = max(a["peak"], a["equity"])
    peak = a["peak"]
    if a["stage"] == "Performance":
        peak = min(peak, n * (1 + a["buffer"]))
    a["floor"] = round(peak - n * a["draw"], 2)
    a["drawdown"] = round(a["high"] - a["equity"], 2)
    a["room"] = round(a["equity"] - a["floor"], 2)
    a["today"] = round(a["equity"] - a["opening"], 2)
    a["unrealized"] = round(a["equity"] - n - a["realized"], 2)
    if a["room"] <= 0:
        a["status"] = "BREACH"
    net = a["realized"]
    sample = a["results"] if a["basis"] == "trade" else a["by_day"].values()
    a["consistent"] = (
        a["basis"] == "none"
        or net > 0
        and max(sample, default=0) < net * a["share"] - 1e-8
    )
    valid = (
        a["plan"] != "Paper"
        and a["consistent"]
        and len(a["results"]) >= a["trades"]
        and len(a["by_day"]) >= a["days"]
        and not a["positions"]
        and a["status"] == "ACTIVE"
    )
    a["passed"] = (
        valid and a["stage"] == "Evaluation" and net >= round(n * a["target"], 2)
    )
    a["eligible"] = (
        valid
        and a["stage"] == "Performance"
        and net >= a["minimum"]
        and a["room"] > a["minimum"]
    )


OCC = re.compile(r"(SPXW|SPX|SPY|QQQ)(\d{6})([CP])(\d{8})")


def normalize(s):
    check(isinstance(s, str) and len(s) <= 32, "identifier")
    code = s.strip().upper().removeprefix("O:").replace(" ", "")
    check(OCC.fullmatch(code), "identifier")
    return code


@lru_cache(maxsize=2048)
def instrument(code):
    root, date, right, strike = OCC.fullmatch(code).groups()
    symbol = "SPX" if root == "SPXW" else root
    expiry = "20" + date[:2] + "-" + date[2:4] + "-" + date[4:]
    settle = {"SPX": "AM", "SPXW": "PM"}.get(root, "PHYSICAL")
    row = dict(
        contract=code,
        symbol=symbol,
        expiry=expiry,
        strike=int(strike) / 1000,
        type="call" if right == "C" else "put",
        multiplier=100,
    )
    spec = contract_spec(row, symbol)
    return (
        dict(
            root=root,
            expiration=expiry,
            strike=row["strike"],
            option_type=row["type"].upper(),
            multiplier=100,
            settlement=settle,
        ),
        symbol,
        ms(spec.last_trade),
    )


def match(s, q, t):
    code = normalize(s["instrument_id"])
    c, symbol, last = instrument(code)
    check(
        s["underlying"] == symbol
        and s["contract"] == c
        and q
        and q.get("instrument_id") == code
        and q.get("contract") == c
        and q.get("underlying") == symbol,
        "contract mismatch",
    )
    check(q.get("eligible") is True and t < last, "ineligible series")
    check(
        s["action"] not in ("ENTER_CALL", "ENTER_PUT")
        or s["action"] == "ENTER_" + c["option_type"],
        "wrong right",
    )
    return code


def validate(s):
    check(
        type(s) is dict
        and s.get("environment") == s.get("execution_mode") == "MOCK"
        and s.get("schema_version") == "1.0",
        "environment",
    )
    check(
        not any(k in s for k in ("destination", "url", "adapter", "legs", "broker")),
        "external disabled",
    )
    for k in (
        "signal_id",
        "strategy",
        "strategy_version",
        "position_id",
        "rationale",
        "regime",
    ):
        check(type(s.get(k)) is str and 0 < len(s[k]) <= 220, "missing " + k)
    check(
        s.get("action") in ENTRY + EXIT + INFO + ("MODIFY_ORDER", "CANCEL_ENTRY"),
        "action",
    )
    check(type(s.get("seq")) is int and s["seq"] > 0, "sequence")
    check(
        number(s.get("created"), 1, 1e15)
        and number(s.get("market_time"), 1, 1e15)
        and s["market_time"] <= s["created"],
        "clock",
    )
    check(number(s.get("signal_validity_seconds"), 0.001, 300), "validity")
    check(
        type(s.get("accounts")) is list
        and 0 < len(s["accounts"]) <= 10
        and all(type(x) is str for x in s["accounts"])
        and len(set(s["accounts"])) == len(s["accounts"]),
        "targets",
    )
    if s["action"] in INFO:
        return
    check(
        s.get("permissions") == ["MOCK_LONG"] and s.get("order_type") in TYPES,
        "permissions",
    )
    check(type(s.get("quantity")) is int and 0 < s["quantity"] <= 100, "quantity")
    check(
        "risk_budget" in s
        and (s["risk_budget"] is None or number(s["risk_budget"], 0.001)),
        "invalid risk_budget",
    )
    check(isinstance(s.get("exit"), dict), "management")
    check(
        number(s["exit"].get("hold_ms", 900000), 1, 86400000)
        and number(s["exit"].get("trail", 0), 0, 1),
        "exit policy",
    )
    check(not any(k.startswith("_") for k in s), "reserved signal fields")
    for k in (
        "reference_bid",
        "reference_ask",
        "maximum_entry_price",
        "underlying_price",
        "stop",
        "target",
    ):
        check(number(s.get(k), 0.001), "invalid " + k)
    check(
        s["reference_bid"] <= s["reference_ask"]
        and number(s.get("score"), 0, 100)
        and number(s.get("confidence"), 0, 1),
        "reference",
    )
    check(
        s.get("underlying") in SYMBOLS and type(s.get("contract")) is dict, "instrument"
    )
    normalize(s["instrument_id"])


def policy(custom):
    check(type(custom) is dict and set(custom) <= set(DEFAULTS), "setting")
    p = {**DEFAULTS, **custom}
    for k, v in p.items():
        if k in ("debit", "daily") and v is None:
            continue
        check(number(v, 0, 300000), "bad limit")
    check(
        p["score"] >= 60
        and p["score"] <= 100
        and p["contracts"] in (1, 2)
        and (p["debit"] is None or p["debit"] <= 3000)
        and (p["daily"] is None or p["daily"] <= 1000)
        and p["liquidity"] >= 1
        and p["fee"] >= 0.65
        and p["ttl"] <= 300000
        and p["age"] <= 10000,
        "global limit",
    )
    return p


def stricter(*rules):
    result = {}
    for rule in rules:
        for k, v in rule.items():
            if k in ("debit", "daily") and v is None:
                continue
            f = (
                max
                if k in ("score", "liquidity", "rr", "extra", "fee", "delay")
                else min
            )
            result[k] = f(result.get(k, v), v)
    return policy(result)
