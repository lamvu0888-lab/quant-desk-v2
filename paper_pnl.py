"""Read-only paper options performance, independent of the selected strategy."""

from dataclasses import dataclass, field
from datetime import date
from html import escape

from gemini_advisor import BASELINE, SHADOW
from market_session import ET, calendar
from paper_engine import EXECUTION_BOOKS, QUOTE_AGE, unrealized
from swing_leaps import VARIANTS
from terminal_data import numeric, time_or_none

# Display only. Allow two five-minute Swing/LEAPS polling cycles.
ESTIMATE_MAX_AGE = 600


@dataclass
class Totals:
    # The ledgers already deduct modeled fees. Add the net amounts in cents.
    realized: int = 0
    today: int = 0
    marked: int = 0
    missing: int = 0
    exits: int = 0
    closed: int = 0
    wins: int = 0
    invalid: int = 0

    @property
    def open_pnl(self):
        return None if self.missing else self.marked

    @property
    def total(self):
        return None if self.missing or self.invalid else self.realized + self.marked


@dataclass
class Performance:
    today: date
    combined: Totals = field(default_factory=Totals)
    books: dict = field(default_factory=dict)
    daily: dict = field(default_factory=dict)
    first: date | None = None
    intraday_total: int | None = None
    unpriced: list[str] = field(default_factory=list)
    delayed: list[tuple[str, int]] = field(default_factory=list)

    def record(self, name, opened, exits, outstanding, mark):
        book = self.books.setdefault(name, Totals())
        at = time_or_none(opened)
        if at:
            day = at.astimezone(ET).date()
            self.first = min(self.first or day, day)
        if outstanding:
            value = numeric(mark)
            for result in (book, self.combined):
                if value is None:
                    result.missing += 1
                else:
                    result.marked += round(value * 100)
        if not outstanding and exits and all(time_or_none(t) and numeric(n) is not None for t, n in exits):
            book.closed += 1
            book.wins += int(sum(round(numeric(n) * 100) for _, n in exits) > 0)
        for timestamp, amount in exits:
            at, value = time_or_none(timestamp), numeric(amount)
            if at is None or value is None:
                book.invalid += 1
                self.combined.invalid += 1
                continue
            day = at.astimezone(ET).date()
            cents = round(value * 100)
            for result in (book, self.combined, self.daily.setdefault(day, Totals())):
                result.realized += cents
                result.exits += 1
                if day == self.today:
                    result.today += cents

    def history(self):
        """Newest session first, including exchange sessions with no recorded exits."""
        days = set(self.daily)
        start = min(days | {self.first or self.today})
        if start <= self.today:
            try:
                sessions = calendar().sessions_in_range(str(start), str(self.today))
                days.update(session.date() for session in sessions)
            except (ValueError, ImportError):
                # Retain all dated fills if the exchange calendar is out of range.
                pass
        running = self.combined.realized
        for day in sorted(days, reverse=True):
            row = self.daily.get(day, Totals())
            yield day, row.realized, running, row.exits
            running -= row.realized


def performance(trades, now, swing=None):
    result = Performance(now.astimezone(ET).date())
    result.books = {name: Totals() for name in (*EXECUTION_BOOKS, SHADOW)}
    for trade in trades:
        if trade["state"] not in ("CLOSED", "OPEN", "UNRESOLVED"):
            continue
        # An open runner can already have realized one or more partial exits.
        fills = [(f.get("at"), f.get("pnl")) for f in trade["fills"]]
        if trade["state"] == "CLOSED" and not fills:
            fills.append((None, None))
        value = unrealized(trade, now)
        if trade["state"] != "CLOSED" and numeric(value) is None:
            result.unpriced.append(f"{trade.get('symbol', 'Unknown')} intraday")
        result.record(
            trade.get("track") or BASELINE,
            trade.get("opened"),
            fills,
            trade["state"] != "CLOSED",
            value,
        )
    result.intraday_total = result.combined.total
    if swing is not None:
        for mode in ("Swing", "LEAPS"):
            for variant in VARIANTS:
                result.books[f"{mode} · {variant}"] = Totals()
        for position in swing:
            if (
                position.get("instrument") != "option"
                or not position.get("option_code")
                or not position.get("option_opened")
                or not position.get("option_entry")
                or position["state"] not in ("CLOSED", "OPEN", "UNRESOLVED")
            ):
                continue
            closed = position["state"] == "CLOSED"
            fills = [(position.get("option_closed"), position.get("option_pnl"))] if closed else []
            mark = position.get("risk_mark") or {}
            at = time_or_none(mark.get("at"))
            age = (now - at).total_seconds() if at else None
            opened = time_or_none(position["option_opened"])
            pnl = numeric(mark.get("pnl"))
            bid = numeric(mark.get("bid")) or 0
            valid = (
                position["state"] == "OPEN" and opened and at and opened <= at <= now
                and pnl is not None and ("bid" not in mark or bid > 0)
                and mark.get("contract", position["option_code"]) == position["option_code"]
            )
            fresh = valid and age <= QUOTE_AGE
            if not closed and not fresh:
                label = f"{position.get('symbol') or position['option_code']} {position['mode']}"
                if valid and bid > 0 and age <= ESTIMATE_MAX_AGE and at.astimezone(ET).date() == result.today:
                    detail = (
                        f"{label} · {position['option_code']} · last bid ${bid:,.2f} "
                        f"at {at.astimezone(ET):%H:%M:%S} ET"
                    )
                    result.delayed.append((detail, round(pnl * 100)))
                else:
                    result.unpriced.append(label)
            result.record(
                f"{position['mode']} · {position['variant']}",
                position["option_opened"],
                fills,
                not closed,
                pnl if fresh else None,
            )
    return result


_STYLE = """
<style>
.qd-pl {font-variant-numeric:tabular-nums;color:#edf3ff;background:linear-gradient(110deg,#142438,#101a29);
        border:1px solid #334459;border-radius:12px;overflow:auto}
.qd-pl .numbers {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(145px,100%),1fr));gap:14px;padding:18px}
.qd-pl .marks {padding:10px 18px;border-top:1px solid #334459;color:#c2d3e5;font-size:14px;overflow-wrap:anywhere}
.qd-pl .marks .delayed {color:#ffda83}
.qd-pl .numbers div {color:#b9c9db;font-size:14px}
.qd-pl .numbers b {display:block;font-size:clamp(20px,2vw,28px);line-height:1.4}
.qd-pl b {white-space:nowrap;color:#edf3ff}
.qd-pl .gain {color:#7de2bb}
.qd-pl .loss {color:#ffabab}
.qd-pl .flat {color:#b9c9db;font-weight:500}
.qd-pl .history {max-height:260px;overflow:auto}
.qd-pl table {width:100%;border-collapse:separate;border-spacing:0;margin:0;font-size:15px}
.qd-pl table :is(th,td) {text-align:right;padding:8px 14px;border:0;border-top:1px solid #2b394c}
.qd-pl table th:first-child {text-align:left}
.qd-pl thead th {position:sticky;top:0;background:#1c2b40;color:#d8e4f4;white-space:nowrap}
.qd-pl tbody th {font-weight:500;color:#e2ebfa}
.qd-pl tbody tr:hover {background:#1b2b40}
@media (max-width:720px) {
  .qd-pl .numbers {grid-template-columns:repeat(2,1fr);gap:10px;padding:10px}
  .qd-pl table :is(th,td) {padding:8px 5px;font-size:13px}
}
</style>
"""


def _usd(cents):
    if cents is None:
        return '<b class="flat">—</b>'
    sign, color = ("+", "gain") if cents > 0 else ("−", "loss") if cents < 0 else ("", "flat")
    return f'<b class="{color}">{sign}${abs(cents) / 100:,.2f}</b>'


def _table(headers, rows):
    head = "".join(f'<th scope="col">{h}</th>' for h in headers)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def panels(trades, now, swing=None, ticker="All"):
    from rotation import BOOKS

    report = performance(trades, now, swing)
    combined = report.combined
    # Keep estimates out of the ledger, strategy statistics and live totals.
    estimate = bool(report.delayed) and len(report.delayed) == combined.missing and not combined.invalid
    open_value, total = combined.open_pnl, combined.total
    if estimate:
        open_value = combined.marked + sum(cents for _, cents in report.delayed)
        total = combined.realized + open_value
    metrics = [
        ("Estimated total P/L" if estimate else "Total P/L", total),
        ("Today · realized", combined.today),
        ("All-time realized", combined.realized),
        ("Estimated open P/L" if estimate else "Open P/L", open_value),
    ]
    cards = "".join(f"<div>{label}{_usd(value)}</div>" for label, value in metrics)
    details = ""
    if combined.missing and swing is not None:
        details = f'<div class="marks">Intraday total · all time {_usd(report.intraday_total)}'
        for label, cents in report.delayed:
            details += f'<div class="delayed">{escape(label)} · {_usd(cents)}</div>'
        details += "</div>"
    history = _table(
        ("Date (ET)", "Daily P/L", "Running P/L", "Exits"),
        (
            f'<tr><th scope="row">{day:%m/%d/%y}</th><td>{_usd(net)}</td>'
            f"<td>{_usd(running)}</td><td>{exits}</td></tr>"
            for day, net, running, exits in report.history()
        ),
    )

    def line(name, result):
        rate = f"{result.wins / result.closed:.0%}" if result.closed else "—"
        return (
            f'<tr><th scope="row">{escape("ABC paper" if name == SHADOW else name)}</th>'
            f"<td>{_usd(result.total)}</td><td>{_usd(result.today)}</td><td>{result.closed}</td>"
            f"<td>{rate}</td><td>{_usd(result.realized)}</td><td>{_usd(result.open_pnl)}</td></tr>"
        )

    headers = ("Strategy", "Net P/L", "Today realized", "Closed", "Win rate", "Realized", "Open P/L")
    books = report.books
    subset = trades
    if ticker != "All":
        subset = [t for t in trades if t["symbol"] == ticker]
        multi = None if swing is None else [t for t in swing if t.get("symbol") == ticker]
        books = performance(subset, now, multi).books
    chosen = [
        dict(t, track="Auto") for t in subset if t.get("track") in BOOKS and t["plan"].get("auto_pick") is True
    ]
    auto = performance(chosen, now).books.get("Auto", Totals())
    selection = _table(headers, [line("Automatic picks", auto)] + [line(n, books[n]) for n in BOOKS])
    others = _table(headers, [line(n, b) for n, b in books.items() if n not in BOOKS])
    active = [t for t in trades if t["state"] in ("OPEN", "PENDING", "UNRESOLVED")]
    positions = (
        _table(
            ("Ticker", "Strategy", "State", "Contract", "Open P/L"),
            (
                f'<tr><th scope="row">{escape(t["symbol"])}</th><td>{escape(t.get("track") or BASELINE)}</td>'
                f"<td>{escape(t['state'])}</td><td>{escape(t.get('contract') or '—')}</td>"
                f"<td>{_usd(round(mark * 100) if (mark := unrealized(t, now)) is not None else None)}</td></tr>"
                for t in reversed(active)
            ),
        )
        if active
        else ""
    )
    notice = []
    if report.unpriced:
        notice.append("Awaiting verified bids or resolution for " + ", ".join(report.unpriced))
    if combined.invalid:
        notice.append(f"Partial results · {combined.invalid} exits missing a time or net amount")
    return dict(
        cards=f'{_STYLE}<div class="qd-pl"><div class="numbers">{cards}</div>{details}</div>',
        days=f'<div class="qd-pl"><div class="history" tabindex="0" aria-label="Daily realized paper P/L">{history}</div></div>',
        strategy=f'<div class="qd-pl">{selection}</div>',
        other=f'<div class="qd-pl">{others}</div>',
        positions=f'<div class="qd-pl">{positions}</div>' if positions else "",
        notice=" · ".join(notice),
    )


def choices_table(scans, now):
    from rotation import SYMBOLS
    from datetime import timedelta
    from market_session import session_state

    def row(symbol):
        info = scans.get(symbol) or {}
        at = time_or_none(info.get("through"))
        ready = at and at <= now < at + timedelta(minutes=1)
        pick = info.get("pick") if ready else None
        item = (info.get("rows") or {}).get(pick) or {}
        status = item.get("status", "Waiting") if session_state(now)["status"] == "OPEN" else "Closed"
        side = {1: "CALL", -1: "PUT"}.get(item.get("side"), "")
        return (
            f'<tr><th scope="row">{symbol}</th><td>{escape(pick or "—")} {side}</td>'
            f"<td>{escape(status)}</td><td>{escape(info.get('regime', '—')) if ready else '—'}</td></tr>"
        )

    return (
        '<div class="qd-pl">'
        + _table(("Ticker", "Latest pick", "Market / signal", "Regime"), map(row, SYMBOLS))
        + "</div>"
    )
