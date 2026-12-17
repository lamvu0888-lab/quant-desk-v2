"""Single writer, long options only. No adapter accepts a destination."""

from uuid import uuid4
from time import perf_counter_ns
from .rules import (
    ACTIVE,
    DEFAULTS,
    EXIT,
    INFO,
    MODES,
    Reject,
    account,
    check,
    day,
    hours,
    match,
    normalize,
    number,
    ratchet,
    stricter,
    validate,
)
from paper_limits import premium_stop_hit


def initial():
    accounts = [
        account(f"MOCK-{i:03}", p, n)
        for i, (p, n) in enumerate(
            [
                ("Basic Options", 25000),
                ("Rapid Elite", 50000),
                ("Rapid Express", 10000),
                ("Advanced Options", 100000),
            ],
            1,
        )
    ]
    return dict(
        accounts={a["id"]: a for a in accounts},
        seq=0,
        cursor=0,
        mode="Observer",
        paused=[],
        policy=DEFAULTS.copy(),
        paper_limits_version=2,
        strategies={},
        orders={},
        seen={},
        halt=False,
        session="",
        connected=False,
        source_ok=True,
        incidents=0,
    )


class MockDX:
    def __init__(self, state=None):
        self.d = state or initial()
        # Upgrade the factory pair once. Retain tighter explicit overrides,
        # strategy settings, account restrictions and all prior positions.
        if self.d.get("paper_limits_version", 1) < 2:
            limits = self.d["policy"]
            if limits.get("daily") == 1000 and limits.get("debit") == 3000:
                limits.update(daily=None, debit=None)
            self.d["paper_limits_version"] = 2
        self.book = {}
        self.events = []
        self.t = 0

    def event(self, kind, acct="", **fields):
        self.d["cursor"] += 1
        self.events.append(
            dict(idx=self.d["cursor"], at=self.t, event=kind, account=acct, **fields)
        )

    def active(self, name):
        return [
            o
            for o in self.d["orders"].values()
            if o["account"] == name and o["status"] in ACTIVE
        ]

    def mode(self, value):
        check(value in MODES, "external locked")
        if value != self.d["mode"]:
            for s in self.d["seen"].values():
                s["_manual"] = s["_auto"] = False
            for name in self.d["accounts"]:
                self.cancel_entries(name)
            self.d["mode"] = value
            self.event("MODE", value=value)

    def status(self, o, value, reason=""):
        o["status"] = value
        self.event(
            value,
            o["account"],
            order=o["id"],
            signal=o["signal_id"],
            reason=reason,
            code=o["code"],
        )

    def cancel_entries(self, name, pos=None):
        for o in self.active(name):
            if (
                o["buy"]
                and (pos is None or o["position_id"] == pos)
                and o["status"] != "UNKNOWN"
            ):
                self.status(o, "CANCELLED", "cancel remaining entry")

    def metrics(self, a):
        value = 0
        for p in a["positions"].values():
            q = self.book.get(p["code"])
            if q and self.fresh(q, self.d["policy"]):
                p["mark"] = q["bid"]
            value += p["qty"] * 100 * p["mark"]
        a["equity"] = round(a["cash"] + value, 2)
        a["buying_power"] = round(
            a["cash"]
            - sum(
                o["left"] * (o["limit"] * 100 + o["fee"])
                for o in self.active(a["id"])
                if o["buy"]
            ),
            2,
        )
        ratchet(a)

    def fresh(self, q, l):
        return bool(
            q
            and number(q.get("at"), 1, 1e15)
            and 0 <= self.t - q["at"] <= l["age"]
            and number(q.get("bid"), 0.001)
            and number(q.get("ask"), q["bid"])
            and all(
                type(q.get(k)) is int and q[k] >= 0 for k in ("bid_size", "ask_size")
            )
        )

    def receive(self, s):
        validate(s)
        check(s["signal_id"] not in self.d["seen"], "duplicate signal")
        check(s["seq"] == self.d["seq"] + 1, "sequence")
        check(all(n in self.d["accounts"] for n in s["accounts"]), "account")
        self.d["seq"] = s["seq"]
        self.d["seen"][s["signal_id"]] = s
        self.event(
            "SIGNAL",
            signal=s["signal_id"],
            action=s["action"],
            strategy=s["strategy"],
            created=s["created"],
            market_time=s["market_time"],
        )

    def execute(self, sid, name, manual=False):
        s = self.d["seen"][sid]
        check(
            name in s["accounts"] and name not in s.get("_handled", []),
            "duplicate or wrong account",
        )
        s.setdefault("_handled", []).append(name)
        try:
            check(s["action"] not in INFO, "information only")
            check(
                self.d["mode"] == ("Mock Manual" if manual else "Mock Automatic"),
                "mode",
            )
            check(self.d["connected"], "disconnected")
            check(
                0 <= self.t - s["created"] <= s["signal_validity_seconds"] * 1000,
                "expired",
            )
            a = self.d["accounts"][name]
            pos = s["position_id"]
            code = normalize(s["instrument_id"])
            if s["action"] in ("CANCEL_ENTRY", "MODIFY_ORDER"):
                o = self.d["orders"][s["order"]]
                check(
                    o["account"] == name
                    and o["code"] == code
                    and o["position_id"] == pos,
                    "order mismatch",
                )
                self.amend(o, None if s["action"] == "CANCEL_ENTRY" else s["limit"])
                return
            if s["action"] in EXIT:
                p = a["positions"].get(pos)
                check(
                    (p and p["code"] == code)
                    or (
                        not p
                        and any(
                            o["position_id"] == pos and o["code"] == code
                            for o in self.active(name)
                        )
                    ),
                    "position mismatch",
                )
                self.cancel_entries(name, pos)
                if p:
                    self.close(
                        a,
                        p,
                        s["rationale"],
                        s["quantity"]
                        if s["action"] in ("PARTIAL_EXIT", "SELL_TO_CLOSE")
                        else p["qty"],
                        s,
                    )
                return
            l = self.limits(s, a)
            price = (
                s["maximum_entry_price"]
                if s["order_type"] in ("MARKET", "STOP")
                else s.get("limit", s["maximum_entry_price"])
            )
            check(number(price, 0.01, s["maximum_entry_price"]), "limit price")
            check(
                pos not in a["positions"]
                and not any(o["position_id"] == pos for o in self.active(name)),
                "existing position",
            )
            begin = perf_counter_ns()
            self.metrics(a)
            self.verify(a, s, price, s["quantity"], l)
            self.event(
                "VERIFIED",
                name,
                signal=sid,
                microseconds=round((perf_counter_ns() - begin) / 1000, 3),
            )
            self.submit(a, s, True, price, s["quantity"], l)
        except (KeyError, TypeError, ValueError) as e:
            self.event(
                "EXPIRED" if str(e) == "expired" else "REJECTED",
                name,
                signal=sid,
                reason=str(e) if isinstance(e, Reject) else "invalid request",
            )

    def limits(self, s, a):
        return stricter(
            self.d["policy"], a["limits"], self.d["strategies"].get(s["strategy"], {})
        )

    def verify(self, a, s, limit, qty, l, skip=None):
        check(
            not any(o["status"] == "UNKNOWN" for o in self.d["orders"].values()),
            "unknown order",
        )
        check(
            self.d["connected"]
            and self.d["source_ok"]
            and not self.d["halt"]
            and self.d["mode"] in MODES[2:],
            "offline or halted",
        )
        check(
            a["status"] == "ACTIVE" and s["strategy"] not in self.d["paused"],
            "restricted",
        )
        start, end = hours(day(self.t))
        check(start <= self.t < end - 1000, "outside entry session")
        check(
            0
            <= self.t - s["created"]
            <= min(l["ttl"], s["signal_validity_seconds"] * 1000),
            "expired",
        )
        check(0 <= self.t - s["market_time"] <= l["age"], "stale reference")
        check(
            s["underlying"] in a["symbols"] and s["order_type"] in a["types"],
            "permissions",
        )
        q = self.book.get(normalize(s["instrument_id"]))
        match(s, q, self.t)
        check(self.fresh(q, l), "stale quote")
        check(min(q["bid_size"], q["ask_size"]) >= l["liquidity"], "liquidity")
        check(q["ask"] - q["bid"] <= l["spread"] + 1e-8, "spread")
        allowed = min(
            s["maximum_entry_price"],
            s["reference_ask"] + l["slip"],
            s["reference_ask"] * (1 + l["pct"] / 100),
        )
        check(q["ask"] <= allowed + 1e-8, "slippage")
        side = 1 if s["contract"]["option_type"] == "CALL" else -1
        x = q["spot"]
        risk = side * (x - s["stop"])
        check(
            q["regime"] == s["regime"] and q["regime"] and q["regime"] != "UNKNOWN",
            "regime",
        )
        check(
            number(x, 0.01)
            and risk > 0
            and side * (s["target"] - x) > 0
            and side * (s["target"] - x) >= risk * l["rr"],
            "structure or room",
        )
        check(
            side * (s["underlying_price"] - x)
            <= s["underlying_price"] * l["adverse"] / 100,
            "adverse move",
        )
        check(s["score"] >= l["score"], "entry score")
        pending = [o for o in self.active(a["id"]) if o != skip]
        check(not any(o["status"] == "UNKNOWN" for o in pending), "unknown state")
        positions = a["positions"].values()
        check(
            all(self.fresh(self.book.get(p["code"]), l) for p in positions),
            "stale exposure",
        )
        size = sum(p["qty"] for p in positions) + sum(
            o["left"] for o in pending if o["buy"]
        )
        check(size + qty <= l["contracts"], "contract exposure")
        booked = sum(
            o["left"] * (o["limit"] * 100 + 2 * o["fee"]) for o in pending if o["buy"]
        )
        cost = qty * (limit * 100 + 2 * l["fee"])
        check(
            (s["risk_budget"] is None or cost <= s["risk_budget"])
            and cost + booked <= a["cash"],
            "buying power or risk budget",
        )
        check(
            l["debit"] is None
            or cost + booked + sum(p["qty"] * p["entry"] * 100 for p in positions)
            <= l["debit"],
            "debit",
        )
        room = (
            a["room"]
            if l["daily"] is None
            else min(a["room"], l["daily"] + min(0, a["today"]))
        )
        # Reserve complete loss of the long premium, including outstanding orders.
        check(
            cost
            + booked
            + sum(p["qty"] * (p["mark"] * 100 + l["fee"]) for p in positions)
            < room,
            "loss tolerance",
        )
        return allowed

    def submit(self, a, s, buy, limit, qty, l):
        if s["order_type"] in ("STOP", "STOP_LIMIT"):
            check(number(s.get("trigger"), 0.01), "stop trigger")
        code = normalize(s["instrument_id"])
        oid = uuid4().hex
        o = dict(
            id=oid,
            signal_id=s["signal_id"],
            account=a["id"],
            position_id=s["position_id"],
            code=code,
            buy=buy,
            status="PREPARED",
            left=qty,
            qty=qty,
            limit=limit,
            fee=l["fee"],
            created=self.t,
            ack=self.t + l["delay"],
            type=s["order_type"],
            trigger=s.get("trigger")
            if s["order_type"] in ("STOP", "STOP_LIMIT")
            else None,
            reason=s["rationale"],
            strategy=s["strategy"],
            reference=s["reference_ask" if buy else "reference_bid"],
        )
        self.d["orders"][oid] = o
        self.status(o, "PREPARED")
        self.status(o, "SUBMITTED")
        return o

    def amend(self, o, limit):
        check(o["status"] in ACTIVE and o["status"] != "UNKNOWN", "not working")
        if limit is None:
            self.status(o, "CANCELLED")
            return
        check(
            o["type"] in ("LIMIT", "STOP_LIMIT")
            and number(limit, 0.01)
            and (not o["buy"] or limit <= o["limit"]),
            "no chasing",
        )
        o["limit"] = limit
        self.event("MODIFIED", o["account"], order=o["id"], price=limit)

    def close(self, a, p, reason, qty=None, s=None):
        self.cancel_entries(a["id"], p["id"])
        for o in self.active(a["id"]):
            if not o["buy"] and o["position_id"] == p["id"]:
                if o["status"] == "UNKNOWN" or o.get("protective"):
                    return
                self.status(o, "CANCELLED", "superseded")
        l = self.limits(p["signal"], a)
        if s is None or s.get("action") == "EMERGENCY_EXIT":
            s = dict(
                p["signal"],
                order_type="MARKET",
                reference_bid=p["mark"],
                rationale=reason,
            )
            protective = True
        else:
            protective = False
        limit = s.get("limit") if s["order_type"] in ("LIMIT", "STOP_LIMIT") else 0
        check(
            number(limit) and (limit or s["order_type"] in ("MARKET", "STOP")),
            "exit limit",
        )
        o = self.submit(a, s, False, limit, min(qty or p["qty"], p["qty"]), l)
        o["protective"] = protective

    def stop(self, name=None, reason="emergency"):
        if not name:
            self.d["halt"] = True
        for a in self.d["accounts"].values():
            if name and a["id"] != name:
                continue
            if a["status"] == "ACTIVE":
                a["status"] = "HALTED"
            self.cancel_entries(a["id"])
            for p in a["positions"].values():
                self.close(a, p, reason)
            self.event("EMERGENCY", a["id"], reason=reason)

    def recover(self):
        self.d["connected"] = False
        for s in self.d["seen"].values():
            s["_manual"] = s["_auto"] = False
        self.mode("Observer")
        for a in self.d["accounts"].values():
            self.cancel_entries(a["id"])
            for o in self.active(a["id"]):
                if o["status"] == "UNKNOWN":
                    self.status(o, "CANCELLED", "local atomic ledger reconciliation")
            for p in a["positions"].values():
                self.close(a, p, "recovery")
        self.event("RECOVERED")

    def fill(self, a, o, q, n, price):
        pid = o["position_id"]
        s = self.d["seen"][o["signal_id"]]
        cost = n * o["fee"]
        if o["buy"]:
            p = a["positions"].setdefault(
                pid,
                dict(
                    id=pid,
                    code=o["code"],
                    signal=s,
                    entry=0,
                    qty=0,
                    opened=self.t,
                    mark=q["bid"],
                    profit=0,
                    high=q["bid"],
                    strategy=s["strategy"],
                ),
            )
            p["entry"] = (p["entry"] * p["qty"] + price * n) / (p["qty"] + n)
            p["qty"] += n
            a["cash"] -= n * price * 100 + cost
            kind = "OPENED"
        else:
            p = a["positions"][pid]
            p["qty"] -= n
            a["cash"] += n * price * 100 - cost
            pnl = round(
                n * (price - p["entry"]) * 100 - cost - n * p.get("entry_fee", 0.65), 2
            )
            a["realized"] = round(a["realized"] + pnl, 2)
            p["profit"] = round(p["profit"] + pnl, 2)
            a["by_day"][day(self.t)] = round(a["by_day"].get(day(self.t), 0) + pnl, 2)
            kind = "REDUCED" if p["qty"] else "CLOSED"
            if not p["qty"]:
                del a["positions"][pid]
                a["results"].append(p["profit"])
        if o["buy"]:
            p["entry_fee"] = o["fee"]
        a["cash"] = round(a["cash"], 2)
        o["left"] -= n
        self.status(o, "PARTIAL" if o["left"] else "FILLED")
        self.event(
            kind,
            a["id"],
            order=o["id"],
            signal=o["signal_id"],
            position=pid,
            qty=n,
            code=o["code"],
            strategy=o["strategy"],
            price=price,
            bid=q["bid"],
            ask=q["ask"],
            fee=cost,
            side="entry" if o["buy"] else "exit",
            slip=round((price - o["reference"]) * (1 if o["buy"] else -1), 4),
            pnl=p["profit"] if kind == "CLOSED" else None,
            reason=o["reason"],
            latency=self.t - o["created"],
        )

    def work(self, a, o):
        if o["status"] == "UNKNOWN":
            return
        s = self.d["seen"][o["signal_id"]]
        l = self.limits(s, a)
        buy = o["buy"]
        if o["status"] == "SUBMITTED":
            if self.t - o["created"] > max(2000, l["delay"] + 1000):
                self.status(o, "UNKNOWN", "ack missing")
                o["unknown_since"] = self.t
                a["status"] = "UNKNOWN"
                return
            if self.t < o["ack"]:
                return
            self.status(o, "ACKNOWLEDGED")
            self.status(o, "WORKING")
        q = self.book.get(o["code"])
        if self.t - o["created"] > l["wait"] and not o.get("protective"):
            self.status(o, "CANCELLED", "timeout")
            return
        try:
            if buy:
                cap = self.verify(a, s, o["limit"], o["left"], l, o)
            else:
                check(o["position_id"] in a["positions"], "already closed")
                match(s, q, self.t)
                check(self.fresh(q, l), "no fresh exit quote")
            base = q["ask" if buy else "bid"]
            if o["trigger"] and not o.get("triggered"):
                if base < o["trigger"] if buy else base > o["trigger"]:
                    return
                o["triggered"] = True
            price = round(base + (1 if buy else -1) * l["extra"], 2)
            if not buy and not o.get("protective") and o["type"] in ("STOP", "MARKET"):
                # Resubmit as a protective market exit only on structural, premium or emergency events.
                floor = max(
                    o["reference"] - l["slip"], o["reference"] * (1 - l["pct"] / 100)
                )
                if price < floor:
                    self.status(o, "REJECTED", "exit slippage")
                    return
            if price <= 0 or (
                price > min(cap, o["limit"]) + 1e-8 if buy else price < o["limit"]
            ):
                return
            k = "ask_size" if buy else "bid_size"
            n = min(o["left"], q[k])
            if not n:
                return
            q[k] -= n
            self.fill(a, o, q, n, price)
        except Reject as exc:
            if buy:
                self.status(o, "REJECTED", str(exc))
            elif not o.get("warned"):
                self.event("EXIT BLOCKED", a["id"], order=o["id"], reason=str(exc))
                o["warned"] = True
                a["status"] = "HALTED"

    def tick(self, t, quotes=None):
        check(t >= self.t, "clock reversal")
        self.t = t
        if quotes is not None:
            for code, q in quotes.items():
                if q["at"] > self.book.get(code, {}).get("at", 0):
                    self.book[code] = q
        date = day(t)
        start, end = hours(date)
        changed = self.d["session"] != date
        for name, a in self.d["accounts"].items():
            for o in self.active(name):
                if o["status"] == "UNKNOWN" and t - o.get("unknown_since", t) >= 1000:
                    # In this in-process adapter all actual fills are in the same atomic transaction.
                    self.status(
                        o, "CANCELLED", "reconciled after missing acknowledgment"
                    )
                    self.event("RECONCILED", name, order=o["id"])
                    a["status"] = "HALTED"
                    for p in a["positions"].values():
                        self.close(a, p, "reconcile")
            if changed:
                if self.d["session"]:
                    ratchet(a, True)
                    if a["positions"]:
                        self.stop(name, "overnight incident")
                a["opening"] = a["equity"]
            self.metrics(a)
            daily = stricter(self.d["policy"], a["limits"])["daily"]
            if a["room"] <= 0 or (daily is not None and a["today"] <= -daily):
                if not a.get("breached"):
                    a["breached"] = True
                    self.stop(name, "loss limit")
                    a["status"] = "BREACH"
            if t >= end:
                self.cancel_entries(name)
            if a["status"] == "BREACH" and not a.get("breached"):
                self.stop(name, "drawdown")
            for p in list(a["positions"].values()):
                s = p["signal"]
                q = self.book.get(p["code"])
                side = 1 if s["contract"]["option_type"] == "CALL" else -1
                x = s["exit"]
                reason = None
                if t >= end - 1000 or t < start:
                    reason = "session end"
                elif not self.d["connected"] or not self.d["source_ok"]:
                    reason = "connection lost"
                elif not self.fresh(q, self.limits(s, a)):
                    reason = "stale market"
                elif premium_stop_hit(p["entry"], q["bid"]):
                    reason = "30% premium"
                elif side * (q["spot"] - s["stop"]) <= 0:
                    reason = "structure"
                elif side * (q["spot"] - s["target"]) >= 0:
                    reason = "target"
                elif t - p["opened"] >= x.get("hold_ms", 900000):
                    reason = "time"
                else:
                    p["high"] = max(p["high"], q["bid"])
                    if x.get("trail") and q["bid"] <= p["high"] * (1 - x["trail"]):
                        reason = "trail"
                if reason:
                    self.close(a, p, reason)
            for o in self.active(name):
                if o["status"] not in ACTIVE:
                    continue
                self.work(a, o)
                self.metrics(a)
            if a["room"] <= 0 and not a.get("breached"):
                a["breached"] = True
                self.stop(name, "drawdown")
            if t >= end:
                ratchet(a, True)
        self.d["session"] = date
