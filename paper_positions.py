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
.qdo {overflow-x:auto;border:1px solid #2b4055;border-radius:7px;color:#edf3ff}
.qdo table {width:100%;margin:0;border-collapse:collapse;font-variant-numeric:tabular-nums}
.qdo table :is(td,th) {white-space:nowrap;font-size:13px;line-height:19px;text-align:left;
 padding:5px 9px;border:0;border-bottom:1px solid #2b4055;background:#101d2e}
.qdo table thead th {color:#b6c8dc;background:#17263a;font-weight:500;font-size:12px}
.qdo tr:last-child :is(td,th) {border-bottom:0}
.qdo tr:hover :is(td,th) {background:#192b40}
.qdo tr th:first-child {position:sticky;left:0;z-index:1}
.qdo .mint,.qdo .call {color:#7de2bb}.qdo .red,.qdo .put {color:#ffabab}
.qdo .other,.qdo .unknown {color:#ffda83}.qdo .other {font-size:13px;padding:4px 9px}
.qdo .minor {font-size:12px;color:#b6c8dc}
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
                return (f'<th scope="row" title="{_text(code)}">{_text(root)} {_price(parsed)} '
                        f'<span class="{right.lower()}">{right}</span></th>'
                        f'<td>{expiration:%b %d, %Y}</td>')
    return (f'<th scope="row" class="unknown">{_text(row.get("symbol"))} · Check contract</th>'
            f'<td>{_text(code)}</td>')


def _opened(t, swing):
    return time_or_none(t.get("option_opened" if swing else "opened"))


def _row(t, swing, now):
    plan = t.get("plan") or {}
    track = t.get("track") or BASELINE
    book = f"{t.get('mode')} · {t.get('variant')}" if swing else ("ABC paper" if track == SHADOW else track)
    setup = (t.get("setup") if swing else plan.get("setup")) or book
    detail = book if book != setup else ""
    if plan.get("auto_pick") is True:
        detail = " · ".join(filter(None, (detail, "Auto pick")))
    opened = _opened(t, swing)
    when = opened.astimezone(ET).strftime("%b %d · %H:%M:%S ET") if opened else "Time unavailable"
    fill = t.get("option_entry" if swing else "entry_ask")
    size = "1" if swing else f'{_text(t.get("remaining"))}/{_text(t.get("qty"))}'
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
    targets = _price(tp1) + (" ✓" if t.get("tp1_seen") else "")
    if tp2 is not None:
        targets += " / " + _price(tp2)
    ranked = (plan.get("contract_recommendation") or {}).get("selected") or {}
    if (not swing and t.get("contract") and ranked.get("contract") == t["contract"]
            and numeric(ranked.get("target_premium")) is not None):
        targets += f' <span class="minor">· Est. option at TP1 {_price(ranked["target_premium"])}</span>'
    strategy = _text(setup)
    if detail:
        strategy += f' <span class="minor">· {_text(detail)}</span>'
    if t.get("exit_qty"):
        size += " · Exit pending"
    if pnl is None:
        pl = '<span class="minor">Awaiting bid</span>'
    return (f'<tr>{_contract(t, swing)}<td><b>{_price(fill)}</b></td>'
            f'<td class="mint">{targets}</td><td>{strategy}</td><td>{size}</td>'
            f'<td class="{tone}">{pl}</td><td>{_price(stop)}</td><td>{when}</td></tr>')


def open_rows(trades, swing=None):
    rows = [(t, False) for t in trades if t["state"] == "OPEN"]
    options = [t for t in swing or () if t.get("instrument") == "option" and t.get("option_code") and t.get("option_opened")]
    rows.extend((t, True) for t in options if t.get("state") == "OPEN" and not t.get("option_exit"))
    rows.sort(key=lambda pair: at.timestamp() if (at := _opened(*pair)) else 0, reverse=True)
    return rows, options


def open_positions(trades, now, swing=None):
    rows, options = open_rows(trades, swing)
    labels = ("Contract", "Expires", "Option fill", "Underlying TP1 / TP2", "Strategy",
              "Qty left", "Open P/L", "Underlying stop", "Opened (ET)")
    headers = "".join(f'<th scope="col">{label}</th>' for label in labels)
    body = "".join(_row(t, multi, now) for t, multi in rows)
    table = (f'<table><thead><tr>{headers}</tr></thead><tbody>{body}</tbody></table>'
             if body else '<div class="other minor">No open option trades.</div>')
    others = []
    for t in [*trades, *options]:
        if t["state"] not in ("PENDING", "UNRESOLVED"):
            continue
        state = "Pending fill" if t["state"] == "PENDING" else "Unresolved"
        parts = [state, t.get("symbol"), t.get("track") or t.get("mode") or BASELINE,
                 (t.get("plan") or {}).get("setup"), t.get("contract") or t.get("option_code")]
        others.append('<div class="other">' + " · ".join(_text(p) for p in parts if p) + '</div>')
    return (_STYLE + '<section class="qdo" tabindex="0" aria-label="Open paper trades">'
            + table + "".join(others) + '</section>')


def new_fills(rows, seen, since):
    """Ignore the initial snapshot and old positions restored after a data gap."""
    fresh = []
    for t, multi in rows:
        at = _opened(t, multi)
        code = t.get("option_code" if multi else "contract")
        fill = numeric(t.get("option_entry" if multi else "entry_ask"))
        if not at or not code or not fill or fill <= 0:
            continue
        identity = (multi, t.get("id"), code, at, t.get("track"), t.get("mode"), t.get("variant"))
        if identity in seen:
            continue
        seen.add(identity)
        if since is not None and at >= since:
            fresh.append(f"{code} @ {_price(fill)}")
    return fresh


def trade_heading(count, fresh, live):
    import streamlit as st

    if not live:
        st.markdown(f"**Open trades · {count}**")
        return
    if fresh:
        st.toast("New paper fill · " + " · ".join(fresh), icon="🔔")
    heading = st.components.v2.component(
        "paper_fill_heading",
        html='<div><strong></strong><button type="button" aria-pressed="false">Sound off</button></div>',
        css="""div{display:flex;gap:14px;align-items:center;font-size:15px}
        button{border:1px solid #49637b;border-radius:6px;padding:3px 9px;background:#142236;
        color:#d4e3ef;font-size:12px;cursor:pointer}button[aria-pressed=true]{color:#7de2bb}""",
        js="""
        export default function({parentElement, data}) {
          const b = parentElement.querySelector("button");
          parentElement.querySelector("strong").textContent = "Open trades · " + data.count;
          const reset = (label) => {
            if (b.audio) b.audio.close().catch(()=>{});
            b.audio = null;
            b.textContent = label;
            b.setAttribute("aria-pressed","false");
          };
          function ring() {
            const a = b.audio;
            if (!a) return;
            if (a.state !== "running") return reset("Enable sound again");
            const o = a.createOscillator(), g = a.createGain(), t = a.currentTime;
            o.frequency.value = 740;
            g.gain.setValueAtTime(0,t);
            g.gain.linearRampToValueAtTime(.12,t+.015);
            g.gain.exponentialRampToValueAtTime(.0001,t+.42);
            o.connect(g).connect(a.destination);
            o.start(t); o.stop(t+.43);
          }
          b.title = "Click to test and toggle the chime for new paper fills in this tab";
          b.onclick = async () => {
            if (b.audio) return reset("Sound off");
            try {
              const a = b.audio = new AudioContext();
              await a.resume();
              if (b.audio !== a) return;
              b.textContent = "Sound on";
              b.setAttribute("aria-pressed","true");
              ring();
            } catch { reset("Sound unavailable"); }
          };
          if (data.event && data.event !== b.last) ring();
          b.last = data.event;
        }
        """,
    )
    heading(key="paper_alert_header", data={"count": count, "event": time_key(fresh)})


def time_key(fresh):
    from time import monotonic_ns
    return str(monotonic_ns()) if fresh else ""
