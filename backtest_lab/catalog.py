"""Versioned, independently scoped study definitions. No executable vendor payloads."""

import inspect
import json
from pathlib import Path

import rotation
from structural_risk import buffered

from .store import digest

ROOT = Path(__file__).resolve().parents[1]
STOP = "Structure or 30% premium loss first. No daily trade or dollar caps."
INPUTS = {
    rotation.FAIL: "Closed cash 1m OHLC and spot",
    rotation.GAP: "Opening range and verified prior cash close",
    rotation.WALL: "As-of positive gamma, major strike, cash reversal after 10 ET",
    rotation.VWAP: "Full ETF volume or aligned futures basis and bar VWAP",
    rotation.CVD: "Signed bar volume estimate at consecutive extrema",
    rotation.SQUEEZE: "Volume surge, candle width and prior range",
    rotation.POWER: "Prior close, 30m opening and final hour trend",
    rotation.PAIR: "Aligned SPY and QQQ ten-minute returns",
}
TOPICS = {
    "Trend and range": "EMA 9/21 trend|EMA 8/10 continuation|EMA pullback|VWAP reclaim|VWAP rejection|VWAP mean reversion|Breakout and retest|Opening range breakout|Failed breakout|Range reversal|Market structure breakout|Market structure reversal|Support and resistance bounce|Volume expansion breakout|Compression-to-expansion|Multi-timeframe confirmation",
    "Flow and liquidity": "Netflow momentum|Netflow divergence|CVD divergence|Options flow momentum|Dark pool support and resistance",
    "Dealer model": "Gamma flip breakout|Gamma wall break and continuation|Gamma ladder|Dealer hedging momentum|Vanna confirmation|Charm confirmation",
    "Volume profile": "POC rejection|VAH/VAL breakout|Low-volume node expansion|High-volume node reversal",
    "Selection": "Automatic regime-based strategy selection",
}


def inventory():
    from decision_engine import RULES_VERSION
    from movement_detector import PLAYBOOKS
    from paper_engine import EXECUTION_BOOKS, EXPERIMENTS, POLICY, SHADOW
    from paper_evidence import SETUPS
    from swing_leaps import OPTION_WINDOW, VARIANTS

    rows = {}

    def add(
        name,
        scope,
        rule,
        source,
        data,
        coverage,
        frame="1m",
        regime="Per recorded decision",
        contract="None",
        exit="No standalone exit",
        version=None,
    ):
        rows[name] = dict(
            name=name,
            scope=scope,
            entry=rule,
            source=source,
            inputs=data,
            coverage=coverage,
            timeframe=frame,
            regime=regime,
            contract=contract,
            exit=exit,
            version=version or digest([name, (ROOT / source).read_text()])[:10],
            tradytics="Unverified" if name in INPUTS else "No verified parity",
        )

    for group, topics in TOPICS.items():
        for topic in topics.split("|"):
            add(
                topic,
                "Study / component",
                "No independent entry assumed",
                "decision_engine.py",
                group + " · " + topic,
                "Rule mapping required",
                "As recorded",
                group,
            )
    for name in sorted(SETUPS):
        add(
            name,
            "Frozen setup",
            name + " as emitted by parent decision",
            "paper_evidence.py",
            "Archived scan, geometry, direction, cash paths",
            "Frozen outcomes when recorded",
            "1m / 3m / 5m",
            contract="Parent book",
            exit="Parent book",
        )
    for name, sequence in PLAYBOOKS.items():
        add(
            "Movement · " + name,
            "Playbook",
            " → ".join(sequence) or "Wait",
            "movement_detector.py",
            "Movement, flow and structure",
            "Context only",
            "1m / 5m",
            name,
        )
    for name in EXECUTION_BOOKS:
        module, rule, frame = {
            "Original": (
                "decision_engine.py",
                "Confirmed setup through score, target room and contract gates",
                "5m",
            ),
            "Early 3m": ("early_flow.py", "Earlier flow confirmation variant of original", "3m"),
            "Key Level Intelligence": (
                "kli_engine.py",
                "Frozen zone reaction and adaptive confirmation",
                "1m / 3m / 5m",
            ),
            "Chart Match Breakout": (
                "chart_match_strategy.py",
                "Prior-session analogues and confirmed price breakout",
                "1m / 3m",
            ),
        }.get(
            name,
            (
                "profile_structure.py",
                "Confirmed " + name + " using point-in-time structure and profile",
                "1m / 3m / 5m",
            ),
        )
        if name in INPUTS:
            module, rule, frame = "rotation.py", rotation.RULES[name], "1m"
        add(
            name,
            "Paper book",
            rule,
            module,
            INPUTS.get(name, "Cash bars, recorded " + name + " context, flow and quotes"),
            "Cash proxy when inputs exist" if name in INPUTS else "Recorded scans and fills only",
            frame,
            contract="One near-ATM"
            if module in ("rotation.py", "profile_structure.py")
            else "Recorded ranked option",
            exit=STOP + (" Target or 15m." if name in INPUTS else " Plan targets / deadline."),
            version=RULES_VERSION if name == "Original" else None,
        )
    for name in [
        SHADOW,
        POLICY,
        *EXPERIMENTS,
        "ABC premarket",
        "ABC support / resistance",
        "V3 movement thresholds",
        "V3 challenger",
        "Gamma ladder comparison",
        "Contract rank challenger",
        "Market crash / rally warning",
    ]:
        module = (
            "v3_forward_shadow.py"
            if name.startswith("V3")
            else "warning_backtest.py"
            if "warning" in name
            else "rank_research.py"
            if name.startswith("Contract")
            else "gemini_advisor.py"
            if name.startswith("ABC")
            else "adaptive_exits.py"
            if name == POLICY
            else "paper_engine.py"
        )
        add(
            name,
            "Comparison / legacy",
            str(EXPERIMENTS.get(name, "Parent signal or independent study")),
            module,
            "Frozen parent observation and version",
            "Recorded only",
            "Parent clock",
            contract="Parent if applicable",
            exit="Archived policy",
        )
    for mode, (low, high, d1, d2) in OPTION_WINDOW.items():
        for variant in VARIANTS:
            add(
                mode + " · " + variant,
                "Multi-day",
                "Daily candidate plus completed confirmation",
                "swing_leaps.py",
                "Stock, sector, index, events and option snapshots",
                "Multi-day coverage required",
                "Daily / 15m",
                contract=f"Call {low}–{high} DTE, delta {d1}–{d2}",
                exit=STOP + " Multi-day plan.",
            )
    legacy = json.loads((ROOT / "research/strategy_audit.json").read_text())
    for x in legacy["rows"]:
        add(
            x["id"] + " · " + x["name"],
            "Legacy " + x["kind"],
            x["rule"],
            "research/strategy_audit.json",
            x["inputs"],
            "Prior audit only · " + x["status"],
            "Prior audit",
            x["family"],
            exit="Archived rule / legacy limits",
            version=legacy["fingerprint"][:10],
        )
    return list(rows.values())


def prompt(name, symbol, day):
    if name not in INPUTS or symbol not in rotation.SYMBOLS:
        raise ValueError("No supported reference specification")
    code = "\n".join(inspect.getsource(f) for f in (buffered, rotation.volume_context, rotation.evaluate))
    version = digest([name, (ROOT / "rotation.py").read_text()])[:10]
    template = f"""Quant Desk independent validation • {name} v{version} • {symbol}
Test 2022-01-01 through {day}. Train through 2023, validate 2024, OOS 2025. Keep 2026 sealed.
NYSE cash sessions ET with early closes. Use completed contiguous one-minute candles, actual decision spot,
prior RTH close, synchronized ETF returns, publication timestamps and point-in-time gamma. Exclude
Tradytics flow before 10 ET. No footprint. Required inputs include {INPUTS[name]}.
{rotation.RULES[name]} Use only the named Confirmed row. Report auto pick separately.
Reference constants BOOKS={rotation.BOOKS!r}, SYMBOLS={rotation.SYMBOLS!r}, FLOOR={rotation.FLOOR}.
FAIL,GAP,WALL,VWAP,CVD,SQUEEZE,POWER,PAIR=BOOKS. RULES=dict.fromkeys(BOOKS,'Waiting').
positive(x) accepts finite positive numbers. Use Python statistics.mean and math.floor/ceil.
Run the signal test separately from this execution hypothesis. Buy one nearest ATM same-day call
for +1 or put for -1 (lower strike on ties, SPXW PM only on SPX). No overlapping position in this book.
Ask in, bid out, sizes >=1, one second latency, quote age <=5s, USD 0.65 per side, exchange surcharge
0 assumed. Repeat with 0.01 slippage per side. {STOP} Exit at TP1 or 15m if earlier. No theoretical fills.
Report implemented and unsupported rules, substitutions, datasets, actual dates, quote resolution and delays.
Do not simplify missing logic. Provide code if available, complete timestamped ET trades, contracts, directions,
quotes, reasons, costs, net USD, MFE/MAE, win rate, expectancy, profit factor, drawdown, Sharpe, Sortino,
hold time and OOS by regime and year. State explicitly if execution or OOS is unsupported.
{code}"""
    ident = "QD-" + digest(template)[:16]
    return dict(id=ident, strategy=name, version=version, text=ident + "\n" + template)
