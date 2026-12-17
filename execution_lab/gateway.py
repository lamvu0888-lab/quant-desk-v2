"""Run with python -m execution_lab.gateway. No inbound network interface beyond loopback."""

import asyncio, base64, json, os, re, secrets, time
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed
from backtest_lab.store import encode
from .engine import MockDX
from .rules import RULES, SIZES, INFO, TYPES, account, check, day, policy, Reject
from .feed import clock_start, universe, quotes, ticket, paper_rows, project
from .store import journal, Log, notify


def wall():
    return time.time_ns() // 1000000


class Channel:
    def __init__(self, key, challenge):
        self.cipher = AESGCM(key)
        self.challenge = challenge
        self.rx = self.tx = 0

    def aad(self, side, n):
        return f"QD1/{self.challenge}/{side}/{n}".encode()

    def send(self, data):
        nonce = secrets.token_bytes(12)
        self.tx += 1
        return nonce + self.cipher.encrypt(
            nonce, encode(data).encode(), self.aad("server", self.tx)
        )

    def read(self, data):
        if not isinstance(data, bytes):
            raise Reject("binary frame required")
        msg = json.loads(
            self.cipher.decrypt(data[:12], data[12:], self.aad("client", self.rx + 1))
        )
        self.rx += 1
        check(type(msg) is dict and abs(msg["sent"] - wall()) < 4000, "stale command")
        return msg


SCENARIOS = ("Normal", "Thin", "Wide", "Outage", "Surge", "Collapse", "Chop")


def command(e, m, paper=False):
    d = e.d
    op = m["op"]
    if op == "mode":
        e.mode(m["value"])
    elif op == "scenario":
        check(not paper and m["value"] in SCENARIOS, "scenario")
        d["scenario"] = m["value"]
        e.event("SCENARIO", value=m["value"])
    elif op == "ticket":
        check(not paper and d["mode"] != "OFF", "synthetic disabled")
        check(m.get("position") is None or isinstance(m["position"], str), "position")
        check(
            m.get("action")
            in (None, "SELL_TO_CLOSE", "FULL_EXIT", "WAIT", "GET_READY", "AVOID"),
            "action",
        )
        s = ticket(
            e,
            m["code"],
            m["accounts"],
            m["qty"],
            m.get("action"),
            m["type"],
            m.get("limit"),
            m.get("trigger"),
            m.get("position"),
        )
        e.receive(s)
    elif op in ("ack", "execute"):
        sid = m["id"]
        s = d["seen"][sid]
        if op == "ack":
            check("_receipt" not in s, "duplicate receipt")
            check(
                type(m["received"]) is int and abs(m["received"] - wall()) < 5000,
                "clock skew",
            )
            s["_receipt"] = wall()
            e.event(
                "RECEIPT",
                signal=sid,
                sent=s.get("_sent"),
                received=m["received"],
                returned=s["_receipt"],
            )
        if s["action"] in INFO:
            return
        if op == "execute":
            check(d["mode"] == "Mock Manual" and s.get("_manual"), "manual only")
        if op == "execute" or d["mode"] == "Mock Automatic" and s.get("_auto"):
            for name in s["accounts"]:
                e.execute(sid, name, op == "execute")
    elif op == "stop":
        check(not m.get("account") or m["account"] in d["accounts"], "account")
        e.stop(m.get("account"))
    elif op == "resume":
        a = d["accounts"][m["account"]]
        check(
            a["status"] == "HALTED"
            and not a["positions"]
            and not e.active(a["id"])
            and a["room"] > 0,
            "unresolved incident",
        )
        a["status"] = "ACTIVE"
        d["halt"] = False
        e.mode("Observer")
        e.event("RESUMED", a["id"])
    elif op == "reconcile":
        e.recover()
        d["connected"] = True
        for a in d["accounts"].values():
            if a["status"] == "UNKNOWN":
                a["status"] = "HALTED"
    elif op == "pause":
        st = m["strategy"]
        check(type(st) is str and 0 < len(st) <= 160, "strategy")
        if st in d["paused"]:
            d["paused"].remove(st)
        else:
            d["paused"].append(st)
            for a in d["accounts"]:
                for o in e.active(a):
                    if o["buy"] and o["strategy"] == st and o["status"] != "UNKNOWN":
                        e.status(o, "CANCELLED", "strategy paused")
        e.event("PAUSE CHANGE", strategy=st)
    elif op == "amend":
        o = d["orders"][m["id"]]
        check(not o.get("protective"), "protective exit")
        e.amend(o, m.get("limit"))
    elif op == "cancel":
        for name in d["accounts"]:
            for o in e.active(name):
                if not o.get("protective") and o["status"] != "UNKNOWN":
                    e.status(o, "CANCELLED")
    elif op == "accounts":
        check(
            0 < len(m["value"]) <= 10 and set(m["value"]) <= d["accounts"].keys(),
            "targets",
        )
        d["targets"] = list(dict.fromkeys(m["value"]))
        e.event("TARGETS", value=d["targets"])
    elif op == "add":
        check(len(d["accounts"]) < 10, "ten accounts")
        name = f"MOCK-{len(d['accounts']) + 1:03}"
        d["accounts"][name] = account(
            name, m["plan"], m["size"], m["stage"], **m.get("terms", {})
        )
        e.metrics(d["accounts"][name])
        e.event("CREATED", name)
    elif op == "reset":
        a = d["accounts"][m["account"]]
        check(not a["positions"] and not e.active(a["id"]), "not flat")
        e.event("RESET", a["id"], snapshot=a)
        a.update(
            cash=a["start"],
            opening=a["start"],
            peak=a["start"],
            high=a["start"],
            status="ACTIVE",
            equity=a["start"],
            results=[],
            by_day={},
            realized=0,
            resets=a["resets"] + 1,
            breached=False,
        )
        e.metrics(a)
    elif op == "limits":
        p = m["value"]
        policy(p)
        if m.get("account"):
            a = d["accounts"][m["account"]]
            check(
                set(m["symbols"]) <= set(a["symbols"] + ["SPY", "QQQ", "SPX"])
                and set(m["types"]) <= set(TYPES),
                "permissions",
            )
            a.update(limits=p, symbols=m["symbols"], types=m["types"])
        elif m.get("strategy"):
            d["strategies"][str(m["strategy"])] = p
        else:
            d["policy"] = policy(p)
        e.event("LIMITS", m.get("account", ""), value=p)
    else:
        raise Reject("unsupported command")


class Host:
    def __init__(self, key, paper=False, j=None):
        self.key = key
        self.paper = paper
        self.log = Log(j or journal(), "mirror" if paper else "sandbox")
        saved = self.log.read()
        self.e = MockDX(saved)
        if paper and saved is None:
            self.e.d["accounts"]["MOCK-001"] = account("MOCK-001", "Paper", 50000)
        self.history = self.log.tail()
        self.inputs = asyncio.Queue(256)
        self.link = None
        self.offset = 0 if paper else clock_start(wall()) - wall()
        self.e.t = wall() + self.offset
        self.e.recover()
        self.e.d.setdefault("targets", ["MOCK-001"])
        self.series = [] if paper else list(universe(self.e.t))
        self.auth_until = wall() + 7200000
        self.last = 0
        self.out = asyncio.Queue()

    async def handler(self, ws):
        ch = Channel(self.key, secrets.token_hex(24))
        try:
            await ws.send(ch.challenge)
            msg = ch.read(await asyncio.wait_for(ws.recv(), 4))
            check(
                msg["op"] == "hello" and wall() < self.auth_until and not self.link,
                "session unavailable",
            )
            self.link = (ws, ch)
            self.last = wall()
            await self.inputs.put(
                {"op": "online", "client": str(msg.get("client", ""))[:16]}
            )
            async for data in ws:
                check(wall() < self.auth_until, "session expired")
                m = ch.read(data)
                check(
                    m["op"] not in ("online", "offline", "feed", "down"), "server only"
                )
                self.last = wall()
                if m["op"] != "ping":
                    self.inputs.put_nowait(m)
        except Exception:
            await ws.close(1008, "Mock authentication or sequence error")
        finally:
            if self.link and self.link[0] is ws:
                self.link = None
                await self.inputs.put({"op": "offline"})

    async def follow(self):
        while True:
            try:
                rows = await asyncio.to_thread(paper_rows, self.log.j, day(wall()))
                await self.inputs.put({"op": "feed", "rows": rows, "at": wall()})
            except Exception:
                await self.inputs.put({"op": "down"})
            await asyncio.sleep(1)

    async def alerts(self):
        while True:
            batch = await self.out.get()
            await asyncio.sleep(1)
            while not self.out.empty():
                batch += self.out.get_nowait()
            try:
                await asyncio.to_thread(notify, batch)
            except Exception:
                print("MOCK EXECUTION • alert delivery unconfirmed", flush=True)

    async def run(self):
        e = self.e
        d = e.d
        refresh = send = mark = feed = 0
        while True:
            now = wall()
            if self.link and (now - self.last > 3500 or now >= self.auth_until):
                ws = self.link[0]
                self.link = None
                await self.inputs.put({"op": "offline"})
                asyncio.create_task(ws.close())
            e.t = now + self.offset
            if self.link is None:
                d["connected"] = False
            if self.paper:
                d["source_ok"] = now - feed < 3500
            if not self.paper and now >= refresh:
                e.book = quotes(e.t, self.series, d.get("scenario", "Normal"))
                refresh = now + 450
            for _ in range(min(64, self.inputs.qsize())):
                m = self.inputs.get_nowait()
                try:
                    op = m["op"]
                    if op == "online":
                        d["connected"] = True
                        d["since"] = now
                        d["client"] = m["client"]
                        d["connections"] = d.get("connections", 0) + 1
                        e.event("CONNECTED")
                    elif op == "offline":
                        d["connected"] = False
                        e.mode("Observer")
                        e.event("DISCONNECTED")
                    elif op == "down":
                        if d["source_ok"]:
                            e.event("SOURCE DOWN")
                        feed = 0
                        d["source_ok"] = False
                    elif op == "feed":
                        feed = m["at"]
                        if d["mode"] != "OFF":
                            for r in m["rows"]:
                                if r.get("symbol") in ("SPY", "SPX", "QQQ"):
                                    try:
                                        list(project(e, r, d["targets"]))
                                    except (ValueError, KeyError, TypeError):
                                        if r.get("id") not in d.setdefault(
                                            "unsupported", []
                                        ):
                                            d["unsupported"].append(r.get("id"))
                                            e.event("UNVERIFIED PAPER")
                    else:
                        check(d["connected"] and self.link is not None, "disconnected")
                        command(e, m, self.paper)
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    IndexError,
                    OverflowError,
                ) as err:
                    e.event(
                        "DECLINED",
                        reason=str(err)
                        if isinstance(err, Reject)
                        else "invalid command",
                    )
            e.tick(e.t)
            if now >= mark:
                e.event(
                    "MARK",
                    equity={k: round(a["equity"], 2) for k, a in d["accounts"].items()},
                )
                mark = now + 15000
            dirty = bool(e.events)
            if dirty:
                for x in e.events:
                    if x["event"] == "SIGNAL":
                        s = d["seen"][x["signal"]]
                        s["_sent"] = wall()
                        s["_manual"] = d["mode"] == "Mock Manual" and d["connected"]
                        s["_auto"] = d["mode"] == "Mock Automatic" and d["connected"]
                d["heartbeat"] = wall()
                await asyncio.to_thread(self.log.commit, d, e.events)
                self.history = (self.history + e.events)[-100:]
                if os.getenv("QD_MOCK_DISCORD"):
                    self.out.put_nowait(e.events)
                e.events = []
            if self.link and (dirty or now >= send):
                w, ch = self.link
                recent = [] if d["mode"] == "OFF" else list(d["seen"].values())[-30:]
                orders = list(d["orders"].values())
                state = dict(
                    d,
                    seen=recent,
                    orders=[
                        o
                        for o in orders[:-60]
                        if o["left"] and o["status"] not in ("CANCELLED", "REJECTED")
                    ]
                    + orders[-60:],
                    now=e.t,
                    wall=wall(),
                    book=e.book,
                    plans=list(RULES),
                    sizes=SIZES,
                    events=self.history,
                    paper=self.paper,
                )
                try:
                    await asyncio.wait_for(w.send(ch.send(state)), 0.5)
                except (ConnectionClosed, TimeoutError):
                    await w.close()
                send = now + 500
            await asyncio.sleep(0.01)


async def main():
    check(os.getenv("QD_EXECUTOR", "1") == "1", "Executor disabled")
    key = secrets.token_bytes(32)
    host = Host(key, os.getenv("QD_PAPER_MIRROR") == "1")
    import sys

    if not sys.stdout.isatty():
        raise RuntimeError("Launch from a private interactive console")
    print(
        "MOCK ONLY • session pairing key (2 hours) • keep private",
        base64.b64encode(key).decode(),
        flush=True,
    )
    async with serve(
        host.handler,
        "127.0.0.1",
        8769,
        origins=[re.compile(r"chrome-extension://[a-p]{32}"), "http://127.0.0.1:8770"],
        compression=None,
        max_size=16384,
    ):
        from .terminal import start

        server = start()
        try:
            if host.paper:
                asyncio.create_task(host.follow())
            asyncio.create_task(host.alerts())
            await host.run()
        finally:
            server.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
