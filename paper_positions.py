"""First-screen paper positions. Uses the existing read-only snapshot and pricing rules."""
from datetime import date
from html import escape
from decimal import Decimal

from gemini_advisor import BASELINE, SHADOW
from instrument_universe import OCC
from market_session import ET
from paper_engine import ATM_BOOKS, QUOTE_AGE, unrealized
from terminal_data import numeric, time_or_none


_STYLE = """
<style>
.qdo {container-type:inline-size;color:#edf3ff;font-variant-numeric:tabular-nums}
.qdo .head,.qdo .title {display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.qdo .head {justify-content:space-between;margin:0 0 10px;font-size:20px;font-weight:650}
.qdo .stamp,.qdo .minor,.qdo .key {color:#b6c8dc;font-size:13px;font-weight:400}
.qdo .count,.qdo .pill {display:inline-block;border-radius:6px;padding:2px 7px;font-weight:650;font-size:12px;letter-spacing:.04em}
.qdo .count,.qdo .call {background:#143e3a;color:#87efce}
.qdo .put {background:#482936;color:#ffb2c5}
.qdo .unknown {background:#473923;color:#ffda83}
.qdo .row {background:#121f31;border:1px solid #33465d;border-radius:12px;margin:0 0 9px;padding:14px 17px;
 display:grid;grid-template-columns:1.12fr 1fr 1.12fr 1.33fr;gap:16px;align-items:start;line-height:1.5;overflow-wrap:anywhere}
.qdo .title {font-size:19px;font-weight:700;line-height:1.35}
.qdo .row .minor {margin-top:4px}
.qdo .data {font-size:15px;font-weight:600}
.qdo .price {font-size:18px;font-weight:650}
.qdo .pair {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}
.qdo .mint {color:#7de2bb}.qdo .red {color:#ffabab}.qdo .amber {color:#ffda83}
.qdo .other {font-size:14px;color:#c8d7e9;padding:7px 0;overflow-wrap:anywhere}
@container (max-width:980px){.qdo .row{grid-template-columns:1fr 1fr;gap:12px 18px}}
@container (max-width:520px){.qdo .row{grid-template-columns:1fr;gap:9px;padding:13px}
.qdo .pair{border-top:1px solid #2d4056;padding-top:8px}.qdo .title{font-size:18px}}
</style>
"""


def _text(value):
    return escape(str(value or "—"))


def _price(value):
    n = numeric(value)
    if n is None:
        return "—"
    # Preserve fractional strikes or premiums beyond cents.
    return f"${n:,.2f}" if round(n, 2) == n else "$" + format(Decimal(str(n)), ",f")


def _contract(row, swing):
    code = str(row.get("option_code" if swing else "contract") or "").replace(" ", "").upper().removeprefix("O:")
    match = OCC.fullmatch(code)
    strike = numeric(row.get("option_strike" if swing else "strike"))
    expiry = row.get("option_expiry" if swing else "expiry")
    if match:
        root, day, side, encoded = match.groups()
        parsed = int(encoded) / 1000
        iso = f"20{day[:2]}-{day[2:4]}-{day[4:]}"
        if (strike is None or strike == parsed) and (not expiry or str(expiry) == iso):
            try:
                expiration = date.fromisoformat(iso)
            except ValueError:
                pass
            else:
                right = "CALL" if side == "C" else "PUT"
                return (f'<div class="title" title="{_text(code)}">{_text(root)} {_price(parsed)} '
                        f'<span class="pill {right.lower()}">{right}</span></div>'
                        f'<div class="data">Expires {expiration:%b %d, %Y}</div>')
    return (f'<div class="title">{_text(row.get("symbol"))} <span class="pill unknown">Check contract</span></div>'
            f'<div class="data">{_text(code)}</div>')


def _cell(label, value, tone=""):
    return f'<div><div class="key">{label}</div><div class="price {tone}">{value}</div></div>'


def _opened(t, swing):
    return time_or_none(t.get("option_opened" if swing else "opened"))


def _card(t, swing, now):
    plan = t.get("plan") or {}
    track = t.get("track") or BASELINE
    book = f"{t.get('mode')} · {t.get('variant')}" if swing else ("ABC paper" if track == SHADOW else track)
    setup = (t.get("setup") if swing else plan.get("setup")) or book
    detail = book if book != setup else ("Options" if swing else "Intraday")
    if plan.get("auto_pick") is True:
        detail += " · Auto pick"
    opened = _opened(t, swing)
    when = opened.astimezone(ET).strftime("%b %d · %H:%M:%S ET") if opened else "Time unavailable"
    fill = t.get("option_entry" if swing else "entry_ask")
    size = "1 contract" if swing else f'{_text(t.get("remaining"))} of {_text(t.get("qty"))} open'
    if swing:
        mark = t.get("risk_mark") or {}
        at = time_or_none(mark.get("at"))
        pnl = numeric(mark.get("pnl"))
        if not (opened and at and opened <= at <= now and (now-at).total_seconds() <= QUOTE_AGE
                and mark.get("contract", t["option_code"]) == t["option_code"] and (numeric(mark.get("bid")) or 0) > 0):
            pnl = None
        tp1, tp2, stop = t.get("target"), None, t.get("stop")
    else:
        pnl = unrealized(t, now)
        tp1 = plan.get("tp1")
        tp2 = None if track in ATM_BOOKS else plan.get("tp2")
        stop = t.get("current_stop", plan.get("stop"))
    pl = "—" if pnl is None else f'{"+" if pnl>0 else "−" if pnl<0 else ""}{_price(round(abs(pnl), 2))}'
    tone = "mint" if pnl and pnl > 0 else "red" if pnl and pnl < 0 else ""
    first = "TP1 reached" if t.get("tp1_seen") else "TP1"
    targets = _cell(f'{_text(t.get("symbol"))} {first}', _price(tp1), "mint")
    if tp2 is not None:
        targets += _cell("TP2", _price(tp2), "mint")
    extra = f'Underlying stop {_price(stop)}'
    ranked = (plan.get("contract_recommendation") or {}).get("selected") or {}
    if (not swing and t.get("contract") and ranked.get("contract") == t["contract"]
            and numeric(ranked.get("target_premium")) is not None):
        extra += f'<br>Est. option at TP1 {_price(ranked["target_premium"])}'
    if t.get("exit_qty"):
        detail += " · Exit pending"
    return (
        '<div class="row" role="listitem">'
        f'<div>{_contract(t, swing)}<div class="minor">{when}</div></div>'
        f'<div><div class="key">Strategy</div><div class="data">{_text(setup)}</div>'
        f'<div class="minor">{_text(detail)}</div></div>'
        f'<div><div class="pair">{_cell("Option fill", _price(fill))}{_cell("Open P/L", pl, tone)}</div>'
        f'<div class="minor">{size}{" · Awaiting bid" if pnl is None else ""}</div></div>'
        f'<div><div class="pair">{targets}</div><div class="minor">{extra}</div></div></div>'
    )


def open_positions(trades, now, swing=None):
    rows = [(t, False) for t in trades if t["state"] == "OPEN"]
    options = [t for t in swing or () if t.get("instrument") == "option" and t.get("option_code") and t.get("option_opened")]
    rows.extend((t, True) for t in options if t.get("state") == "OPEN" and not t.get("option_exit"))
    rows.sort(key=lambda pair: at.timestamp() if (at := _opened(*pair)) else 0, reverse=True)
    cards = "".join(_card(t, multi, now) for t, multi in rows)
    others = []
    for t in [*trades, *options]:
        if t["state"] not in ("PENDING", "UNRESOLVED"):
            continue
        state = "Pending fill" if t["state"] == "PENDING" else "Unresolved"
        parts = [state, t.get("symbol"), t.get("track") or t.get("mode") or BASELINE,
                 (t.get("plan") or {}).get("setup"), t.get("contract") or t.get("option_code")]
        others.append('<div class="other">' + " · ".join(_text(p) for p in parts if p) + '</div>')
    return (_STYLE + '<section class="qdo" aria-label="Open paper trades">'
            f'<div class="head"><div>Open trades <span class="count">{len(rows)}</span></div>'
            '<span class="stamp">All strategies · TP1 and TP2 use underlying prices</span></div>'
            + (f'<div role="list">{cards}</div>' if cards else '<div class="other">No open option trades.</div>')
            + "".join(others) + '</section>')
