"""Private, point-in-time evidence from standalone paper ranking attempts."""
from collections import Counter
from datetime import timedelta
from time import perf_counter

from contract_sources import SCHWAB_CHAIN_ISSUES, broker_attribution_issue, broker_route_gate, reported_quote_source
from instrument_universe import OCC
from option_quotes import EXECUTION_QUOTE_SECONDS, spread_fraction
from terminal_data import numeric, time_or_none
from v3_movement import enabled

KIND = "paper_rank_attempt"
SOURCES = ("Webull", "Schwab", "Tradytics")

MAX_EVALUATED_BOOKS = 96
MAX_ROUTING_BOOKS = 96
SAFE_ISSUES = {
    "Broker quote coverage unavailable.", "Waiting for chain", "Chain was not available at the decision timestamp.",
    "Mismatched chain identity.", "UNAVAILABLE", "COOLDOWN", "DELAYED OR UNVERIFIED", "CHAIN UNAVAILABLE",
    "SYMBOL UNAVAILABLE", "ACCESS DENIED", "WEBULL UNAVAILABLE", "AUTH REQUIRED", "PREVIEW DATA", "READ ERROR",
}


def _issue(status):
    return status if status in SAFE_ISSUES else "Other chain error" if status else None


def _stamp(value):
    at = time_or_none(value)
    return at.isoformat() if at else None


def _code(row):
    value = row.get("contract")
    if isinstance(value, str):
        code = value.replace(" ", "").upper()
        if OCC.fullmatch(code):
            return code
    return None


def _book(row, as_of):
    market = time_or_none(row.get("quote_at"))
    received = time_or_none(row.get("received_at"))
    return {"contract": _code(row), "source": row.get("source") if row.get("source") in SOURCES else None,
            "quote_at": _stamp(market), "received_at": _stamp(received),
            "quote_age_seconds": (as_of-market).total_seconds() if market else None,
            "spread_fraction": spread_fraction(row),
            "known_at_decision": market <= received <= as_of if market and received else None,
            **{key: numeric(row.get(key)) for key in ("bid", "ask", "bid_size", "ask_size", "multiplier",
                                                       "delay_minutes", "feed_delay_minutes")}}


def _sample(rows, codes, limit, broad, *, source=None):
    """Prioritize the named series on each venue, then fill any permitted sample."""
    picked = []
    picked_ids = set()
    seen = set()
    for row in rows:
        if len(picked) >= limit:
            break
        key = (_code(row), source or row.get("source"))
        if key[0] in codes and key not in seen:
            picked.append(row)
            picked_ids.add(id(row))
            seen.add(key)
    if broad and len(picked) < limit:
        for row in rows:
            if id(row) not in picked_ids:
                picked.append(row)
            if len(picked) >= limit:
                break
    return picked


class RankAttempt:
    """Hold references until all decisions finish. Never record raw broker payloads or exceptions."""
    def __init__(self, plan, displayed, ctx):
        as_of = self.as_of = ctx.now
        self.symbol = ctx.ticker
        self.right = "call" if plan.get("direction") == 1 else "put"
        self.max_age = min(ctx.option_max_age, EXECUTION_QUOTE_SECONDS)
        self.paused = ctx.paused
        self.routes = list(getattr(ctx, "paper_display_chain_reads", ()))
        self.broad = (plan["status"] != "GET READY" and "history" in (getattr(ctx, "monitor_features", ()) or ())
                      and enabled("RECORD"))
        self.listing_routes = {}
        self.rows = []
        self.listings = []
        self.result = {"version": 4, "decision_at": as_of.isoformat(), "entry_status": plan["status"],
                       "setup": plan.get("setup"), "score": numeric(plan.get("score")),
                       "displayed": _book(displayed, as_of) if displayed else None,
                       "status":"interrupted", "gate":None, "started_at":None, "finished_at":None}

    def start(self, at):
        self.started = at
        self.timer = perf_counter()
        self.result["started_at"] = at.isoformat()
        # This wall-clock interval includes work before ranking (for example chain
        # acquisition). Keep it distinct from monotonic rank-only elapsed_ms.
        wait = (at - self.as_of).total_seconds()
        self.result["pre_rank_wait_ms"] = round(1000 * wait, 3) if wait >= 0 else None

    def finish(self, rank):
        # Derive elapsed time from a local clock. Never consult the worker's risk or
        # broker clock a second time solely to produce an audit observation.
        elapsed = perf_counter() - self.timer
        completed = self.started + timedelta(seconds=elapsed)
        selected = rank.get("selected") or {}
        self.result.update(status=rank["status"], finished_at=_stamp(completed),
                           elapsed_ms=round(1000 * elapsed, 3),
                           decision_to_finish_ms=(round(1000 * ((self.started - self.as_of).total_seconds() + elapsed), 3)
                                                  if self.started >= self.as_of else None),
                           best_rejected_reward_risk=numeric((rank.get("diagnostics") or {}).get("best_rejected_reward_risk")),
                           gate=rank.get("reason") if rank["status"] != "qualified" else None,
                           rank_version=rank.get("version"), rank_mode=rank.get("mode"), cash_spot=numeric(rank.get("spot")),
                           selected_expires_at=_stamp(rank.get("expires_at")) if selected else None,
                           selected_contract=_code(selected), selected_source=selected.get("source"),
                           capacity=numeric(rank.get("daily_capacity")), capacity_verified=rank.get("daily_capacity_verified"),
                           capacity_at=_stamp(rank.get("capacity_checked_at")), capacity_gate=rank.get("capacity_issue"))

    def observe(self, feed, source, expiry, stage, outcome):
        # Keep references only on the ranking path. Extract evidence after the intent decision.
        self.routes.append((feed, source, expiry, stage, outcome))

    def link_listing(self, feed, source, expiry, summary):
        for index in reversed(range(len(self.routes))):
            observed, venue, requested, stage, _ = self.routes[index]
            if observed is feed and venue == source and requested == expiry and stage != "decision read":
                self.listing_routes[index] = summary
                return

    def _route_record(self, index, feed, source, expiry, stage, outcome, *, raw, rows, sample):
        meta = feed.snapshot.meta if feed.snapshot else {}
        receipt = _stamp(feed.snapshot.received_at) if feed.snapshot else None
        listing = self.listing_routes.get(index, {})
        issuer_status = _issue(getattr(feed.error, "status", None))
        rejected = meta.get("chain_rejections")
        issues = ({key: count for key, count in rejected.items()
                   if key in SCHWAB_CHAIN_ISSUES and type(count) is int and count > 0}
                  if source == "Schwab" and isinstance(rejected, dict) else {})
        state = ("provider error" if feed.error else "loading" if feed.loading and not feed.snapshot else
                 "no snapshot" if not feed.snapshot else "empty snapshot" if not raw else "snapshot")
        books = []
        for row in sample:
            book = _book({**row, "source":source, "quote_at":row.get("updated_at"), "received_at":receipt,
                          "feed_delay_minutes":meta.get("delay_minutes")}, self.as_of)
            book["reported_source"] = reported_quote_source(row)
            book["provenance_gate"] = (broker_attribution_issue(meta, source) or broker_attribution_issue(row, source)
                                       if source in ("Webull", "Schwab") else None)
            if outcome == "unusable":
                book["routing_gate"] = broker_route_gate(feed, row, self.symbol, expiry, self.right, self.as_of,
                                                         self.max_age, self.paused)
            books.append(book)
        return {"expiry":expiry, "side":self.right, "source":source if source in SOURCES else None,
                "reported_source":reported_quote_source(meta), "chain_rejections":issues,
                "provenance_gate":broker_attribution_issue(meta, source) if source in ("Webull", "Schwab") else None,
                "stage":stage, "routing_outcome":outcome, "sent_to_ranker":bool(listing),
                "assessed":listing.get("assessed", 0), "duplicate_skips":listing.get("duplicate_skips", 0), "snapshot_state":state, "issue":issuer_status,
                "receipt_at":receipt, "returned":len(raw), "matching_side":len(rows),
                "recorded_books":len(books), "omitted_matching_books":len(rows)-len(books),
                "books":books}

    def _routing_records(self, codes):
        samples = []
        remaining = MAX_ROUTING_BOOKS
        for index, route in enumerate(self.routes):
            feed, source, _, _, outcome = route
            raw = feed.rows
            rows = [row for row in raw if row.get("type") == self.right]
            listing = self.listing_routes.get(index, {})
            preserve = outcome in ("unusable", "display input") or bool(listing.get("duplicate_skips") or listing.get("issue"))
            picked = _sample(rows, codes, remaining, False, source=source) if preserve else []
            samples.append((route, raw, rows, preserve, picked))
            remaining -= len(picked)
        records = []
        for index, (route, raw, rows, preserve, picked) in enumerate(samples):
            if preserve and self.broad and remaining:
                ids = {id(row) for row in picked}
                for row in rows:
                    if id(row) not in ids:
                        picked.append(row)
                        remaining -= 1
                        if not remaining:
                            break
            records.append(self._route_record(index, *route, raw=raw, rows=rows, sample=picked))
        return records

    def record(self):
        books = []
        completed = time_or_none(self.result.get("quote_check_at"))
        cash_expires = time_or_none(self.result.get("cash_expires_at"))
        lifetime = self.result.get("option_lifetime_seconds")
        codes = {self.result.get("selected_contract"), (self.result.get("displayed") or {}).get("contract")}
        rejected = [row for row in self.rows if not row["eligible"]]
        representative = next((row for row in rejected if row.get("reason") == self.result.get("gate")),
                              rejected[0] if rejected else None)
        if representative is not None:
            codes.add(_code(representative))
        elif any(outcome == "unusable" for _, _, _, _, outcome in self.routes):
            code = next((_code(row) for feed, _, _, _, outcome in self.routes if outcome == "unusable"
                         for row in feed.rows if row.get("type") == self.right and _code(row)), None)
            codes.add(code)
        # Preserve both venues for ATM and the adjacent OTM series even if many
        # farther-out quotes were rejected for a different reason. Keep the
        # original selected, displayed and representative codes first.
        codes.discard(None)
        near = set()
        spot = self.result.get("cash_spot")
        if self.result.get("rank_mode") == "paper_atm" and spot and spot > 0:
            from contract_recommendation import _near_money_strike
            side = 1 if self.right == "call" else -1
            near = {code for row in self.rows if (code := _code(row)) and (strike := numeric(row.get("strike")))
                    and _near_money_strike(self.symbol, spot, strike, side)}
        ordered = self.rows
        if near:
            ordered = sorted(self.rows, key=lambda r: 0 if _code(r) in codes else 1 if _code(r) in near else 2)
            codes.update(near)
        for row in _sample(ordered, codes, MAX_EVALUATED_BOOKS, self.broad):
            book = _book(row, self.as_of)
            book.update(delay_minutes=row.get("raw_delay_minutes"), reported_source=row.get("reported_source"),
                        feed_delay_minutes=row.get("feed_delay_minutes"))
            at = time_or_none(book["quote_at"])
            expires = at + timedelta(seconds=lifetime) if at and lifetime is not None else None
            book.update(near_money=_code(row) in near if self.result.get("rank_mode") == "paper_atm" else None,
                        strike=numeric(row.get("strike")), requested_expiry=row.get("expiry"), observed_expiry=row.get("observed_expiry"),
                        eligible=row["eligible"], option_expires_at=_stamp(expires),
                        option_expired_at_completion=(expires <= completed) if expires and completed else None,
                        gate=None if row["eligible"] else row.get("reason"),
                        **{k:numeric(row.get(k)) for k in ("quantity", "risk_reward", "risk_per_contract",
                                                            "expected_net", "target_net", "fee_per_side")})
            for checked in ("price_check", "size_rejection"):
                if checked in row:
                    book[checked] = row[checked]
            books.append(book)
        listings = []
        for row in self.listings:
            listings.append({"expiry":row["expiry"], "source": row["source"] if row["source"] in SOURCES else None,
                             "cache_only":bool(row.get("cache_only")),
                             "receipt_at":row.get("receipt_at"), "issue":_issue(row.get("issue")),
                             "reported_source":row.get("reported_source"), "provenance_gate":row.get("provenance_gate"),
                             "returned":row.get("normalized_returned"),
                             **{k:numeric(row.get(k)) for k in ("series_discovered", "series_requested", "matching_side", "duplicate_skips", "assessed",
                                                               "feed_delay_minutes", "eligible")}})
        return {**self.result, "routing":self._routing_records(codes),
                "detail_scope":"bounded history" if self.broad else "execution evidence",
                "evaluated_book_limit":MAX_EVALUATED_BOOKS, "routing_book_limit":MAX_ROUTING_BOOKS,
                "near_money_gates":dict(Counter(row.get("reason") for row in rejected if _code(row) in near)),
                "evaluated_gates":dict(Counter(row.get("reason") for row in rejected)),
                "cash_expired_at_completion":cash_expires <= completed if cash_expires and completed else None,
                "listings":listings, "evaluated_count":len(self.rows), "recorded_evaluated_count":len(books),
                "omitted_evaluated_count":len(self.rows)-len(books), "evaluated":books,
                "universe_coverage":"unverified", "coverage_scope":"Series evaluated by this ranking attempt"}
