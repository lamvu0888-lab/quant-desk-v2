"""Live standalone scans only. The automatic subset never creates a second position."""

from threading import Lock

from kli_levels import _minutes
from market_session import calendar, rth_bounds
from movement_detector import ENTRY_COOLDOWN
from profile_books import valid_atm_intent
from profile_context import cash_minutes
from profile_paper import _synchronized
from rotation import BOOKS, KINDS, MINUTE, SYMBOLS, enabled, evaluate
from target_room_ai import FLOOR
from terminal_data import positive, time_or_none
from v3_provenance import display_only, simulated_context

_lock = Lock()


def aligned_pair(journal, symbol, through, rows, revision):
    # Cache bounded returns only. A sequential scanner can compare both ETFs
    # through the preceding minute if its peer has not completed this scan yet.
    with _lock:
        _returns = vars(journal).setdefault("_rotation_returns", {})
        if symbol in ("SPY", "QQQ") and len(rows) >= 12:
            _returns[symbol] = (
                revision,
                {through - i * MINUTE: rows[-1 - i]["close"] / rows[-11 - i]["close"] - 1 for i in (0, 1)},
            )
        for end in (through, through - MINUTE):
            if all(
                k in _returns and _returns[k][0] == revision and end in _returns[k][1] for k in ("SPY", "QQQ")
            ):
                return tuple(_returns[k][1][end] for k in ("SPY", "QQQ"))


def valid_intent(symbol, track, payload, origin):
    if track not in BOOKS or not valid_atm_intent(symbol, track, payload, origin, "Rotation"):
        return False
    try:
        p = payload["plan"]
        at = time_or_none(origin)
        opened, closed = rth_bounds(p["session"])
        side = p["direction"]
        return (
            opened + 15 * MINUTE <= at <= closed - 15 * MINUTE
            and p["score"] == sum(p["component_scores"].values()) <= 100
            and p["structural_risk"]["reference"] == p["invalidation"]
            and side * (p["invalidation"] - p["stop"]) > 0
            and type(p["auto_pick"]) is bool
            and all(
                side * (v - p["trigger"]) > 0 and side * (p["tp1"] - v) >= FLOOR * side * (v - p["stop"]) > 0
                for v in (p["price"], p["entry"])
            )
        )
    except (KeyError, ValueError, TypeError, AttributeError):
        return False


def _reserve(ctx, journal, read, obs, through, scan, kind, name, row, clock, permitted):
    from decision_flow import finalize_contract
    from monitor_engine import strategy_record
    from paper_engine import valid_plan

    side = row["side"]
    plan = dict(
        symbol=ctx.ticker,
        session=str(ctx.session),
        source=ctx.price_provider,
        strategy_family="Rotation",
        setup=name,
        paper_producer="standalone",
        monitor_features=["monitor", "paper"],
        confirmed=True,
        rank_contracts=True,
        status="ENTER LONG" if side == 1 else "ENTER SHORT",
        direction=side,
        quote_at=obs["cash_at"],
        price=obs["spot"],
        entry_bar=through.isoformat(),
        price_context_ready=True,
        detected=ctx.now.isoformat(),
        regime=scan["regime"],
        hold=15,
        tp2=None,
        confirmation=row["reason"],
        component_scores=row["components"],
        auto_pick=scan["pick"] == name,
        volume_instrument=obs.get("instrument"),
        **{
            k: row[k]
            for k in ("entry", "stop", "invalidation", "trigger", "tp1", "score", "rr", "structural_risk")
        },
    )
    if not valid_plan(plan) or not permitted():
        row.update(status="Blocked", reason="Invalid plan or permission expired")
        return False
    ranked = finalize_contract(ctx, plan, read, track=name)
    rec = ranked.get("contract_recommendation") or {}
    if not rec.get("selected") or rec.get("status") != "qualified":
        row.update(
            status="Blocked", reason=rec.get("capacity_issue") or rec.get("reason") or "No qualified contract"
        )
        return False
    intent = dict(plan=strategy_record(ranked), paper_producer="standalone", paper_only=True)
    ident = f"{kind}:{ctx.ticker}:{through.isoformat()}"
    with journal.connection() as db:
        at = clock()
        if (
            not permitted()
            or not _synchronized(ctx, obs, at, require_volume=False)
            or not valid_intent(ctx.ticker, name, intent, at)
        ):
            row.update(status="Blocked", reason="Cash, risk or quote validation expired")
            return False
        if not journal._claim_entry_window(db, ctx.ticker, kind, at, ENTRY_COOLDOWN):
            row.update(status="Cooldown", reason="Already evaluated or recently reserved")
            return False
        # A later poll can see a different cash price in the same minute.
        # Keep one pre-fill selection per ticker and closed minute across restarts.
        if intent["plan"]["auto_pick"]:
            picked = journal._insert(
                db,
                f"rotation_pick:{ctx.ticker}:{through.isoformat()}",
                ctx.ticker,
                "rotation_pick",
                str(ctx.session),
                at,
                dict(ref=ident, setup=name),
            )
            if not picked:
                intent["plan"]["auto_pick"] = False
                scan.update(pick=None, reason="An earlier scan already selected this minute")
        if not journal._insert(db, ident, ctx.ticker, kind, str(ctx.session), at, intent):
            row.update(status="Cooldown", reason="Already reserved this minute")
            return False
    row.update(status="Reserved", contract=rec["selected"]["contract"], ref=ident)
    return True


def record(journal, ctx, read, payload, clock, still_allowed, *, entry_ready=None):
    obs = payload.get("_profile_shadow") or {}

    def permitted():
        return enabled() and still_allowed()

    if (
        not journal
        or ctx.ticker not in SYMBOLS
        or ctx.paused
        or ctx.preview
        or not permitted()
        or not getattr(ctx, "paper_atm_selection", False)
        or not callable(getattr(ctx, "paper_risk_clock", None))
        or not {"monitor", "paper"}.issubset(getattr(ctx, "monitor_features", ()))
        or simulated_context(ctx, read)
        or obs.get("symbol") != ctx.ticker
        or display_only(obs)
        or obs.get("simulated")
        or not _synchronized(ctx, obs, clock(), require_volume=False)
    ):
        payload["rotation"] = dict(
            reason="Entries paused" if not enabled() else "Waiting for synchronized cash data"
        )
        return False
    through = time_or_none(obs["through"])
    opened, closed = rth_bounds(ctx.session)
    bars = _minutes(cash_minutes(ctx, read), ctx.ticker, ctx.now)
    rows = []
    at = through - MINUTE
    while at >= opened and at in bars:
        rows.append(bars[at])
        at -= MINUTE
    rows.reverse()
    if not rows or rows[-1]["close"] != obs["bar"]["close"]:
        payload["rotation"] = dict(reason="Waiting for completed cash candles")
        return False
    previous = rth_bounds(calendar().previous_session(str(ctx.session)).date())[1] - MINUTE
    prior = bars.get(previous, {}).get("close")
    if not prior:
        quote = ctx.quote() or {}
        if (
            not display_only(quote)
            and quote.get("symbol", ctx.ticker) == ctx.ticker
            and time_or_none(quote.get("price_at") or quote.get("time")) == time_or_none(obs["cash_at"])
        ):
            prior = positive(quote.get("previous_close"))
    pair = aligned_pair(journal, ctx.ticker, through, rows, payload.get("scan_watchlist_revision"))
    scan = evaluate(
        ctx.ticker,
        rows,
        (through - opened) // MINUTE,
        (closed - through) // MINUTE,
        obs["spot"],
        prior=prior,
        volume=obs.get("rotation_volume"),
        gamma=payload.get("gamma_review"),
        pair=pair,
    )
    scan.update(through=through.isoformat(), instrument=obs.get("instrument"), pair=pair)
    payload["rotation"] = scan
    queued = False
    for kind, name in sorted(KINDS.items(), key=lambda item: item[1] != scan["pick"]):
        row = scan["rows"].get(name, {})
        if row.get("status") != "Confirmed":
            continue
        try:
            if _reserve(ctx, journal, read, obs, through, scan, kind, name, row, clock, permitted):
                queued = True
                # The reservation has committed; a later rank must not delay
                # its first executable-book check. No entry is made here.
                if entry_ready is not None:
                    entry_ready.set()
        except Exception as exc:
            row.update(status="Blocked", reason="Paper evaluation unavailable")
            print(f"Paper rotation {kind} unavailable for {ctx.ticker} ({type(exc).__name__}).", flush=True)
    return queued
