"""Read the morning publications independently of live quotes and intraday revisions."""
from datetime import timedelta
from hashlib import sha256
from html import escape
import re

import streamlit as st

from market_session import ET, calendar, rth_bounds
from morning_capture import FEEDS, INTERVALS, SYMBOLS
from morning_levels import CASH_LABELS, price_text, watch_levels
from paper_plan_history import _validated_plan, observations_at
from terminal_data import time_or_none
from v3_provenance import display_plan

MINUTE = timedelta(minutes=1)
TICKERS = tuple(SYMBOLS)
# Streamlit hashes _read itself, not the return format of select_morning.
# Change this key when the publication fields change across a hot deployment.
PUBLICATION_FORMAT = 3
TITLES = {"A": "Bullish", "B": "Bearish", "C support": "Support bounce", "C resistance": "Resistance rejection"}


def verified_capture(plan, opened):
    """The worker keeps the attachment receipt in the result after deleting image bytes."""
    receipt = plan["context"].get("morning_charts", {})
    sample = plan["input"]
    stamp = time_or_none(receipt.get("captured_at"))
    if (receipt.get("session") == sample["session"] and receipt.get("symbol") in FEEDS[sample["symbol"]]
            and receipt.get("intervals") == list(INTERVALS)
            and re.fullmatch("[0-9a-f]{64}", str(receipt.get("digest", "")))
            and stamp and opened - 15*MINUTE <= stamp < opened - 10*MINUTE
            and stamp <= time_or_none(sample["as_of"])):
        return receipt
    return None


def select_morning(db, sql, day, opened, now):
    """Pin the earliest validated chart plan. A cash-only fallback is always labeled."""
    start = opened - 10*MINUTE
    rows = db.execute(sql("""SELECT id,session,state,updated,input,result,issue,model,created,deadline,symbol
        FROM qd_gemini_job WHERE kind='plan' AND session=? AND symbol IN ('SPX','SPY','QQQ')
        AND state='ready' AND created>=? AND created<? AND updated>=created AND updated<=?
        AND updated<? ORDER BY updated,id"""),
        (day, start.timestamp(), opened.timestamp(), now.timestamp(), opened.timestamp()))
    plans = {}
    for row in rows:
        symbol = row[-1]
        if plans.get(symbol, {}).get("capture"):
            continue
        plan = _validated_plan(row[:-1], symbol)
        if not plan or not plan["context"] or not str(plan["model"]).startswith("gpt-"):
            continue
        sample = plan["input"]
        if (sample.get("stage") != "Premarket" or display_plan(sample) or not isinstance(sample.get("levels"), dict)
                or time_or_none(sample["as_of"]) < start):
            continue
        capture = verified_capture(plan, opened)
        if capture or symbol not in plans:
            plans[symbol] = dict(at=plan["at"], source=sample["source"], model=plan["model"], levels=sample["levels"],
                                 legs=plan["legs"], context=plan["context"], capture=capture, backdrop=sample.get("backdrop"))
    return plans


@st.cache_data(ttl=305, max_entries=48, show_spinner=False)
def _read(identity, day, opened, cutoff, _journal):
    with _journal.connection() as db:
        return select_morning(db, _journal.sql, day, opened, cutoff)


def _clock(value):
    return time_or_none(value).astimezone(ET).strftime("%I:%M:%S %p").lstrip("0")


def _prior_watch(db, sql, day, gate, cutoff):
    """Display prior archived prices only. Never put these in a publication or a job."""
    from gemini_sessions import prior_opening_levels, summarize

    prior = str(calendar().previous_session(day).date())
    if gate.get("cash_session") != prior:
        return ""
    start, end = rth_bounds(prior)
    for row in observations_at(db, sql, "SPX", "paper_cash_history", prior, cutoff, 2):
        data = row["payload"]
        received, saved = time_or_none(data.get("received_at")), time_or_none(row["origin"])
        if (data.get("source") != "Schwab" or data.get("symbol") != "SPX" or data.get("session") != prior
                or data.get("label_only") is not True or data.get("complete") is not True
                or not received or not saved or not end <= received <= saved <= cutoff):
            continue
        bars = data["bars"]
        stats = summarize(bars, start, end, MINUTE)
        if stats["bars"] != stats["expected"]:
            continue
        levels = {k: stats[k] for k in ("open", "low", "high", "close")}
        if len(set(levels.values())) != gate.get("distinct_cash_levels"):
            continue
        extras = prior_opening_levels(bars, start, MINUTE, levels)
        prices = [f"Low {price_text(stats['low'])}", f"High {price_text(stats['high'])}"]
        prices.extend(f"{name} {price_text(value)}" for name, value in extras.items())
        return f"Reference only · {prior} Schwab cash · " + " · ".join(prices)
    return ""


@st.cache_data(ttl=305, max_entries=48, show_spinner=False)
def _spx_gap(identity, day, opened, cutoff, _journal):
    with _journal.connection() as db:
        receipt = db.execute(_journal.sql("""SELECT origin FROM qd25_observation
            WHERE id=? AND scope=? AND kind='abc_chart_capture' AND symbol='SPX'"""),
            (f"abc_chart_capture:{day}:SPX", day)).fetchone()
        at = time_or_none(receipt[0]) if receipt else None
        notes = []
        if at and opened - 15*MINUTE <= at < opened - 10*MINUTE and at <= cutoff:
            notes.append(f"SPX · 7 charts received at {_clock(at)} ET.")
        for row in observations_at(db, _journal.sql, "SPX", "abc_plan_gate", day, cutoff, 2):
            gate = row["payload"]
            if gate.get("phase") != "Premarket":
                continue
            count = gate.get("distinct_cash_levels")
            if type(count) is int and 0 < count < 3:
                notes.append(f"SPX had {count} distinct cash prices. The planner requires at least 3.")
                watch = _prior_watch(db, _journal.sql, day, gate, time_or_none(row["origin"]))
                if watch:
                    notes.append(watch)
            elif count == 0:
                notes.append("SPX cash history could not be verified.")
        return notes


def _level(leg, key, title):
    price = price_text(leg[key])
    label = leg[key + "_label"]
    label = CASH_LABELS.get(label, label)
    return f'<div><small>{title}</small><strong>{price}</strong><small>{escape(label)}</small></div>'


def _scenario(name, leg, watch=None):
    wait = leg["setup"] == "Wait"
    side = "wait" if wait else "up" if name in ("A", "C support") else "down"
    letter = name[0]
    levels = ""
    if wait and watch:
        observation = {"A": "Reclaim", "B": "Breakdown", "C support": "Bounce", "C resistance": "Rejection"}[name]
        neighbor = watch.next_price
        next_step = f"Next checkpoint {price_text(neighbor)}" if neighbor else "No further level on this side"
        levels = (f'<div class="mo-observe">{observation} watch · <b>{price_text(watch.price)}</b>'
                  f'<small>{next_step} · Watch only</small></div>')
    elif not wait:
        values = "".join(_level(leg, key, label) for key, label in
                         (("trigger", "Trigger"), ("invalidation", "Invalidation"), ("target", "Target")))
        levels = (f'<div class="mo-levels">{values}</div><div class="mo-checks">'
                  f'5m options flow · {escape(leg["flow"])} &nbsp; / &nbsp; Planned hold · {leg["hold_minutes"]} min</div>')
    return (f'<section class="mo-leg {side}"><div class="mo-title"><b>{letter} · {TITLES[name]}</b>'
            f'<span>{escape(leg["setup"])}</span></div>{levels}<p>{escape(leg["reason"])}</p></section>')


def _card(symbol, plan, due):
    context, capture = plan["context"], plan["capture"]
    published = _clock(plan["at"])
    late = plan["at"] > due
    if capture:
        provenance = (f'TradingView · {escape(capture["symbol"])} · 7/7 charts · {_clock(capture["captured_at"])} ET'
                      ' · 5m, 10m, 15m, 1h, 2h, 4h, 1D')
    else:
        status = context.get("morning_charts", {}).get("status")
        provenance = ("Cash data only · No complete TradingView set was used." if status in
                      ("text fallback", "no complete capture") else "TradingView chart inclusion could not be verified.")
    basis = "Spreadex gives overnight context only. " if symbol == "SPX" and capture else ""
    color = "down" if context["bias"] == "Bearish" else "up" if context["bias"] == "Bullish" else "wait"
    watches = watch_levels(plan.get("levels") or {}, plan["legs"])
    cards = "".join(_scenario(name, plan["legs"][name], watches.get(name)) for name in TITLES)
    view = plan.get("backdrop") or {}
    refs = view.get("prior_range_from_low", {})
    items = []
    if refs:
        items.append("Prior range from low")
        items.extend(f"{k} {price_text(refs[k])}" for k in ("38.2%", "50%", "61.8%") if k in refs)
    dealer = view.get("dealer")
    if dealer:
        items.append(f"Dealer GEX {dealer['gex']:+,.0f} ({dealer['scope']}) at {_clock(dealer['stamp'])} ET")
        for key, title in (("flip", "Flip"), ("call_wall", "Call wall"), ("put_wall", "Put wall")):
            if dealer["levels"].get(key):
                items.append(f"{title} {price_text(dealer['levels'][key])}")
    elif view:
        items.append("No fresh dealer snapshot")
    detail = escape(" · ".join(items))
    return f"""<div class="mo-plan">
        <div class="mo-summary"><b class="{color}">{symbol} · {escape(context['bias'])} · {escape(context['regime'])}</b>
        <span class="{'mo-late' if late else ''}">{'Late · ' if late else ''}Published {published} ET</span></div>
        <div class="mo-source{' mo-late' if not capture else ''}">{provenance}</div>
        <div class="mo-source">{basis}Cash levels from {escape(plan['source'])} · {escape(plan['model'])}</div>
        <div class="mo-source">{detail}</div>
        <p class="mo-risk"><b>Key risk</b> &nbsp; {escape(context['risk_factor'])}</p>
        <div class="mo-grid">{cards}</div></div>"""


_STYLE = """
<style>
.mo-plan {color:#dce6f3;font-size:.93rem;line-height:1.5;overflow-wrap:anywhere;container-type:inline-size}
.mo-plan .mo-summary,.mo-plan .mo-title {display:flex;align-items:baseline;justify-content:space-between;gap:4px 12px;flex-wrap:wrap}
.mo-plan .mo-summary b {font-size:1.12rem}
.mo-plan .mo-summary span,.mo-plan .mo-source,.mo-plan .mo-checks,.mo-plan small {color:#b5c4d8;font-size:.82rem}
.mo-plan .mo-source {margin-top:3px}
.mo-plan .mo-observe {margin-top:10px;padding-left:10px;border-left:2px solid #92a9c4}
.mo-plan .mo-risk {border-left:3px solid #dab779;padding:5px 12px;margin:14px 0;background:#191e27}
.mo-plan .mo-late {color:#ffca81!important}
.mo-plan .mo-grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.mo-plan .mo-leg {border:1px solid #2b394d;border-radius:10px;background:#101824;padding:15px}
.mo-plan .mo-title {font-size:1rem}
.mo-plan .mo-title span {font-weight:600;font-size:.88rem}
.mo-plan .up {color:#7cdec0}
.mo-plan .down {color:#ffa1a6}
.mo-plan .wait {color:#c4d0e2}
.mo-plan .mo-levels {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:4px;margin:12px 0}
.mo-plan .mo-levels strong,.mo-plan small {display:block}
.mo-plan .mo-levels strong {color:#f8fafc;font-size:1.08rem;font-variant-numeric:tabular-nums}
.mo-plan .mo-leg p {margin:10px 0 0;color:#d4deed}
.mo-plan p {font-size:.92rem;line-height:1.52}
@container (max-width:760px) {.mo-plan .mo-grid {grid-template-columns:1fr}}
@container (max-width:340px) {.mo-plan .mo-leg {padding:10px}.mo-plan small {font-size:.72rem}.mo-plan .mo-levels strong {font-size:.96rem}}
</style>
"""


def render_morning(journal, ticker, now, *, preview=False):
    st.subheader("ChatGPT · Premarket A/B/C", anchor=False)
    if preview:
        st.caption("Preview · The live desk shows the morning plans for SPX, SPY and QQQ here.")
        return
    day = now.astimezone(ET).date().isoformat()
    try:
        bounds = rth_bounds(day)
    except Exception:
        st.caption("The exchange calendar is unavailable. Morning plans are hidden until the session can be verified.")
        return
    if not bounds:
        st.caption(f"{day} · Exchange closed. No premarket plan is scheduled.")
        return
    opened, closed = bounds
    start, due = opened - 10*MINUTE, opened - 5*MINUTE
    if now < start:
        st.caption(f"{day} · TradingView capture starts at 9:15 a.m. ET. Planning starts at 9:20 for delivery by 9:25 a.m. ET.")
        return
    if journal is None:
        st.caption("Morning plans unavailable. Quant Desk has no connection to the shared journal.")
        return
    try:
        identity = sha256(f"{journal.dsn}\0{journal.path}".encode()).hexdigest()
        # Match the exact-day cutoff. Closed premarket windows can reuse one read for all quote ticks.
        cutoff = min(opened, now.replace(second=now.second//10*10, microsecond=0))
        plans = _read((PUBLICATION_FORMAT, identity), day, opened, cutoff, journal)
    except Exception:
        st.caption(f"{day} · Could not read the morning publications. Check the shared journal connection.")
        return
    if any("levels" not in plan for plan in plans.values()):
        # Recover a rolling upgrade without clearing another user's caches.
        try:
            with journal.connection() as db:
                plans = select_morning(db, journal.sql, day, opened, cutoff)
        except Exception:
            st.caption("Could not refresh the watch prices. Showing the saved scenario cards.")
    covered = sum(bool(p["capture"]) for p in plans.values())
    on_time = sum(bool(p["capture"]) and p["at"] <= due for p in plans.values())
    phase = "Historical morning plan" if now >= closed else "Original morning plan"
    st.caption(f"{day} · {phase} · {on_time}/3 chart plans by 9:25 a.m. ET · {7*covered}/21 TradingView charts included")
    if now >= due and on_time < 3:
        missed = [s for s in TICKERS if s not in plans or not plans[s]["capture"] or plans[s]["at"] > due]
        st.caption(f"Chart plans missing at 9:25 a.m. ET · {', '.join(missed)}.")
    if now >= opened:
        st.caption("Opening paper scenarios. Intraday revisions and current entry checks are in Trade Plan.")
    tabs = st.tabs(TICKERS, default=ticker if ticker in TICKERS else TICKERS[0], key=f"morning_{day}_{ticker}")
    for symbol, tab in zip(TICKERS, tabs):
        with tab:
            if symbol in plans:
                st.html(_STYLE + _card(symbol, plans[symbol], due))
            elif now < due:
                st.caption(f"{symbol} · Waiting for the morning plan. Scheduled by 9:25 a.m. ET.")
            else:
                st.warning(f"{symbol} · No verified premarket plan was available by 9:25 a.m. ET.")
                if symbol == "SPX":
                    try:
                        for note in _spx_gap(identity, day, opened, cutoff, journal):
                            st.caption(note)
                    except Exception:
                        st.caption("SPX upload and cash history details are unavailable.")
