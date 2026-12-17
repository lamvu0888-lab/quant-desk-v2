"""Bounded execution milestones for the standalone paper worker.

Only books reaching the execution check are observable here. The first such
post-reservation quote is not evidence about earlier unobserved broker data.
"""
from instrument_universe import OCC
from option_quotes import spread_fraction
from terminal_data import numeric, time_or_none

KIND = "paper_entry_event"


def remember_book(trade, contract, row, earliest, gate):
    """Freeze the first checked post-reservation book and first passing book.

    This runs inside the existing two-venue check. No clocks, network access,
    extra book requests or database writes on the quote path.
    """
    if not trade.get("entry_audit") or row["at"] < earliest:
        return
    source = row.get("source", "Webull")
    if source not in ("Schwab", "Webull"):
        return
    receipt = time_or_none(row.get("received_at"))
    book = dict(contract=contract, source=source, quote_at=row["at"].isoformat(),
                received_at=receipt.isoformat() if receipt else None,
                spread_fraction=spread_fraction(row), gate=gate,
                **{k: numeric(row.get(k)) for k in ("bid", "ask", "bid_size", "ask_size")})
    # Passing quote checks cannot extend the frozen ranking's approval window.
    until = time_or_none((trade.get("plan", {}).get("contract_recommendation") or {}).get("expires_at"))
    if until:
        book["rank_expires_at"] = until.isoformat()
        book["rank_valid_at_receipt"] = bool(receipt and row["at"] <= receipt < until)
    pending = trade.setdefault("_entry_observations", {})
    if not trade.get("first_book_recorded"):
        pending.setdefault("first_book", book)
    if gate == "passed" and book.get("rank_valid_at_receipt", True) and not trade.get("qualified_book_recorded"):
        pending.setdefault("qualified_book", book)


def save_entry_events(journal, db, trade, at, *, reserved=False):
    """Append at most four immutable events per reservation, in the ledger transaction."""
    if not trade.get("entry_audit"):
        return
    selected = ((trade["plan"].get("contract_recommendation") or {}).get("selected") or {})
    code = selected.get("contract")
    if not isinstance(code, str) or not OCC.fullmatch(code):
        code = None
    def insert(stage, **fields):
        event = dict(version=1, ref=trade["id"], family=trade["track"], stage=stage,
                     queued_at=trade["origin"], contract=code, **fields)
        journal._insert(db, f"{KIND}:{stage}:{trade['id']}", trade["symbol"], KIND, trade["session"], at, event)
    if reserved:
        source = selected.get("source")
        insert("reserved", source=source if source in ("Webull", "Schwab") else None,
               limit_ask=numeric(selected.get("ask")))
    for stage, book in trade.pop("_entry_observations", {}).items():
        insert(stage, book=book)
        trade[stage+"_recorded"] = True
    if trade["state"] == "OPEN":
        insert("opened", opened_at=trade["opened"], quantity=trade["qty"], ask=trade["entry_ask"],
               source=trade["entry_quote_source"])
    elif trade["state"] == "SKIPPED":
        from paper_scan_health import FILL_REASONS
        reason = trade["reason"]
        if reason.removeprefix("Fill window elapsed · ") not in FILL_REASONS:
            reason = "Unclassified paper rejection"
        insert("skipped", reason=reason)

